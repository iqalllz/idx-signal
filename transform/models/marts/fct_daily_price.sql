-- One row per ticker per date that has a price row (stocks and the IHSG index).
-- Why: this is the price fact every later model reads. It keeps Yahoo's prices
-- as given, and adds what Yahoo hides:
--   * the price that actually printed on IDX (undoing Yahoo's split adjustment),
--   * the dividend-adjusted prices and a daily return,
--   * a liquidity measure (value_traded) and a flag for padding rows.

with prices as (

    select * from {{ ref('stg_prices') }}

),

-- yfinance uses 0 for "no event", so only rows with split_ratio > 0 are splits.
splits as (

    select
        ticker,
        date,
        split_ratio
    from {{ ref('stg_actions') }}
    where split_ratio > 0

),

calendar as (

    select date, trading_day_index
    from {{ ref('dim_date') }}

),

-- Attach the (optional) split of the same day. Splits multiply, so we work with
-- logarithms: the log of a product is the sum of the logs. No split -> log 0.
prices_with_split as (

    select
        p.*,
        case
            when s.split_ratio is null then 0.0
            else ln(cast(s.split_ratio as {{ dbt.type_float() }}))
        end as ln_ratio
    from prices as p
    left join splits as s
        on p.ticker = s.ticker
        and p.date = s.date

),

-- split_factor_after = product of the split ratios of this ticker's splits
-- strictly AFTER this row's date. Yahoo already shows post-split prices on and
-- after the split date, so a row needs only the splits still to come to be
-- turned back into the price that printed that day.
-- Worked example: a 2:1 split on day 3 over days 1..4 gives ln_ratio
-- 0, 0, ln 2, 0. The window sums the rows after each day:
--   day 1: ln 2   -> factor 2
--   day 2: ln 2   -> factor 2
--   day 3: 0      -> factor 1   (the split day is already post-split)
--   day 4: no rows after -> NULL -> coalesced to 0 -> factor 1
-- Two splits (0.5 then 4.0) give 0.5 x 4.0 = 2.0 before both.
with_factor as (

    select
        *,
        exp(coalesce(
            sum(ln_ratio) over (
                partition by ticker
                order by date
                rows between 1 following and unbounded following
            ),
            0
        )) as split_factor_after
    from prices_with_split

),

with_adjustment as (

    select
        *,
        -- Dividend adjustment: 1 or a little less (checked by a test).
        adj_close / close as adj_factor
    from with_factor

)

select
    w.ticker,
    w.date,
    c.trading_day_index,
    w.is_index,

    w.open,
    w.high,
    w.low,
    w.close,
    w.volume,
    w.close * w.volume as value_traded,
    w.volume > 0 as has_trade,

    w.split_factor_after,
    w.open * w.split_factor_after as open_traded,
    w.high * w.split_factor_after as high_traded,
    w.low * w.split_factor_after as low_traded,
    w.close * w.split_factor_after as close_traded,
    w.volume / w.split_factor_after as volume_traded,

    w.adj_factor,
    w.open * w.adj_factor as adj_open,
    w.high * w.adj_factor as adj_high,
    w.low * w.adj_factor as adj_low,
    w.adj_close,

    -- Padding rows have a flat adj_close, so their return is 0, not NULL.
    w.adj_close / lag(w.adj_close) over (
        partition by w.ticker
        order by w.date
    ) - 1 as return_1d
from with_adjustment as w
left join calendar as c
    on w.date = c.date

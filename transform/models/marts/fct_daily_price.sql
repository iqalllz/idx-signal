-- One row per ticker per date that has a price row (stocks and the IHSG index).
-- Why: this is the price fact every later model reads. It keeps Yahoo's prices
-- as given, and adds what Yahoo hides:
--   * our best reconstruction of the price that printed on IDX (undoing Yahoo's
--     split adjustment; exact only when every Yahoo adjustment is a recorded
--     split, so check is_tick_consistent before trusting a price),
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
-- split_ratio is already a double in the raw data, so no cast is needed (and
-- dbt.type_float() would be a 4-byte REAL on DuckDB, losing precision).
prices_with_split as (

    select
        p.*,
        case
            when s.split_ratio is null then 0.0
            else ln(s.split_ratio)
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
-- exp(ln(x)) is not exactly x in floating point (exp(ln(20)) is
-- 19.999999999999996), so the factor is rounded to 6 decimals.
with_factor as (

    select
        *,
        round(
            exp(coalesce(
                sum(ln_ratio) over (
                    partition by ticker
                    order by date
                    rows between 1 following and unbounded following
                ),
                0
            )),
            6
        ) as split_factor_after
    from prices_with_split

),

with_adjustment as (

    select
        *,
        -- Dividend adjustment: 1 or a little less (checked by a test).
        adj_close / nullif(close, 0) as adj_factor
    from with_factor

),

-- Reconstructed (as-traded) prices, rounded to 2 decimals to remove float noise.
with_traded as (

    select
        w.*,
        round(w.open * w.split_factor_after, 2) as open_traded,
        round(w.high * w.split_factor_after, 2) as high_traded,
        round(w.low * w.split_factor_after, 2) as low_traded,
        round(w.close * w.split_factor_after, 2) as close_traded,
        cast(round(w.volume / w.split_factor_after) as {{ dbt.type_bigint() }}) as volume_traded
    from with_adjustment as w

),

-- IDX prices move in fixed steps (ticks) that depend on the price band:
--   below 200 -> Rp1, 200 to below 500 -> Rp2, 500 to below 2,000 -> Rp5,
--   2,000 to below 5,000 -> Rp10, 5,000 and above -> Rp25.
-- A reconstructed close that is not a whole number of ticks cannot have printed
-- on IDX, so Yahoo adjusted it for something that is not a recorded split.
with_tick as (

    select
        *,
        case
            when close_traded < 200 then 1
            when close_traded < 500 then 2
            when close_traded < 2000 then 5
            when close_traded < 5000 then 10
            else 25
        end as tick_size
    from with_traded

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
    w.open_traded,
    w.high_traded,
    w.low_traded,
    w.close_traded,
    w.volume_traded,
    -- True when close_traded is a whole number of ticks. NULL for the index
    -- (index points have no tick grid).
    case
        when w.is_index then null
        else abs(w.close_traded / w.tick_size - round(w.close_traded / w.tick_size)) < 0.000001
    end as is_tick_consistent,

    w.adj_factor,
    w.open * w.adj_factor as adj_open,
    w.high * w.adj_factor as adj_high,
    w.low * w.adj_factor as adj_low,
    w.adj_close,

    -- NULL on each ticker's first row. A padding row usually has return 0 (flat
    -- adj_close), but not always: the first padding day can carry the move.
    w.adj_close / lag(w.adj_close) over (
        partition by w.ticker
        order by w.date
    ) - 1 as return_1d
from with_tick as w
left join calendar as c
    on w.date = c.date

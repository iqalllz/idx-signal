-- One row per (ticker, date): a corporate action (dividend and/or split).
-- Why: raw.actions keeps every load, so the same action can appear more than once.
-- Same stitching rule as stg_prices, keyed the same way (see the header there):
-- keep the newest full load of the ticker plus actions of later loads dated on or after
-- that load's last date (on or after it: newest load wins on that day), then newest load wins per (ticker, date). A missing
-- load_kind counts as 'full'.
--
-- Actions files exist only for tickers that have an action, so "the newest full
-- load" and its end date are taken from the ticker's PRICES loads: the actions
-- and prices of one download share a load_date and a load_kind.

with actions as (

    select * from {{ source('raw', 'actions') }}

),

prices as (

    select * from {{ source('raw', 'prices') }}

),

loads as (

    select
        ticker,
        load_date,
        max(date) as last_date
    from prices
    where coalesce(load_kind, 'full') = 'full'
    group by ticker, load_date

),

base_end as (

    -- newest full load per ticker with the last date it covers
    select
        loads.ticker,
        loads.load_date as base_load,
        loads.last_date as base_end
    from loads
    inner join (
        select ticker, max(load_date) as base_load
        from loads
        group by ticker
    ) as newest
        on loads.ticker = newest.ticker
        and loads.load_date = newest.base_load

),

kept as (

    select actions.*
    from actions
    left join base_end
        on actions.ticker = base_end.ticker
    where base_end.ticker is null  -- no full load: keep everything
        or actions.load_date = base_end.base_load
        or (
            actions.load_date > base_end.base_load
            and actions.date >= base_end.base_end
        )

),

ranked as (

    select
        *,
        row_number() over (
            partition by ticker, date
            order by load_date desc, _loaded_at desc
        ) as row_num
    from kept

)

select
    ticker,
    cast(date as date) as date,
    dividend,
    split_ratio
from ranked
where row_num = 1

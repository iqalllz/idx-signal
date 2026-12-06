-- One row per (ticker, date): a daily price bar, including the IHSG index.
-- Why: raw.prices holds one row per load. Loads come in two kinds (load_kind):
--   'full'  = a ticker's whole history in one download (`idx backfill-prices`);
--   'daily' = only the last few days (the daily job). A missing load_kind (files
--             written before the column existed) counts as 'full'.
--
-- STITCHING RULE, per ticker:
--   1. base_load = the newest full load.
--   2. base_end  = the last date in that load.
--   3. Keep every row of base_load, plus rows of later loads dated ON OR AFTER
--      base_end. On base_end itself the newest load wins: a backfill run during
--      trading hours stores a partial last bar there, and a later daily load must
--      be able to correct it.
--   4. If a date is still duplicated, the newest load_date wins (tie: _loaded_at).
--   A ticker with no full load keeps all its daily rows (deduplicated the same
--   way); the warn test warn_ticker_without_full_load lists those tickers.
--
-- WHY THIS KEEPS YAHOO'S ADJUSTMENT BASIS CONSISTENT: Yahoo adjusts prices
-- backwards from the day you download, so rows from two different downloads can
-- sit on different bases (after a split, old rows from the older load are too
-- high by the split ratio). Everything up to base_end comes from ONE download,
-- so it is on one basis. A later daily row is only appended when no action
-- happened since: the daily fetch triggers a full reload of a ticker whenever
-- an action falls inside its window, and that reload becomes the new base_load.
-- So an appended row has no split/dividend after it and its basis equals the
-- base's.
--
-- COVERAGE CONDITION: this guarantee holds only if each daily load's window
-- reaches back to the ticker's base_end (otherwise an action could fall in the
-- gap, unseen). The daily job ensures it: its window starts at the last loaded
-- trading day, and any action inside the window forces a full reload. Older loads of a ticker are ignored once a newer full load exists.
-- Volume is cast to bigint; is_index flags the IHSG benchmark.

with prices as (

    select * from {{ source('raw', 'prices') }}

),

loads as (

    -- one row per (ticker, load): its kind and the last date it covers
    select
        ticker,
        load_date,
        coalesce(load_kind, 'full') as load_kind,
        max(date) as last_date
    from prices
    group by ticker, load_date, coalesce(load_kind, 'full')

),

base as (

    -- newest full load per ticker, and where its history ends
    select
        ticker,
        max(load_date) as base_load
    from loads
    where load_kind = 'full'
    group by ticker

),

base_end as (

    select
        base.ticker,
        base.base_load,
        max(loads.last_date) as base_end
    from base
    inner join loads
        on base.ticker = loads.ticker
        and base.base_load = loads.load_date
        and loads.load_kind = 'full'
    group by base.ticker, base.base_load

),

kept as (

    select prices.*
    from prices
    left join base_end
        on prices.ticker = base_end.ticker
    where base_end.ticker is null  -- no full load: keep everything
        or prices.load_date = base_end.base_load
        or (
            prices.load_date > base_end.base_load
            and prices.date >= base_end.base_end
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
    open,
    high,
    low,
    close,
    adj_close,
    cast(volume as {{ dbt.type_bigint() }}) as volume,
    ticker = 'IHSG' as is_index,
    load_date
from ranked
where row_num = 1

-- One row per (ticker, date): a daily price bar, including the IHSG index.
-- Why: raw.prices holds one row per load, so re-downloaded days appear several
-- times. We keep the row from the newest load_date (ties: newest _loaded_at), so
-- later downloads win. Volume is cast to bigint; is_index flags the IHSG benchmark
-- so later models can separate it from stocks.
--
-- ASSUMPTION: every ticker is downloaded as ONE full history per load (that is
-- what `idx backfill-prices` does). Yahoo's prices are adjusted from the day you
-- download, so two loads of the same ticker can use different adjustment bases
-- (for example a split happened between them). Newest-load-wins per (ticker,
-- date) is only safe when a re-download replaces the WHOLE history of the
-- ticker. If a later load re-fetched only recent days, older rows (old base) and
-- newer rows (new base) would be mixed: older prices would be adjusted twice or
-- not at all, and returns would jump at the load boundary. After any new action
-- for a ticker, re-download its full history (or later, dedup per ticker by its
-- latest load).

with prices as (

    select * from {{ source('raw', 'prices') }}

),

ranked as (

    select
        *,
        row_number() over (
            partition by ticker, date
            order by load_date desc, _loaded_at desc
        ) as row_num
    from prices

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

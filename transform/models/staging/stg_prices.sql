-- One row per (ticker, date): a daily price bar, including the IHSG index.
-- Why: raw.prices holds one row per load, so re-downloaded days appear several
-- times. We keep the row from the newest load_date (ties: newest _loaded_at), so
-- later downloads win. Volume is cast to bigint; is_index flags the IHSG benchmark
-- so later models can separate it from stocks.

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
    cast(volume as bigint) as volume,
    ticker = 'IHSG' as is_index,
    load_date
from ranked
where row_num = 1

-- One row per ticker: the listed (or delisted) companies from the LATEST universe load.
-- Why: raw.universe keeps every load, so a ticker appears once per load_date and
-- tickers that vanished from IDX stay in old loads. Taking only the newest load
-- gives the current universe. Also fixes types: sector is all NULL in raw (DuckDB
-- "NULL" type), delisted_on arrives as a timestamp, and blank boards become NULL.

with universe as (

    select * from {{ source('raw', 'universe') }}

),

latest_load as (

    select max(load_date) as load_date from universe

),

latest as (

    select universe.*
    from universe
    inner join latest_load on universe.load_date = latest_load.load_date

)

select
    ticker,
    name,
    cast(sector as {{ dbt.type_string() }}) as sector,
    nullif(trim(board), '') as board,
    cast(listing_date as date) as listing_date,
    cast(delisted_on as date) as delisted_on,
    source
from latest

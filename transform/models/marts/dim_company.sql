-- One row per company in the IDX universe (stg_universe), with a summary of
-- its price history.
-- Why: a single place for listing status, board and data coverage. The IHSG
-- index is not a company, so it is not here. Tickers with no prices (for
-- example delisted before our history starts) keep a row with NULL dates,
-- zero counts and has_prices = false.

with universe as (

    select * from {{ ref('stg_universe') }}

),

price_summary as (

    select
        ticker,
        min(date) as first_price_date,
        max(date) as last_price_date,
        -- Yahoo pads suspended stocks with volume 0 rows; those are not trades.
        max(case when volume > 0 then date end) as last_trade_date,
        sum(case when volume > 0 then 1 else 0 end) as trading_days_with_volume
    from {{ ref('stg_prices') }}
    group by ticker

)

select
    universe.ticker,
    universe.name,
    universe.sector,
    universe.board,
    universe.listing_date,
    universe.delisted_on,
    (universe.delisted_on is not null) as is_delisted,
    coalesce(universe.board = 'Pemantauan Khusus', false) as is_special_monitoring,
    price_summary.first_price_date,
    price_summary.last_price_date,
    price_summary.last_trade_date,
    coalesce(price_summary.trading_days_with_volume, 0) as trading_days_with_volume,
    (price_summary.ticker is not null) as has_prices
from universe
left join price_summary
    on universe.ticker = price_summary.ticker

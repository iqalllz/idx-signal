-- One row per IDX trading day.
-- Why: every later model needs "the previous/next trading day" and a month-end
-- flag. A trading day is any date the IHSG index has a price row, whatever its
-- volume, so weekends and exchange holidays are absent and a zero-volume day
-- still counts.

with trading_days as (

    select distinct date
    from {{ ref('stg_prices') }}
    where ticker = 'IHSG'

),

numbered as (

    select
        date,
        row_number() over (order by date) as trading_day_index,
        lag(date) over (order by date) as prev_trading_date,
        lead(date) over (order by date) as next_trading_date
    from trading_days

)

select
    date,
    trading_day_index,
    prev_trading_date,
    next_trading_date,
    extract(year from date) as year,
    extract(month from date) as month,
    extract(quarter from date) as quarter,
    -- The last trading day of a month has a successor in a later month. On the
    -- last loaded day there is no successor yet, so we cannot know: NULL, not
    -- false (and not true, which would flag a day that may not be a month end).
    case
        when next_trading_date is null then null
        else (
            extract(month from next_trading_date) <> extract(month from date)
            or extract(year from next_trading_date) <> extract(year from date)
        )
    end as is_month_end_trading_day
from numbered

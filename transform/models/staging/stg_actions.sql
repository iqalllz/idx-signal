-- One row per (ticker, date): a corporate action (dividend and/or split).
-- Why: raw.actions keeps every load, so the same action can appear more than once.
-- Same rule as stg_prices: the newest load wins.

with actions as (

    select * from {{ source('raw', 'actions') }}

),

ranked as (

    select
        *,
        row_number() over (
            partition by ticker, date
            order by load_date desc, _loaded_at desc
        ) as row_num
    from actions

)

select
    ticker,
    cast(date as date) as date,
    dividend,
    split_ratio
from ranked
where row_num = 1

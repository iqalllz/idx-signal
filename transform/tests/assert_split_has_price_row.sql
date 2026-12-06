-- Every split must land on a date that has a price row for the same ticker.
-- Why: fct_daily_price attaches splits to price rows with a join, so a split
-- without a price row (e.g. dated on a holiday) would be silently ignored and
-- every earlier as-traded price of that ticker would be wrong. Returned rows
-- are the failures; an empty result means the test passes.

select
    a.ticker,
    a.date,
    a.split_ratio
from {{ ref('stg_actions') }} as a
left join {{ ref('stg_prices') }} as p
    on a.ticker = p.ticker
    and a.date = p.date
where a.split_ratio > 0
    and p.ticker is null

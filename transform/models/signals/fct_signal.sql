-- One row per entry signal of the live signal replay, with its lifecycle.
-- Why: the replay (idx_signal.signals.replay) decides every fill, exit and
-- return and writes them to signals.positions. This model only adds what a
-- reader of the digest or a dashboard wants next to them: the company name and
-- board, the rupiah size of the position, the latest price and how the
-- position is doing. It decides nothing about fills or fees.
-- return_to_date: closed -> the engine's net_return (after both fees). open and
-- exit_signalled -> latest adjusted close / adjusted open on the entry day - 1,
-- a gross ratio: fees are NOT deducted until the position closes. signalled
-- and not_filled have no entry, so NULL.
-- days_held: closed -> holding_days from the engine (rows of the stock's own
-- price history); open / exit_signalled -> market trading days (dim_date)
-- after the entry day up to the latest trading day; else NULL.
-- Empty signals.positions gives an empty table (every join is a left join).

with latest_price as (

    -- The newest price row of each ticker.
    select
        ticker,
        close_traded as last_close,
        adj_close as last_adj_close
    from (
        select
            ticker,
            close_traded,
            adj_close,
            row_number() over (partition by ticker order by date desc) as recency
        from {{ ref('fct_daily_price') }}
    )
    where recency = 1

),

latest_day as (

    select max(date) as last_trading_date
    from {{ ref('dim_date') }}

),

entry_price_adj as (

    -- Adjusted open of the entry day, the same basis as the adjusted close.
    select ticker, date, adj_open
    from {{ ref('fct_daily_price') }}

)

select
    p.*,
    c.name as company_name,
    c.board,
    p.shares * p.entry_price as position_value_idr,
    l.last_close,
    case
        when p.status = 'closed' then p.net_return
        when p.status in ('open', 'exit_signalled')
            then l.last_adj_close / nullif(e.adj_open, 0) - 1
    end as return_to_date,
    case
        when p.status = 'closed' then p.holding_days
        when p.status in ('open', 'exit_signalled') then (
            select count(*)
            from {{ ref('dim_date') }} as d
            where d.date > p.entry_date
                and d.date <= (select last_trading_date from latest_day)
        )
    end as days_held
from {{ source('signals', 'positions') }} as p
left join {{ ref('dim_company') }} as c
    on p.ticker = c.ticker
left join latest_price as l
    on p.ticker = l.ticker
left join entry_price_adj as e
    on p.ticker = e.ticker
    and p.entry_date = e.date

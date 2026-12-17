{#
Signals with their lifecycle: what fct_signal and fct_trial_signal both are.
One macro, so the live record and the trial record cannot drift apart.
`positions` is the source table to read. The columns are explained in
models/signals/fct_signal.sql.
#}
{% macro signal_lifecycle(positions) %}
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
from {{ positions }} as p
left join {{ ref('dim_company') }} as c
    on p.ticker = c.ticker
left join latest_price as l
    on p.ticker = l.ticker
left join entry_price_adj as e
    on p.ticker = e.ticker
    and p.entry_date = e.date
{% endmacro %}

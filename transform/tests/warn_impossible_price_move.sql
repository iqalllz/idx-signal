{{ config(severity='warn') }}

-- One-day price moves that IDX's daily limits do not allow.
-- Why: Yahoo sometimes rescales only part of a stock's history after a rights issue
-- or a split, which looks like a crash or a jump that never happened. The known cases
-- are repaired by the seed price_corrections; a row returned here is a new one to look
-- at (or a limit rule that changed). The limits, with their sources, are in
-- seeds/idx_trading_rules.csv; the lower one is never taken below 10%, the limit of
-- the Akselerasi board. Rp1 moves of very cheap stocks are always allowed.

with traded as (

    select
        ticker,
        date,
        close_traded,
        -- the last traded close, in today's shares (a split is not a move)
        lag(close_traded / split_factor_after) over (
            partition by ticker
            order by date
        ) * split_factor_after as reference
    from {{ ref('fct_daily_price') }}
    where not is_index
        and has_trade

),

with_upper as (

    select
        *,
        case
            when reference <= 200 then 0.35
            when reference <= 5000 then 0.25
            else 0.20
        end as upper_limit
    from traded
    where reference is not null

),

limits as (

    select
        *,
        case
            when date < '2023-06-05' then 0.10
            when date < '2023-09-04' then 0.15
            when date < '2025-04-08' then upper_limit
            when date < '2026-10-19' then 0.15
            else 0.10
        end as lower_limit
    from with_upper

)

select
    ticker,
    date,
    reference,
    close_traded
from limits
where abs(close_traded - reference) > 1.01  -- one rupiah, with room for rounding
    -- 2 points of room: a dividend or a rounded reference moves the limit a little
    and (
        close_traded / reference - 1 > upper_limit + 0.02
        or close_traded / reference - 1 < -lower_limit - 0.02
    )

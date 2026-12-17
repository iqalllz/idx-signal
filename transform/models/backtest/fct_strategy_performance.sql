-- One row per strategy x stock: how the strategy did on that stock over the
-- out-of-sample window, next to buy-and-hold and the IHSG index.
-- Why: phase 5 and the report read this plain table. The qualification rule
-- lives here in SQL so it is easy to see (and a test checks it equals
-- idx_signal.backtest.walkforward.qualify).
--
-- Rules every number follows:
--   * open_at_end trades are excluded: they have no real exit yet.
--   * Window = 1 January of the earliest out-of-sample fold of the run (from
--     fold_params) up to data_end of the latest run; the same for every pair.
--   * Equity curve = trades compounded one after the other (1 + net_return),
--     ordered by entry date. Max drawdown is its biggest fall from a peak; the
--     curve starts at 1.0, so losing on the first trade counts.
--   * A pair qualifies (pair_qualified) with >= 15 trades and mean net return
--     > 0 (the dbt var min_pair_trades, kept in step with MIN_PAIR_TRADES); a
--     strategy qualifies (strategy_qualified) when its mean net return pooled
--     over all its closed trades is > 0. may_signal = both, and the rule is
--     not on trial (backtest.rule_gate): the one flag phase 5 reads.
--   * run_id says which backtest run the rows came from; the report refuses
--     to mix marts and backtest.* tables of different runs.

with trades as (

    select * from {{ source('backtest', 'trades') }}

),

data_end as (

    select max(data_end) as day from {{ source('backtest', 'runs') }}

),

-- backtest.runs holds one row (the latest run); take the newest to be safe.
latest_run as (

    select run_id from {{ source('backtest', 'runs') }} order by run_at desc limit 1

),

closed as (

    select * from trades where exit_reason <> 'open_at_end'

),

-- Every strategy x stock that was tested: it has a trade (open ones too) or a
-- skipped signal. A pair that never traded still gets a row with zero trades,
-- so "tested, never traded" differs from "not tested" (no row).
pairs as (

    select strategy, ticker from trades
    union
    select strategy, ticker from {{ source('backtest', 'skips') }}

),

-- ONE out-of-sample window per run: from 1 January of the earliest numeric
-- fold in fold_params (try_cast turns "live" into NULL, which min() ignores)
-- to the run's data_end. Taken from fold_params, not from the trades, so a
-- strategy that happened to trade only in later years is judged on the same
-- window. It is repeated per strategy only to keep the joins below simple.
windows as (

    select
        s.strategy,
        g.window_start,
        g.window_end
    from (select distinct strategy from pairs) as s
    cross join (
        select
            make_date(min(try_cast(fold as integer)), 1, 1) as window_start,
            (select day from data_end) as window_end
        from {{ source('backtest', 'fold_params') }}
    ) as g

),

window_days as (

    select
        w.strategy,
        count(d.date) as trading_days
    from windows as w
    left join {{ ref('dim_date') }} as d
        on d.date between w.window_start and w.window_end
    group by w.strategy

),

-- Equity after each closed trade, and the highest equity so far (never below
-- the starting 1.0). greatest() guards ln() against a (theoretical) -100% trade.
curve as (

    select
        strategy,
        ticker,
        entry_date,
        exit_date,
        entry_idx,
        net_return,
        holding_days,
        exp(sum(ln(greatest(1 + net_return, 0.000000001))) over (
            partition by strategy, ticker
            order by entry_date, exit_date, entry_idx
            rows between unbounded preceding and current row
        )) as equity
    from closed

),

drawdowns as (

    select
        *,
        equity / greatest(1.0, max(equity) over (
            partition by strategy, ticker
            order by entry_date, exit_date, entry_idx
            rows between unbounded preceding and current row
        )) - 1 as drawdown
    from curve

),

pair_stats as (

    select
        strategy,
        ticker,
        count(*) as trades,
        avg(case when net_return > 0 then 1.0 else 0.0 end) as win_rate,
        avg(net_return) as mean_net,
        median(net_return) as median_net,
        exp(sum(ln(greatest(1 + net_return, 0.000000001)))) - 1 as total_compounded,
        min(drawdown) as max_drawdown,
        sum(holding_days) as days_in_position
    from drawdowns
    group by strategy, ticker

),

strategy_stats as (

    select
        strategy,
        avg(net_return) > 0 as strategy_qualified
    from closed
    group by strategy

),

skip_totals as (

    select
        strategy,
        ticker,
        sum(ara_no_fill) as ara_no_fill,
        sum(liquidity) as liquidity,
        sum(zero_lots) as zero_lots,
        sum(no_trade_day) as no_trade_day,
        sum(overlap) as overlap
    from {{ source('backtest', 'skips') }}
    group by strategy, ticker

),

-- Benchmarks: the stock (and IHSG) between the last close BEFORE the window
-- and the last close on or before its end. If there is no earlier close, the
-- first close inside the window is the start.
benchmark_keys as (

    select strategy, ticker from pairs
    union
    select strategy, 'IHSG' as ticker from windows

),

benchmark_returns as (

    select
        k.strategy,
        k.ticker,
        arg_max(p.adj_close, p.date) filter (where p.date <= w.window_end) as end_close,
        coalesce(
            arg_max(p.adj_close, p.date) filter (where p.date < w.window_start),
            arg_min(p.adj_close, p.date) filter (where p.date >= w.window_start)
        ) as start_close
    from benchmark_keys as k
    inner join windows as w
        on k.strategy = w.strategy
    inner join {{ ref('fct_daily_price') }} as p
        on k.ticker = p.ticker
    where p.adj_close is not null
    group by k.strategy, k.ticker

),

performance as (

select
    (select run_id from latest_run) as run_id,
    pairs.strategy,
    pairs.ticker,
    coalesce(pair_stats.trades, 0) as trades,
    pair_stats.win_rate,
    pair_stats.mean_net,
    pair_stats.median_net,
    pair_stats.total_compounded,
    pair_stats.max_drawdown,
    100.0 * coalesce(pair_stats.days_in_position, 0) / nullif(window_days.trading_days, 0)
        as exposure_pct,
    coalesce(skip_totals.ara_no_fill, 0) as ara_no_fill,
    coalesce(skip_totals.liquidity, 0) as liquidity,
    coalesce(skip_totals.zero_lots, 0) as zero_lots,
    coalesce(skip_totals.no_trade_day, 0) as no_trade_day,
    coalesce(skip_totals.overlap, 0) as overlap,
    stock.end_close / nullif(stock.start_close, 0) - 1 as buy_and_hold_return,
    index_bench.end_close / nullif(index_bench.start_close, 0) - 1 as ihsg_return,
    coalesce(pair_stats.trades, 0) >= {{ var('min_pair_trades') }} and coalesce(pair_stats.mean_net, 0) > 0
        as pair_qualified,
    coalesce(strategy_stats.strategy_qualified, false) as strategy_qualified,
    coalesce(company.board in ('Akselerasi', 'Pemantauan Khusus'), false)
        as board_history_unknown
from pairs
left join pair_stats
    on pairs.strategy = pair_stats.strategy and pairs.ticker = pair_stats.ticker
left join strategy_stats
    on pairs.strategy = strategy_stats.strategy
left join skip_totals
    on pairs.strategy = skip_totals.strategy and pairs.ticker = skip_totals.ticker
left join window_days
    on pairs.strategy = window_days.strategy
left join benchmark_returns as stock
    on pairs.strategy = stock.strategy and pairs.ticker = stock.ticker
left join benchmark_returns as index_bench
    on pairs.strategy = index_bench.strategy and index_bench.ticker = 'IHSG'
left join {{ ref('dim_company') }} as company
    on pairs.ticker = company.ticker

)

select
    *,
    pair_qualified
        and strategy_qualified
        and not coalesce(
            (
                select bool_or(g.on_trial)
                from {{ source('backtest', 'rule_gate') }} as g
                where g.strategy = performance.strategy
            ),
            false
        ) as may_signal
from performance

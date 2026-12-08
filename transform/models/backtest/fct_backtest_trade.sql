-- One row per out-of-sample trade of the latest backtest run.
-- Why: a clean, typed trade list for phase 5 and the report. It keeps the
-- open_at_end trades (positions still open on the last day) so they are
-- visible; fct_strategy_performance leaves them out of every number because
-- they have no real exit yet.
-- board_history_unknown: dim_company only knows the CURRENT board. A stock
-- now on Akselerasi or Pemantauan Khusus may have traded on the main board
-- before, so the backtest's main-board rules are doubtful for its history.

select
    t.run_id,
    t.strategy,
    t.fold,
    t.params_key,
    t.ticker,
    t.entry_signal_date,
    t.entry_date,
    t.entry_price,
    t.shares,
    t.exit_signal_date,
    t.exit_date,
    t.exit_price,
    t.exit_reason,
    t.holding_days,
    t.gross_return,
    t.net_return,
    t.entry_idx,
    t.exit_idx,
    c.board,
    coalesce(c.board in ('Akselerasi', 'Pemantauan Khusus'), false) as board_history_unknown
from {{ source('backtest', 'trades') }} as t
left join {{ ref('dim_company') }} as c
    on t.ticker = c.ticker

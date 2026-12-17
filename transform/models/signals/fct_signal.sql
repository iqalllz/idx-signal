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
-- The SQL itself is in macros/signal_lifecycle.sql, shared with fct_trial_signal.

{{ signal_lifecycle(source('signals', 'positions')) }}

"""Read-only queries behind every page.

Each function takes a DuckDB cursor first (`data.run(fn, *args)` supplies it)
and returns a pandas DataFrame, or a plain value where its docstring says so.
Every table is named `idx.<schema>.<table>`: the share (or the local file) is
attached under the name `idx`. User input only ever travels as a `?`
parameter, never inside the SQL text.

Dates are returned as Python `datetime.date` so pages can format them.
"""

from datetime import date

import pandas as pd

# Phase 4's qualification rule: a stock-strategy pair needs this many
# out-of-sample trades. A test keeps it equal to `min_pair_trades` in
# transform/dbt_project.yml.
MIN_PAIR_TRADES = 15

# How the index row is named in the prices (stg_prices.sql sets is_index from it).
INDEX_TICKER = "IHSG"

# Below this many closed live trades a strategy is "too few trades to judge".
LIVE_MIN_TRADES = 10

# Columns of marts.fct_signal: the replay's position columns, then the ones the
# mart adds. Used to return a correctly shaped empty table when the mart does
# not exist yet (a fresh share has no live signals).
SIGNAL_COLUMNS = [
    "signal_id",
    "strategy",
    "ticker",
    "params_key",
    "params_json",
    "snapshot_data_end",
    "signal_date",
    "status",
    "not_filled_reason",
    "entry_date",
    "entry_price",
    "shares",
    "exit_signal_date",
    "exit_reason",
    "exit_date",
    "exit_price",
    "net_return",
    "holding_days",
    "est_adv_share",
    "liquidity_label",
    "oos_trades",
    "win_rate",
    "mean_net",
    "company_name",
    "board",
    "position_value_idr",
    "last_close",
    "return_to_date",
    "days_held",
]

TODAY_COLUMNS = [
    "ticker",
    "strategy",
    "params_key",
    "days_held",
    "return_to_date",
    "liquidity_label",
    "oos_trades",
    "win_rate",
    "mean_net",
    "section",
]

LIVE_VS_BACKTEST_COLUMNS = [
    "strategy",
    "live_closed",
    "live_win_rate",
    "live_mean_net",
    "quoted_mean_net",
    "quoted_win_rate",
    "quoted_trades",
    "open_positions",
    "enough",
]

# Which date columns each frame carries (converted to datetime.date).
SIGNAL_DATE_COLUMNS = [
    "snapshot_data_end",
    "signal_date",
    "entry_date",
    "exit_signal_date",
    "exit_date",
]


# --- helpers -----------------------------------------------------------------


def _table_exists(cur, schema: str, table: str) -> bool:
    """Whether `idx.<schema>.<table>` exists.

    `marts.fct_signal` and `signals.*` can be missing on a fresh share, and a
    query on a missing table raises. Asking information_schema first lets those
    queries return an empty table instead.
    """
    row = cur.execute(
        "SELECT count(*) FROM information_schema.tables"
        " WHERE table_catalog = 'idx' AND table_schema = ? AND table_name = ?",
        [schema, table],
    ).fetchone()
    return row[0] > 0


def _as_dates(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Turn datetime columns into Python dates (missing values become None).

    DuckDB hands DATE columns to pandas as datetime64, which has a time part
    and prints as a timestamp.
    """
    for column in columns:
        if column in frame.columns:
            frame[column] = pd.Series(
                [None if pd.isna(v) else v.date() for v in frame[column]],
                index=frame.index,
                dtype=object,
            )
    return frame


def _frame(cur, sql: str, params=(), date_columns=()) -> pd.DataFrame:
    return _as_dates(cur.execute(sql, list(params)).df(), list(date_columns))


# --- dates and lists ---------------------------------------------------------


def data_end(cur) -> date | None:
    """The newest trading day in the prices: the latest IHSG date."""
    # Filtering on the ticker (the table's leading key) is cheaper than on a flag.
    return cur.execute(
        "SELECT max(date) FROM idx.marts.fct_daily_price WHERE ticker = ?",
        [INDEX_TICKER],
    ).fetchone()[0]


def latest_digest_day(cur) -> date | None:
    """The trading day of the newest digest, or None (no table, or no rows)."""
    if not _table_exists(cur, "signals", "digests"):
        return None
    return cur.execute("SELECT max(trading_date) FROM idx.signals.digests").fetchone()[
        0
    ]


def companies(cur) -> pd.DataFrame:
    """Every listed stock (the IHSG index is not a company), by ticker."""
    return _frame(
        cur,
        """
        SELECT ticker, name, board, is_delisted, is_special_monitoring
        FROM idx.marts.dim_company
        WHERE NOT EXISTS (
            SELECT 1 FROM idx.marts.fct_daily_price AS p
            WHERE p.ticker = idx.marts.dim_company.ticker AND p.is_index
        )
        ORDER BY ticker
        """,
    )


# --- live signals ------------------------------------------------------------


def today_rows(cur, day: date) -> pd.DataFrame:
    """The positions to look at on `day`, in three sections.

    new   - signalled on `day`, not entered yet
    exit  - holding, with an exit already signalled
    open  - holding, nothing signalled
    """
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=TODAY_COLUMNS)
    return _frame(
        cur,
        """
        SELECT
            ticker, strategy, params_key, days_held, return_to_date,
            liquidity_label, oos_trades, win_rate, mean_net,
            CASE
                WHEN status = 'signalled' THEN 'new'
                WHEN status = 'exit_signalled' THEN 'exit'
                ELSE 'open'
            END AS section
        FROM idx.marts.fct_signal
        WHERE (status = 'signalled' AND signal_date = ?)
            OR status IN ('exit_signalled', 'open')
        ORDER BY
            CASE status WHEN 'signalled' THEN 1 WHEN 'exit_signalled' THEN 2 ELSE 3 END,
            ticker, strategy
        """,
        [day],
    )


def live_signals(cur, ticker: str) -> pd.DataFrame:
    """Every live signal of one stock, newest first."""
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    return _frame(
        cur,
        """
        SELECT * FROM idx.marts.fct_signal
        WHERE ticker = ?
        ORDER BY signal_date DESC, strategy
        """,
        [ticker],
        SIGNAL_DATE_COLUMNS,
    )


def live_vs_backtest(cur) -> pd.DataFrame:
    """Per strategy: how live trades did against what the backtest quoted.

    "Live" counts only closed positions. "Quoted" is what the backtest said
    for the stock-strategy pairs behind those same signals, weighted by each
    pair's out-of-sample trade count (`oos_trades`), so a pair with 40 trades
    counts more than one with 15. Each quoted figure ignores rows where it is
    missing; quoted_trades is the trade count behind them. Still-held positions (open, or with an exit
    signalled) are only counted.
    """
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=LIVE_VS_BACKTEST_COLUMNS)
    return _frame(
        cur,
        """
        SELECT
            strategy,
            count(*) FILTER (WHERE status = 'closed') AS live_closed,
            avg(CAST(net_return > 0 AS DOUBLE)) FILTER (WHERE status = 'closed')
                AS live_win_rate,
            avg(net_return) FILTER (WHERE status = 'closed') AS live_mean_net,
            -- Each quoted figure divides by the trades of the rows that have it.
            sum(oos_trades * mean_net)
                FILTER (WHERE status = 'closed' AND mean_net IS NOT NULL)
                / sum(oos_trades)
                    FILTER (WHERE status = 'closed' AND mean_net IS NOT NULL)
                AS quoted_mean_net,
            sum(oos_trades * win_rate)
                FILTER (WHERE status = 'closed' AND win_rate IS NOT NULL)
                / sum(oos_trades)
                    FILTER (WHERE status = 'closed' AND win_rate IS NOT NULL)
                AS quoted_win_rate,
            sum(oos_trades) FILTER (WHERE status = 'closed') AS quoted_trades,
            count(*) FILTER (WHERE status IN ('open', 'exit_signalled'))
                AS open_positions,
            count(*) FILTER (WHERE status = 'closed') >= ? AS enough
        FROM idx.marts.fct_signal
        GROUP BY strategy
        ORDER BY strategy
        """,
        [LIVE_MIN_TRADES],
    )


# --- one stock ---------------------------------------------------------------


def prices(cur, ticker: str, start: date | None) -> pd.DataFrame:
    """Daily bars of one stock as traded (not split-adjusted), oldest first.

    `start` None means the whole history. Days without a trade are kept
    (has_trade false) so the chart can show the gaps.
    """
    return _frame(
        cur,
        """
        SELECT date, open_traded, high_traded, low_traded, close_traded, has_trade
        FROM idx.marts.fct_daily_price
        WHERE ticker = ? AND NOT is_index
            AND (CAST(? AS DATE) IS NULL OR date >= CAST(? AS DATE))
        ORDER BY date
        """,
        [ticker, start, start],
        ["date"],
    )


def backtest_trades(cur, ticker: str) -> pd.DataFrame:
    """Out-of-sample backtest trades of one stock, oldest entry first."""
    return _frame(
        cur,
        """
        SELECT strategy, params_key, fold, entry_date, entry_price,
            exit_date, exit_price, exit_reason, net_return
        FROM idx.marts.fct_backtest_trade
        WHERE ticker = ?
        ORDER BY entry_date, strategy
        """,
        [ticker],
        ["entry_date", "exit_date"],
    )


def pair_stats(cur, ticker: str) -> pd.DataFrame:
    """Backtest results of one stock per strategy, with the verdict in words.

    The reasons follow phase 4's rule in order: enough trades, then a mean
    return above 0, then the strategy as a whole being profitable.
    """
    return _frame(
        cur,
        """
        SELECT
            run_id, strategy, ticker, trades, win_rate, mean_net, median_net,
            total_compounded, max_drawdown, exposure_pct, buy_and_hold_return,
            ihsg_return, pair_qualified, strategy_qualified, may_signal,
            board_history_unknown,
            CASE
                WHEN pair_qualified AND strategy_qualified THEN 'qualified'
                WHEN trades < ? THEN 'too few trades (<' || ? || ')'
                WHEN NOT pair_qualified THEN 'mean return not above 0'
                ELSE 'strategy not profitable overall'
            END AS qualification_reason
        FROM idx.marts.fct_strategy_performance
        WHERE ticker = ?
        ORDER BY strategy
        """,
        [MIN_PAIR_TRADES, MIN_PAIR_TRADES, ticker],
    )


# --- the whole backtest ------------------------------------------------------

# The run the marts were built from. backtest.* tables are read for this run
# only, so numbers from two different runs are never mixed on one page.
MARTS_RUN = "(SELECT max(run_id) FROM idx.marts.fct_strategy_performance)"


def runs_consistent(cur) -> bool:
    """Whether backtest.runs has the run the marts were built from.

    False means the share holds marts and backtest.* tables of different runs
    (say, mid-update): the Strategies page should warn instead of mixing them.
    """
    row = cur.execute(
        f"SELECT count(*) FROM idx.backtest.runs WHERE run_id = {MARTS_RUN}"
    ).fetchone()
    return row[0] > 0


def strategy_summary(cur) -> pd.DataFrame:
    """Per strategy: pooled out-of-sample result next to what chance gives.

    pooled_mean_net - mean net return of all closed trades (open_at_end trades
                      have no real exit yet, so they are left out)
    pairs_tested / pairs_qualifying - stocks tried, and those with may_signal
    chance_pairs    - how many pairs qualified on average when the same
                      strategy was run on shuffled data (backtest.chance_baseline)
    grid_size       - parameter sets tried per tuning (backtest.runs.grid_sizes)
    """
    return _frame(
        cur,
        """
        WITH latest_run AS (
            SELECT run_id, grid_sizes
            FROM idx.backtest.runs
            WHERE run_id = """
        + MARTS_RUN
        + """
        ),
        pooled AS (
            SELECT strategy, avg(net_return) AS pooled_mean_net
            FROM idx.marts.fct_backtest_trade
            WHERE exit_reason <> 'open_at_end'
            GROUP BY strategy
        ),
        pairs AS (
            SELECT
                strategy,
                count(*) AS pairs_tested,
                count(*) FILTER (WHERE may_signal) AS pairs_qualifying
            FROM idx.marts.fct_strategy_performance
            GROUP BY strategy
        ),
        chance AS (
            SELECT strategy, avg(pairs_qualified) AS chance_pairs
            FROM idx.backtest.chance_baseline
            WHERE run_id = """
        + MARTS_RUN
        + """
            GROUP BY strategy
        )
        SELECT
            pairs.strategy,
            pooled.pooled_mean_net,
            pairs.pairs_tested,
            pairs.pairs_qualifying,
            chance.chance_pairs,
            CAST(
                json_extract_string(
                    (SELECT grid_sizes FROM latest_run),
                    '$."' || pairs.strategy || '"'
                ) AS INTEGER
            ) AS grid_size
        FROM pairs
        LEFT JOIN pooled USING (strategy)
        LEFT JOIN chance USING (strategy)
        ORDER BY pairs.strategy
        """,
    )


def fold_params(cur) -> pd.DataFrame:
    """The parameter set chosen per strategy and fold; the live fold comes last."""
    return _frame(
        cur,
        """
        SELECT strategy, fold, params_key
        FROM idx.backtest.fold_params
        WHERE run_id = """
        + MARTS_RUN
        + """
        ORDER BY strategy, fold = 'live', fold
        """,
    )


def coverage(cur) -> pd.DataFrame:
    """One row about the run behind the marts (none if backtest.runs lacks it)."""
    return _frame(
        cur,
        """
        SELECT data_end, stocks_tested, delisted_included,
            delisted_without_prices, board_history_unknown
        FROM idx.backtest.runs
        WHERE run_id = """
        + MARTS_RUN
        + """
        """,
        date_columns=["data_end"],
    )

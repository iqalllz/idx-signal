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

# record_check: a stock's record counts as known once it has this many earlier
# trades. Fewer than MIN_PAIR_TRADES on purpose: at 15, only the last two years
# have enough stocks to compare.
MIN_RECORD_TRADES = 5

# record_check: below this many trades in either group, a year is not compared.
MIN_GROUP_TRADES = 30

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
    "company_name",
    "params_json",
    "signal_date",
    "exit_reason",
    "last_close",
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
    "open_positions",
    "enough",
]

SUMMARY_COLUMNS = [
    "strategy",
    "trades",
    "win_rate",
    "median_net",
    "pooled_mean_net",
    "pairs_tested",
    "pairs_enough_trades",
    "pairs_qualified",
    "pairs_may_signal",
    "strategy_qualified",
    "chance_pairs",
    "luck_low",
    "luck_high",
    "luck_repeats",
    "grid_size",
]

# One daily bar, as the chart and rules.why() need it. The *_traded prices are
# what printed on the exchange; the adj_* ones are corrected for splits and
# dividends, and are what the strategies look at.
PRICE_COLUMNS = (
    "date, open_traded, high_traded, low_traded, close_traded, has_trade,"
    " volume, adj_high, adj_close, return_1d"
)

# Below this many closed trial trades the Live page says "too early".
TRIAL_MIN_TRADES = 20

GATE_COLUMNS = ["strategy", "on_trial", "passes", "fail_reason"]

# What the Portfolio page shows of backtest.portfolio_results.
PORTFOLIO_COLUMNS = [
    "portfolio",
    "period",
    "start_date",
    "end_date",
    "max_positions",
    "max_new_per_day",
    "is_main",
    "start_balance",
    "final_best",
    "worst_fall_best",
    "final_random_p50",
    "beaten_share",
    "random_runs",
    "trades_taken",
    "win_rate",
    "skipped_share",
    "verdict",
    "final_ihsg",
    "worst_fall_ihsg",
]

PORTFOLIO_DAILY_COLUMNS = ["date", "best", "random_p5", "random_p95", "ihsg"]

TRIAL_RESULT_COLUMNS = [
    "kind",
    "strategy",
    "signals",
    "held",
    "closed",
    "win_rate",
    "mean_net",
    "day_mean_net",
    "ihsg_mean",
]

# An entry that the liquidity estimate rejected was never sent in a digest, so
# it must not show up here as a signal either (the same rule as digest.py).
WAS_SENT = (
    "(not_filled_reason IS NULL OR"
    " not_filled_reason NOT IN ('liquidity_estimate', 'zero_lots_estimate'))"
)

# The longest look-back of any rule is 55 trading days. 120 calendar days holds
# that many, long holidays included.
SIGNAL_LOOKBACK_DAYS = 120

# "Recently" on the Today page: two weeks before the digest's day.
RECENT_DAYS = 14

# Every table the Strategies page reads. They are all written by the monthly
# backtest, so a share from before the first backtest has none of them.
BACKTEST_TABLES = [
    ("marts", "fct_strategy_performance"),
    ("marts", "fct_backtest_trade"),
    ("backtest", "runs"),
    ("backtest", "fold_params"),
    ("backtest", "chance_baseline"),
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

    `marts.fct_signal`, `signals.*` and the backtest tables can be missing on
    a fresh share, and a query on a missing table raises. Asking information_schema first lets those
    queries return an empty table instead.
    """
    row = cur.execute(
        "SELECT count(*) FROM information_schema.tables"
        " WHERE table_catalog = 'idx' AND table_schema = ? AND table_name = ?",
        [schema, table],
    ).fetchone()
    return row[0] > 0


def _backtest_ready(cur) -> bool:
    """Whether every table of the Strategies page exists (BACKTEST_TABLES)."""
    return all(_table_exists(cur, schema, table) for schema, table in BACKTEST_TABLES)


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


def data_version(cur) -> tuple:
    """Changes when the pages would show something else.

    The newest trading day, and the run on show of the backtest and of the simulation:
    both are written on days that add no trading day, such as the 1st of the month.
    """
    runs = []
    for schema, table in (
        ("marts", "fct_strategy_performance"),
        ("backtest", "portfolio_results"),
    ):
        run = None
        if _table_exists(cur, schema, table):
            run = cur.execute(
                f"SELECT max(run_id) FROM idx.{schema}.{table}"
            ).fetchone()[0]
        runs.append(run)
    return (data_end(cur), *runs)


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


def digest_is_late(cur, day: date) -> bool:
    """Whether the digest for `day` went out after a later day's prices were in."""
    if not _table_exists(cur, "signals", "digests"):
        return False
    row = cur.execute(
        "SELECT bool_or(late) FROM idx.signals.digests WHERE trading_date = ?", [day]
    ).fetchone()
    return bool(row[0])


def index_move(cur) -> dict | None:
    """The newest known IHSG close, its date, and the change from the one before.

    The newest index row can have no close for some hours (a later run fills
    it in), so rows without one are skipped: the page shows the last known
    close with its own date. `change` is None when there is nothing earlier.
    """
    rows = cur.execute(
        """
        SELECT date, close_traded FROM idx.marts.fct_daily_price
        WHERE ticker = ? AND close_traded IS NOT NULL
        ORDER BY date DESC LIMIT 2
        """,
        [INDEX_TICKER],
    ).fetchall()
    if not rows:
        return None
    day, close = rows[0]
    change = close / rows[1][1] - 1 if len(rows) == 2 else None
    return {"date": day, "close": close, "change": change}


def companies(cur) -> pd.DataFrame:
    """Every listed stock (the IHSG index is not a company), by ticker."""
    # dim_company is built from the IDX company list, which has no IHSG row,
    # but nothing enforces that; filtering by ticker costs nothing.
    return _frame(
        cur,
        """
        SELECT ticker, name, board, is_delisted, is_special_monitoring
        FROM idx.marts.dim_company
        WHERE ticker <> ?
        ORDER BY ticker
        """,
        [INDEX_TICKER],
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
            ticker, strategy, company_name, params_json, signal_date,
            exit_reason, last_close, days_held, return_to_date,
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
        ["signal_date"],
    )


def signal_prices(cur, day: date) -> pd.DataFrame:
    """Daily bars up to `day` of every stock with a new signal on `day`.

    rules.why() measures from these what made the rule fire. All stocks come in
    one query, so a day with many signals costs no more than a quiet one.
    """
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame()
    return _frame(
        cur,
        f"""
        SELECT ticker, {PRICE_COLUMNS}
        FROM idx.marts.fct_daily_price
        WHERE ticker IN (
                SELECT ticker FROM idx.marts.fct_signal
                WHERE status = 'signalled' AND signal_date = CAST(? AS DATE)
            )
            AND date BETWEEN CAST(? AS DATE) - {SIGNAL_LOOKBACK_DAYS}
                AND CAST(? AS DATE)
        ORDER BY ticker, date
        """,
        [day, day, day],
        ["date"],
    )


def past_returns(cur) -> pd.DataFrame:
    """Every closed out-of-sample trade of the pairs on the Today page.

    One row per trade (strategy, ticker, net_return), for the pairs that are
    waiting to be bought or are held. The cards draw one dot per row.
    """
    if not _table_exists(cur, "marts", "fct_signal") or not _table_exists(
        cur, "marts", "fct_backtest_trade"
    ):
        return pd.DataFrame(columns=["strategy", "ticker", "net_return"])
    return _frame(
        cur,
        """
        SELECT strategy, ticker, net_return
        FROM idx.marts.fct_backtest_trade
        WHERE exit_reason <> 'open_at_end'
            AND (strategy, ticker) IN (
                SELECT (strategy, ticker) FROM idx.marts.fct_signal
                WHERE status IN ('signalled', 'open', 'exit_signalled')
            )
        ORDER BY strategy, ticker, entry_date
        """,
    )


def recent_results(cur, day: date) -> pd.DataFrame:
    """Signals that ended in the two weeks up to `day`, newest first.

    Either the position was closed, or the buy never happened (not_filled).
    Without this, a finished trade would simply vanish from the Today page.
    """
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    return _frame(
        cur,
        f"""
        SELECT ticker, strategy, status, not_filled_reason, exit_reason,
            net_return, coalesce(exit_date, signal_date) AS ended
        FROM idx.marts.fct_signal
        WHERE status IN ('closed', 'not_filled') AND {WAS_SENT}
            AND coalesce(exit_date, signal_date)
                BETWEEN CAST(? AS DATE) - {RECENT_DAYS} AND CAST(? AS DATE)
        ORDER BY ended DESC, ticker, strategy
        """,
        [day, day],
        ["ended"],
    )


def signal_counts(cur) -> dict:
    """What became of every signal that was sent, as plain counts."""
    names = ["sent", "waiting", "not_filled", "held", "closed"]
    if not _table_exists(cur, "marts", "fct_signal"):
        return dict.fromkeys(names, 0)
    row = cur.execute(
        f"""
        SELECT
            count(*),
            count(*) FILTER (WHERE status = 'signalled'),
            count(*) FILTER (WHERE status = 'not_filled'),
            count(*) FILTER (WHERE status IN ('open', 'exit_signalled')),
            count(*) FILTER (WHERE status = 'closed')
        FROM idx.marts.fct_signal
        WHERE {WAS_SENT}
        """
    ).fetchone()
    return dict(zip(names, row, strict=True))


def held_positions(cur) -> pd.DataFrame:
    """Every position still held, by ticker."""
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    return _frame(
        cur,
        """
        SELECT ticker, strategy, status, params_json, days_held, return_to_date
        FROM idx.marts.fct_signal
        WHERE status IN ('open', 'exit_signalled')
        ORDER BY ticker, strategy
        """,
    )


def closed_trades(cur) -> pd.DataFrame:
    """Every closed live trade, newest exit first, with the mean it was promised."""
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    return _frame(
        cur,
        """
        SELECT ticker, strategy, exit_date, net_return, mean_net
        FROM idx.marts.fct_signal
        WHERE status = 'closed'
        ORDER BY exit_date DESC, ticker, strategy
        """,
        date_columns=["exit_date"],
    )


def live_signals(cur, ticker: str) -> pd.DataFrame:
    """Every live signal of one stock that was sent in a digest, newest first."""
    if not _table_exists(cur, "marts", "fct_signal"):
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    return _frame(
        cur,
        f"""
        SELECT * FROM idx.marts.fct_signal
        WHERE ticker = ? AND {WAS_SENT}
        ORDER BY signal_date DESC, strategy
        """,
        [ticker],
        SIGNAL_DATE_COLUMNS,
    )


def live_vs_backtest(cur) -> pd.DataFrame:
    """Per strategy: how live trades did against what the digest quoted.

    "Live" counts only closed positions. "Quoted" is the out-of-sample record
    stored on those same closed rows (what the digest said when it sent each
    signal), averaged so that each live trade counts once, exactly like the
    live mean: like is compared with like. avg() skips rows where a quoted
    figure is missing. Still-held positions (open, or with an exit signalled)
    are only counted.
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
            avg(mean_net) FILTER (WHERE status = 'closed') AS quoted_mean_net,
            avg(win_rate) FILTER (WHERE status = 'closed') AS quoted_win_rate,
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
        f"""
        SELECT {PRICE_COLUMNS}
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
    return above 0, then the strategy as a whole being profitable. A pair that
    meets all three and still may not signal belongs to a new rule, which the
    pipeline keeps out of the digest.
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
                WHEN may_signal THEN 'qualified'
                WHEN pair_qualified AND strategy_qualified THEN 'new rule under test'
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
    Also False when the tables do not exist yet.
    """
    if not _backtest_ready(cur):
        return False
    row = cur.execute(
        f"SELECT count(*) FROM idx.backtest.runs WHERE run_id = {MARTS_RUN}"
    ).fetchone()
    return row[0] > 0


def strategy_summary(cur) -> pd.DataFrame:
    """Per strategy: pooled out-of-sample result next to what chance gives.

    trades, win_rate, median_net, pooled_mean_net
                       - over all closed trades (open_at_end trades have no real
                         exit yet, so they are left out)
    pairs_tested       - stocks tried
    pairs_enough_trades - stocks with enough trades to be judged at all
    pairs_qualified    - pairs passing the pair rule (enough trades, mean
                         above 0): the same rule chance_pairs counts
    pairs_may_signal   - pairs that also belong to a strategy that is
                         profitable overall: the ones live signals come from
    strategy_qualified - whether the strategy as a whole is profitable
    chance_pairs       - pairs passing the pair rule on average when the same
                         trades, with the same holding lengths, are placed on
                         random entry dates (20 repeats; backtest.chance_baseline)
    luck_low, luck_high, luck_repeats
                       - the fewest and the most in one repeat, and how many
                         repeats there were
    grid_size          - parameter sets tried per tuning (backtest.runs.grid_sizes)
    """
    if not _backtest_ready(cur):
        return pd.DataFrame(columns=SUMMARY_COLUMNS)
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
            SELECT
                strategy,
                count(*) AS trades,
                avg(CAST(net_return > 0 AS DOUBLE)) AS win_rate,
                median(net_return) AS median_net,
                avg(net_return) AS pooled_mean_net
            FROM idx.marts.fct_backtest_trade
            WHERE exit_reason <> 'open_at_end'
            GROUP BY strategy
        ),
        pairs AS (
            SELECT
                strategy,
                count(*) AS pairs_tested,
                count(*) FILTER (WHERE trades >= ?) AS pairs_enough_trades,
                count(*) FILTER (WHERE pair_qualified) AS pairs_qualified,
                count(*) FILTER (WHERE may_signal) AS pairs_may_signal,
                -- The same value on every row of a strategy.
                bool_or(strategy_qualified) AS strategy_qualified
            FROM idx.marts.fct_strategy_performance
            GROUP BY strategy
        ),
        chance AS (
            SELECT
                strategy,
                avg(pairs_qualified) AS chance_pairs,
                min(pairs_qualified) AS luck_low,
                max(pairs_qualified) AS luck_high,
                count(*) AS luck_repeats
            FROM idx.backtest.chance_baseline
            WHERE run_id = """
        + MARTS_RUN
        + """
            GROUP BY strategy
        )
        SELECT
            pairs.strategy,
            coalesce(pooled.trades, 0) AS trades,
            pooled.win_rate,
            pooled.median_net,
            pooled.pooled_mean_net,
            pairs.pairs_tested,
            pairs.pairs_enough_trades,
            pairs.pairs_qualified,
            pairs.pairs_may_signal,
            pairs.strategy_qualified,
            chance.chance_pairs,
            chance.luck_low,
            chance.luck_high,
            chance.luck_repeats,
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
        [MIN_PAIR_TRADES],
    )


def yearly_results(cur) -> pd.DataFrame:
    """Per strategy and year of buying: closed trades and their mean return.

    One pooled average can hide that all the profit came from a single year.
    """
    if not _backtest_ready(cur):
        return pd.DataFrame(columns=["strategy", "year", "trades", "mean_net"])
    return _frame(
        cur,
        """
        SELECT strategy, year(entry_date) AS year, count(*) AS trades,
            avg(net_return) AS mean_net
        FROM idx.marts.fct_backtest_trade
        WHERE exit_reason <> 'open_at_end'
        GROUP BY strategy, year(entry_date)
        ORDER BY strategy, year
        """,
    )


def record_check(cur) -> pd.DataFrame:
    """Do stocks with a good record do better in the year that follows?

    For each year, every stock is judged on its trades that were already sold
    before 1 January: a good record is a mean above 0, a poor one is not. Then
    the two groups' trades bought in that year are compared. This is how the
    signals pick their stocks, tested on years the judgement could not see.

    One row per strategy and year: how many trades each group made, and their
    mean return (missing when a group made none).
    """
    if not _backtest_ready(cur):
        return pd.DataFrame(
            columns=[
                "strategy",
                "year",
                "good_trades",
                "good_mean",
                "poor_trades",
                "poor_mean",
            ]
        )
    return _frame(
        cur,
        """
        WITH trades AS (
            SELECT strategy, ticker, exit_date, net_return,
                year(entry_date) AS year
            FROM idx.marts.fct_backtest_trade
            WHERE exit_reason <> 'open_at_end'
        ),
        years AS (
            SELECT DISTINCT year FROM trades
        ),
        judged AS (
            SELECT years.year, trades.strategy, trades.ticker,
                avg(trades.net_return) > 0 AS good
            FROM years
            INNER JOIN trades ON trades.exit_date < make_date(years.year, 1, 1)
            GROUP BY years.year, trades.strategy, trades.ticker
            HAVING count(*) >= ?
        )
        SELECT
            strategy,
            year,
            count(*) FILTER (WHERE good) AS good_trades,
            avg(net_return) FILTER (WHERE good) AS good_mean,
            count(*) FILTER (WHERE NOT good) AS poor_trades,
            avg(net_return) FILTER (WHERE NOT good) AS poor_mean
        FROM judged
        INNER JOIN trades USING (strategy, ticker, year)
        GROUP BY strategy, year
        ORDER BY strategy, year
        """,
        [MIN_RECORD_TRADES],
    )


def fold_params(cur) -> pd.DataFrame:
    """The parameter set chosen per strategy and fold; the live fold comes last."""
    if not _backtest_ready(cur):
        return pd.DataFrame(columns=["strategy", "fold", "params_key"])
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
    if not _backtest_ready(cur):
        return pd.DataFrame(
            columns=[
                "data_end",
                "stocks_tested",
                "delisted_included",
                "delisted_without_prices",
                "board_history_unknown",
            ]
        )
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


# --- the rule gate and the rules on trial --------------------------------------


def rule_gate(cur) -> pd.DataFrame:
    """Per rule: does it pass the test of the whole rule, and if not, why.

    on_trial marks a new rule, which sends no signals whether it passes or not.
    Empty until the first backtest that has the gate.
    """
    if not _table_exists(cur, "backtest", "rule_gate") or not _backtest_ready(cur):
        return pd.DataFrame(columns=GATE_COLUMNS)
    return _frame(
        cur,
        f"""
        SELECT {", ".join(GATE_COLUMNS)}
        FROM idx.backtest.rule_gate
        WHERE run_id = {MARTS_RUN}
        ORDER BY strategy
        """,
    )


def portfolio_results(cur) -> pd.DataFrame:
    """The simulation with limited money: a row per portfolio, period and setting.

    Empty until `idx portfolio` has run for the backtest on show: a result of an
    older backtest would not match the other pages.
    """
    if not _table_exists(cur, "backtest", "portfolio_results") or not _backtest_ready(
        cur
    ):
        return pd.DataFrame(columns=PORTFOLIO_COLUMNS)
    return _frame(
        cur,
        f"""
        SELECT {", ".join(PORTFOLIO_COLUMNS)}
        FROM idx.backtest.portfolio_results
        WHERE run_id = {MARTS_RUN}
        ORDER BY period, portfolio, start_balance, max_positions, max_new_per_day
        """,
        date_columns=["start_date", "end_date"],
    )


def portfolio_daily(cur, portfolio: str, period: str, start: int) -> pd.DataFrame:
    """One portfolio day by day (main limits), starting with `start` rupiah."""
    if not _table_exists(cur, "backtest", "portfolio_daily") or not _backtest_ready(
        cur
    ):
        return pd.DataFrame(columns=PORTFOLIO_DAILY_COLUMNS)
    return _frame(
        cur,
        f"""
        SELECT {", ".join(PORTFOLIO_DAILY_COLUMNS)}
        FROM idx.backtest.portfolio_daily
        WHERE run_id = {MARTS_RUN}
          AND portfolio = ? AND period = ? AND start_balance = ?
        ORDER BY date
        """,
        [portfolio, period, start],
        date_columns=["date"],
    )


def trial_start(cur) -> date | None:
    """The last day before the trial: its signals all come after it."""
    if not _table_exists(cur, "signals", "trial_snapshot_runs"):
        return None
    return cur.execute(
        "SELECT min(data_end) FROM idx.signals.trial_snapshot_runs"
    ).fetchone()[0]


def trial_results(cur) -> pd.DataFrame:
    """The rules on trial next to the rules in the digest, since the trial began.

    kind               - 'trial' or 'live'
    signals            - entry signals after trial_start (without the ones the
                         liquidity estimate rejected: those are never sent)
    held, closed       - positions still held, and finished ones
    win_rate, mean_net - over the closed trades, after fees
    day_mean_net       - the same trades, but every signal day counts once
    ihsg_mean          - what IHSG did over the same holding times: from the last
                         close before buying to the last close before selling
                         (trades happen at the open)
    """
    start = trial_start(cur)
    if start is None or not _table_exists(cur, "marts", "fct_trial_signal"):
        return pd.DataFrame(columns=TRIAL_RESULT_COLUMNS)
    columns = (
        "strategy, signal_date, status, not_filled_reason, entry_date, exit_date,"
        " net_return"
    )
    both = f"SELECT 'trial' AS kind, {columns} FROM idx.marts.fct_trial_signal"
    if _table_exists(cur, "marts", "fct_signal"):
        both += f" UNION ALL SELECT 'live', {columns} FROM idx.marts.fct_signal"
    return _frame(
        cur,
        f"""
        WITH signals AS ({both}),
        ihsg AS (
            SELECT date, adj_close FROM idx.marts.fct_daily_price
            WHERE is_index AND adj_close IS NOT NULL
        ),
        since AS (
            SELECT
                s.*,
                CASE WHEN status = 'closed' THEN net_return END AS result,
                CASE WHEN status = 'closed'
                    THEN sold.adj_close / bought.adj_close - 1 END AS ihsg_return
            FROM signals AS s
            ASOF LEFT JOIN ihsg AS bought ON s.entry_date > bought.date
            ASOF LEFT JOIN ihsg AS sold ON s.exit_date > sold.date
            WHERE signal_date > ? AND {WAS_SENT}
        ),
        days AS (
            SELECT kind, strategy, avg(day_mean) AS day_mean_net
            FROM (
                SELECT kind, strategy, avg(result) AS day_mean
                FROM since
                GROUP BY kind, strategy, signal_date
            )
            GROUP BY kind, strategy
        )
        SELECT
            kind,
            strategy,
            count(*) AS signals,
            count(*) FILTER (WHERE status IN ('open', 'exit_signalled')) AS held,
            count(result) AS closed,
            avg(CAST(result > 0 AS DOUBLE)) AS win_rate,
            avg(result) AS mean_net,
            any_value(day_mean_net) AS day_mean_net,
            avg(ihsg_return) AS ihsg_mean
        FROM since
        INNER JOIN days USING (kind, strategy)
        GROUP BY kind, strategy
        ORDER BY kind DESC, strategy
        """,
        [start],
    )

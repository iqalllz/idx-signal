"""Render the backtest report (Markdown) from the warehouse.

The report reads only warehouse tables: the five `backtest.*` tables written
by `idx backtest` and the two dbt marts built from them. It never recomputes
a result, so the report cannot disagree with the data the marts hold.

The file is a private demo report: it goes to data/reports/ (git-ignored),
because signals and results must not end up in the repository.

Two choices worth knowing:
- Pooled numbers leave out `open_at_end` trades (no real exit yet), the same
  rule the performance mart uses.
- Per-stock results are limited to the top 10 qualifying pairs; everything
  else is aggregated.
"""

import json
from pathlib import Path

import duckdb
import pandas as pd

DISCLAIMER = "Strategy output based on past data, not investment advice."
TOP_PAIRS = 10


class NoResultsError(RuntimeError):
    """The warehouse has no backtest run (or its marts) to report on."""


def _query(con, sql: str) -> pd.DataFrame:
    try:
        return con.execute(sql).df()
    except duckdb.CatalogException:
        # A missing backtest.* table or mart: nothing has been run (or built).
        raise NoResultsError(
            "No backtest results found: run `idx backtest` first."
        ) from None


def _pct(value) -> str:
    return "n/a" if pd.isna(value) else f"{100 * value:.1f}%"


def _table(headers: list[str], rows: list[list]) -> list[str]:
    """A Markdown table as lines; every cell is turned into text."""
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("|" + "|".join("---" for _ in headers) + "|")
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return lines


def _pooled_section(con) -> list[str]:
    """Pooled out-of-sample results per strategy, next to the benchmarks."""
    pooled = _query(
        con,
        """
        SELECT strategy,
               count(*) AS trades,
               avg(CASE WHEN net_return > 0 THEN 1.0 ELSE 0.0 END) AS win_rate,
               avg(net_return) AS mean_net
        FROM marts.fct_backtest_trade
        WHERE exit_reason <> 'open_at_end'
        GROUP BY strategy ORDER BY strategy
        """,
    )
    # Per-pair, whole-window figures (the like-for-like comparison). Pairs that
    # never traded would only dilute the medians, so only traded pairs count.
    # Buy-and-hold means are dominated by a few multi-baggers, so the median
    # leads and the mean is shown only beside it, clearly labelled.
    bench = _query(
        con,
        """
        SELECT strategy,
               median(total_compounded) AS strategy_median,
               median(exposure_pct) AS exposure_median,
               median(buy_and_hold_return) AS bh_median,
               avg(buy_and_hold_return) AS bh_mean,
               count(*) FILTER (WHERE buy_and_hold_return > 3.0) AS bh_over_300,
               max(ihsg_return) AS ihsg
        FROM marts.fct_strategy_performance
        WHERE trades > 0
        GROUP BY strategy
        """,
    ).set_index("strategy")
    rows = []
    for r in pooled.itertuples():
        b = bench.loc[r.strategy] if r.strategy in bench.index else None
        rows.append(
            [
                r.strategy,
                r.trades,
                _pct(r.win_rate),
                _pct(r.mean_net),
                "n/a" if b is None else _pct(b.strategy_median),
                "n/a" if b is None else f"{b.exposure_median:.1f}%",
                "n/a" if b is None else _pct(b.bh_median),
                "n/a" if b is None else _pct(b.bh_mean),
                "n/a" if b is None else int(b.bh_over_300),
                "n/a" if b is None else _pct(b.ihsg),
            ]
        )
    return [
        "## Pooled out-of-sample results",
        "",
        (
            "Closed trades only (positions still open on the last day are left out). "
            "Like-for-like columns: median strategy return per pair (all trades "
            "compounded over the window), median buy-and-hold per pair and IHSG "
            "are all whole-window returns per stock, so compare those with each "
            "other. Win rate and mean net are per-trade figures, after fees, and "
            "are not comparable with the whole-window columns. The buy-and-hold "
            "mean is dominated by a few multi-baggers, so read the median; "
            "'Stocks above +300%' counts them."
        ),
        "",
        *_table(
            [
                "Strategy",
                "Trades",
                "Win rate",
                "Mean net / trade",
                "Strategy return (median per pair)",
                "Time in market (median)",
                "Buy-and-hold (median)",
                "Buy-and-hold (mean)",
                "Stocks above +300%",
                "IHSG",
            ],
            rows,
        ),
    ]


def _chance_section(con) -> list[str]:
    qualified = _query(
        con,
        """
        SELECT strategy,
               count(*) FILTER (WHERE pair_qualified) AS qualifying_pairs,
               count(*) FILTER (WHERE may_signal) AS may_signal_pairs,
               count(*) AS pairs_tested,
               bool_or(strategy_qualified) AS strategy_qualified
        FROM marts.fct_strategy_performance
        GROUP BY strategy ORDER BY strategy
        """,
    )
    chance = _query(
        con,
        """
        SELECT strategy, avg(pairs_qualified) AS chance_avg, count(*) AS repeats
        FROM backtest.chance_baseline GROUP BY strategy
        """,
    ).set_index("strategy")
    rows = []
    for r in qualified.itertuples():
        c = chance.loc[r.strategy] if r.strategy in chance.index else None
        rows.append(
            [
                r.strategy,
                "yes" if r.strategy_qualified else "no",
                r.qualifying_pairs,
                r.may_signal_pairs,
                r.pairs_tested,
                "n/a" if c is None else f"{c.chance_avg:.1f}",
                "n/a" if c is None else int(c.repeats),
            ]
        )
    return [
        "## Qualifying pairs versus chance",
        "",
        (
            "A pair qualifies with at least 15 trades and a mean net return above "
            "zero. The chance column is the average number of pairs that qualify "
            "when the same number of trades is placed at random dates, so a real "
            "edge shows as qualifying pairs well above chance. 'May signal' counts "
            "the qualifying pairs whose strategy is also positive overall "
            "(mean net return of all its closed trades above zero): the pairs "
            "phase 5 may send live signals for."
        ),
        "",
        *_table(
            [
                "Strategy",
                "Strategy qualified",
                "Qualifying pairs",
                "May signal",
                "Pairs tested",
                "Chance (avg pairs)",
                "Repeats",
            ],
            rows,
        ),
    ]


def _gate_section(con) -> list[str]:
    (stored,) = con.execute(
        "SELECT count(*) FROM information_schema.tables"
        " WHERE table_catalog = current_database()"
        " AND table_schema = 'backtest' AND table_name = 'rule_gate'"
    ).fetchone()
    if not stored:  # a backtest from before the gate existed
        return [
            "## Which rules pass the gate",
            "",
            "Not judged yet: run `idx backtest` again.",
        ]
    gate = _query(
        con, "SELECT * FROM backtest.rule_gate ORDER BY passes DESC, strategy"
    )
    rows = [
        [
            r.strategy,
            "yes" if r.passes else "no",
            "" if r.passes else r.fail_reason,
            f"{r.years_positive} of {r.years_judged}",
            r.trades,
            _pct(r.win_rate),
            _pct(r.mean_net),
            _pct(r.random_p99_mean_net),
            _pct(r.day_mean_net),
            _pct(r.random_p99_day_mean_net),
            _pct(r.busiest_days_share),
            "yes" if r.on_trial else "no",
        ]
        for r in gate.itertuples()
    ]
    return [
        "## Which rules pass the gate",
        "",
        (
            "The gate judges a whole rule, not single stocks. It needs at least 3 "
            "good years of the last 4, and two averages that are above zero and "
            "above 99% of 1,000 runs with random dates (only made for a rule that "
            "meets the rest): the mean per trade, and the day mean, where every signal day counts the same however many stocks "
            "it named. A rule that passes is tried live without being sent. 'On "
            "trial' marks the rules that may not send signals at all yet."
        ),
        "",
        *_table(
            [
                "Strategy",
                "Passes",
                "Why not",
                "Good years",
                "Trades",
                "Win rate",
                "Mean net",
                "99% of random means are below",
                "Day mean",
                "99% of random day means are below",
                "Trades on the 10 busiest days",
                "On trial",
            ],
            rows,
        ),
    ]


def _portfolio_section(con, run_id: str) -> list[str]:
    """The simulation with limited money (portfolio/run.py), when it was run."""
    heading = ["## With limited money", ""]
    try:
        rows = con.execute(
            "SELECT * FROM backtest.portfolio_results WHERE run_id = ?"
            " ORDER BY period, portfolio, start_balance, max_positions,"
            " max_new_per_day",
            [run_id],
        ).df()
    except duckdb.CatalogException:  # the simulation has never been run
        rows = pd.DataFrame()
    if rows.empty:
        return [
            *heading,
            "Not simulated for this backtest yet: run `idx portfolio`.",
        ]

    def millions(rupiah) -> str:
        return f"{rupiah / 1e6:,.1f}"

    main = rows[rows["is_main"]]
    limits = main.iloc[0]
    result_rows = [
        [
            r.portfolio,
            r.period,
            millions(r.final_best),
            millions(r.final_ihsg),
            _pct(r.worst_fall_best),
            _pct(r.worst_fall_ihsg),
            f"{millions(r.final_random_p5)} to {millions(r.final_random_p95)}",
            _pct(r.beaten_share),
            r.trades_taken,
            _pct(r.win_rate),
            r.verdict,
        ]
        for r in main.itertuples()
    ]

    def growth(chosen: pd.DataFrame, label) -> list[str]:
        """One row per portfolio and period, one column per setting."""
        headers, table = ["Portfolio", "Period"], []
        for (period, name), group in chosen.groupby(["period", "portfolio"]):
            headers = ["Portfolio", "Period", *(label(r) for r in group.itertuples())]
            changes = group["final_best"] / group["start_balance"] - 1
            table.append([name, period, *(_pct(c) for c in changes)])
        return _table(headers, table)

    same_limits = (rows["max_positions"] == limits["max_positions"]) & (
        rows["max_new_per_day"] == limits["max_new_per_day"]
    )
    same_money = rows["start_balance"] == limits["start_balance"]
    return [
        *heading,
        (
            f"The saved trades again, with Rp{limits['start_balance'] / 1e6:.0f} "
            f"million, at most {limits['max_positions']} stocks and "
            f"{limits['max_new_per_day']} new buys a day, best record first. "
            "Amounts are in millions of rupiah. The random range holds 90% of the "
            "runs that chose by chance; the record helps only when it beats more "
            "than 99% of them."
        ),
        "",
        *_table(
            [
                "Portfolio",
                "Period",
                "Final",
                "IHSG",
                "Worst fall",
                "IHSG worst fall",
                "Random range",
                "Random runs beaten",
                "Trades",
                "Win rate",
                "Picking by record",
            ],
            result_rows,
        ),
        "",
        "Result by starting money, with the same limits:",
        "",
        *growth(rows[same_limits], lambda r: f"Rp{r.start_balance / 1e6:.0f}m"),
        "",
        "Result by limits (most stocks held / new buys a day):",
        "",
        *growth(rows[same_money], lambda r: f"{r.max_positions} / {r.max_new_per_day}"),
    ]


def _params_section(con, grid_sizes: dict) -> list[str]:
    folds = _query(
        con,
        """
        SELECT strategy, fold, params_key, sets_tried, sets_eligible,
               tune_trades, tune_mean_net
        FROM backtest.fold_params ORDER BY strategy, fold
        """,
    )
    rows = []
    for r in folds.itertuples():
        chosen = r.params_key if r.params_key else "no eligible set"
        rows.append(
            [
                r.strategy,
                r.fold,
                chosen,
                f"{r.sets_eligible} of {r.sets_tried}",
                r.tune_trades,
                _pct(r.tune_mean_net),
            ]
        )
    # Stability: a strategy that picks a different set every fold is chasing noise.
    stability = []
    for strategy, group in folds.groupby("strategy"):
        chosen = group["params_key"].dropna()
        stability.append(
            f"- {strategy}: {chosen.nunique()} different parameter sets in "
            f"{len(group)} folds (grid of {grid_sizes.get(strategy, '?')})"
        )
    return [
        "## Parameters chosen per fold",
        "",
        (
            "Each fold tunes on earlier data only. Sets tried is the size of the "
            "grid: the more sets tried, the more luck can look like skill. "
            "The tuning columns are in-sample (the data the set was picked on), "
            "so they are not results."
        ),
        "",
        *_table(
            [
                "Strategy",
                "Fold",
                "Chosen set",
                "Eligible",
                "In-sample (tuning) trades",
                "In-sample (tuning) mean",
            ],
            rows,
        ),
        "",
        "Stability:",
        "",
        *stability,
    ]


def _skips_section(con) -> list[str]:
    skips = _query(
        con,
        """
        SELECT strategy,
               CAST(sum(ara_no_fill) AS BIGINT) AS ara_no_fill, CAST(sum(liquidity) AS BIGINT) AS liquidity,
               CAST(sum(zero_lots) AS BIGINT) AS zero_lots, CAST(sum(no_trade_day) AS BIGINT) AS no_trade_day,
               CAST(sum(overlap) AS BIGINT) AS overlap
        FROM backtest.skips GROUP BY strategy ORDER BY strategy
        """,
    )
    rows = [
        [
            r.strategy,
            r.ara_no_fill,
            r.liquidity,
            r.zero_lots,
            r.no_trade_day,
            r.overlap,
        ]
        for r in skips.itertuples()
    ]
    return [
        "## Skipped signals",
        "",
        (
            "Entry signals that could not be traded, so they are not in the "
            "results. Overlap counts trades dropped because the previous "
            "fold's trade in the same stock was still open when the next "
            "fold's chosen set entered (one position per strategy and stock)."
        ),
        "",
        *_table(
            [
                "Strategy",
                "ARA no fill",
                "Liquidity",
                "Zero lots",
                "No trade day",
                "Overlap",
            ],
            rows,
        ),
    ]


def _coverage_section(con, run: pd.Series) -> list[str]:
    counts = _query(
        con,
        """
        SELECT count(*) FILTER (WHERE exit_reason = 'forced_exit') AS forced_exit,
               count(*) FILTER (WHERE exit_reason = 'open_at_end') AS open_at_end,
               count(*) FILTER (WHERE board_history_unknown) AS board_trades
        FROM marts.fct_backtest_trade
        """,
    ).iloc[0]
    return [
        "## Coverage and survivorship",
        "",
        f"- Stocks tested: {run.stocks_tested}",
        f"- Delisted stocks included: {run.delisted_included}",
        f"- Delisted stocks without prices: {run.delisted_without_prices}",
        (
            f"- Stocks with board_history_unknown (now on Akselerasi or Pemantauan "
            f"Khusus, so main-board rules for their history are uncertain): "
            f"{run.board_history_unknown}"
        ),
        f"- Trades on board_history_unknown stocks: {counts.board_trades}",
        (
            f"- forced_exit trades (stock stopped trading while held): "
            f"{counts.forced_exit}"
        ),
        (
            f"- Trades still open on the last day (excluded from results): "
            f"{counts.open_at_end}"
        ),
        "",
        (
            "**Survivorship bias.** Backtests include delisted stocks wherever their "
            f"price history can be found. {run.delisted_without_prices} delisted "
            "stocks are missing (no price history), so results are biased upward."
        ),
    ]


def _top_pairs_section(con) -> list[str]:
    top = _query(
        con,
        f"""
        SELECT ticker, strategy, trades, win_rate, mean_net,
               buy_and_hold_return, max_drawdown
        FROM marts.fct_strategy_performance
        WHERE pair_qualified
        ORDER BY mean_net DESC, ticker, strategy
        LIMIT {TOP_PAIRS}
        """,
    )
    rows = [
        [
            r.ticker,
            r.strategy,
            r.trades,
            _pct(r.win_rate),
            _pct(r.mean_net),
            _pct(r.buy_and_hold_return),
            _pct(r.max_drawdown),
        ]
        for r in top.itertuples()
    ]
    return [
        f"## Top {TOP_PAIRS} qualifying pairs",
        "",
        (
            "Ranked by mean net return per trade. The best of many pairs is "
            "partly luck: compare with the chance column above."
        ),
        "",
        *_table(
            [
                "Ticker",
                "Strategy",
                "Trades",
                "Win rate",
                "Mean net",
                "Buy-and-hold",
                "Max drawdown",
            ],
            rows,
        ),
    ]


def _check_marts_match_run(con, run_id: str) -> None:
    """Refuse to report when a mart was built from another run.

    `idx backtest` commits the backtest.* tables first and builds the marts
    afterwards. If dbt fails in between, the marts still hold the previous
    run, and a report would silently mix two runs.
    """
    for mart in ("fct_backtest_trade", "fct_strategy_performance"):
        found = _query(con, f"SELECT DISTINCT run_id FROM marts.{mart}")
        if (found["run_id"] != run_id).any():
            raise NoResultsError(
                "Results and marts are from different runs: rerun `idx backtest`."
            )


def build_report(con) -> tuple[str, str]:
    """Return (YYYY-MM of the run's data end, the report as Markdown)."""
    runs = _query(con, "SELECT * FROM backtest.runs ORDER BY run_at DESC LIMIT 1")
    if runs.empty:
        raise NoResultsError("No backtest results found: run `idx backtest` first.")
    run = runs.iloc[0]
    _check_marts_match_run(con, run.run_id)
    data_end = pd.Timestamp(run.data_end)
    grid_sizes = json.loads(run.grid_sizes)

    sections = [
        _pooled_section(con),
        _chance_section(con),
        _gate_section(con),
        _portfolio_section(con, run.run_id),
        _params_section(con, grid_sizes),
        _skips_section(con),
        _coverage_section(con, run),
        _top_pairs_section(con),
    ]
    header = [
        f"# Backtest report, data to {data_end.date()}",
        "",
        (
            f"Run at {pd.Timestamp(run.run_at):%Y-%m-%d %H:%M} UTC, "
            f"commit {run.git_commit}."
        ),
        "",
        f"_{DISCLAIMER}_",
    ]
    body = ["\n".join(lines) for lines in sections]
    footer = f"_{DISCLAIMER}_"
    text = "\n".join(header) + "\n\n" + "\n\n".join(body) + "\n\n" + footer + "\n"
    return f"{data_end:%Y-%m}", text


def write_report(con, folder: Path) -> Path:
    """Write backtest-YYYY-MM.md into `folder` (created if missing)."""
    month, text = build_report(con)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"backtest-{month}.md"
    path.write_text(text, encoding="utf-8")
    return path

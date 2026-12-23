"""Command line interface: `idx <command>`.

Each command is a thin wrapper that wires config and dates to a module
function, so the logic stays testable without going through the CLI.
"""

import contextlib
import html
import os
import subprocess
import time
from datetime import date
from pathlib import Path
from typing import Annotated

import duckdb
import pandas as pd
import typer

from idx_signal import cloud, config, dashboard_access, warehouse
from idx_signal.backtest import report
from idx_signal.backtest.baseline import chance_baseline, random_averages
from idx_signal.backtest.data import load_companies, load_ihsg, load_prices
from idx_signal.backtest.gate import rule_gate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.store import write_results
from idx_signal.backtest.walkforward import (
    first_test_year,
    qualify,
    run_walkforward,
)
from idx_signal.coverage import coverage_report, summary
from idx_signal.portfolio.run import run_portfolios
from idx_signal.portfolio.store import RunChanged, load_trades, write_portfolios
from idx_signal.prices import backfill_prices
from idx_signal.signals.run import (
    SignalsFailed,
    resend_digest,
    run_signals,
    summary_line,
)
from idx_signal.signals.snapshot import build_snapshot, build_trial_snapshot
from idx_signal.signals.store import clear_snapshots, write_snapshot
from idx_signal.signals.telegram import (
    TelegramError,
    credentials_from_env,
    send_messages,
)
from idx_signal.signals.trial import run_trial
from idx_signal.signals.trial import summary_line as trial_summary_line
from idx_signal.transform import DAILY_EXCLUDES, ensure_packages, run_dbt
from idx_signal.universe import (
    SEEDS_DIR,
    load_daftar_saham,
    refresh_universe,
    write_seed_companies,
)
from idx_signal.warehouse import create_raw_views, ensure_actions_view

# No local variables in tracebacks: a token must never be printable.
app = typer.Typer(
    help="Collect Indonesian stock data into raw Parquet files.",
    pretty_exceptions_show_locals=False,
)

SEED_COMPANIES_PATH = SEEDS_DIR / "companies.csv"
NO_UNIVERSE_MESSAGE = "No universe found: run `idx universe` first."
NO_RAW_DATA_MESSAGE = (
    "No raw data found: run `idx universe` and `idx backfill-prices` first."
)


def _today() -> date:
    """Today in Jakarta (see config.today_jakarta); a seam tests can patch."""
    return config.today_jakarta()


def _parse_date(option: str, text: str) -> date:
    """Parse YYYY-MM-DD, turning a bad value into a clean CLI error."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise typer.BadParameter(f"{option}: {text!r} is not YYYY-MM-DD") from None


@app.command()
def universe() -> None:
    """Fetch today's list of IDX tickers (including delisted ones) and save it."""
    result = refresh_universe(_today())
    typer.echo(f"Saved universe: {len(result)} tickers")


@app.command("seed-companies")
def seed_companies(
    xlsx: Annotated[
        Path, typer.Argument(help="The hand-downloaded Daftar Saham .xlsx.")
    ],
) -> None:
    """Regenerate seeds/companies.csv from IDX's Daftar Saham Excel file."""
    companies = load_daftar_saham(xlsx)
    write_seed_companies(companies, SEED_COMPANIES_PATH)
    typer.echo(f"Wrote {len(companies)} companies to {SEED_COMPANIES_PATH}")


@app.command("backfill-prices")
def backfill_prices_cmd(
    start: Annotated[
        str, typer.Option(help="First day of history, YYYY-MM-DD.")
    ] = config.BACKFILL_START.isoformat(),
    end: Annotated[
        str | None, typer.Option(help="Last day, YYYY-MM-DD; default today.")
    ] = None,
    load_date: Annotated[
        str | None,
        typer.Option(
            help="Folder date for saved files, YYYY-MM-DD; default today. "
            "Pass the original run's date to resume an interrupted run."
        ),
    ] = None,
) -> None:
    """Download daily prices for every ticker in the latest universe plus IHSG.

    Tickers already saved under the same load date are skipped, so an
    interrupted run can be resumed with --load-date set to the original date
    (the default, today, changes at midnight Jakarta time).
    """
    start_date = _parse_date("--start", start)
    end_date = _parse_date("--end", end) if end else _today()
    load = _parse_date("--load-date", load_date) if load_date else _today()
    if start_date > end_date:
        raise typer.BadParameter(f"--start {start_date} is after --end {end_date}")
    con = warehouse.connect()
    views = create_raw_views(con)
    # Check the view exists first: querying a missing `raw.universe` would make
    # DuckDB look for a Python variable named `universe` instead of failing.
    try:
        has_view = "raw.universe" in views
        rows = (
            con.execute(
                """
                SELECT ticker FROM raw.universe
                WHERE CAST(load_date AS DATE) =
                      (SELECT MAX(CAST(load_date AS DATE)) FROM raw.universe)
                ORDER BY ticker
                """
            ).fetchall()
            if has_view
            else []
        )
    finally:
        con.close()
    if not rows:
        typer.echo(NO_UNIVERSE_MESSAGE)
        raise typer.Exit(code=1)

    tickers = [r[0] for r in rows]
    # Printed before the slow download so the date survives a crash or Ctrl-C.
    typer.echo(
        f"load_date used: {load} (to resume an interrupted run, "
        f"pass --load-date {load})"
    )
    empty = backfill_prices(tickers, start_date, end_date, load)
    typer.echo(
        f"Done: {len(tickers)} tickers requested, {len(empty)} empty "
        f"(expected for delisted companies). load_date used: {load}."
    )


@app.command("init-warehouse")
def init_warehouse() -> None:
    """Create or refresh the DuckDB views over the raw Parquet files."""
    con = warehouse.connect()
    views = create_raw_views(con)
    con.close()
    typer.echo("Views: " + (", ".join(views) or "(none; no raw data yet)"))


@app.command("coverage")
def coverage_cmd() -> None:
    """Show how many universe tickers have prices; write coverage_report.csv."""
    con = warehouse.connect()
    try:
        views = create_raw_views(con)
        if "raw.universe" not in views:
            typer.echo(NO_UNIVERSE_MESSAGE)
            raise typer.Exit(code=1)
        report = coverage_report(con)
    finally:
        con.close()
    path = config.data_dir() / "coverage_report.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(path, index=False)
    typer.echo(summary(report))
    typer.echo(f"Wrote {path}")


@app.command("transform")
def transform(
    select: Annotated[
        str | None,
        typer.Option(help="dbt selector, e.g. fct_daily_price; default builds all."),
    ] = None,
    target: Annotated[
        str,
        typer.Option(help="dbt target: dev (local DuckDB) or prod (MotherDuck)."),
    ] = "dev",
) -> None:
    """Build the staging views and marts tables with dbt, running tests too.

    The backtest models (tag backtest) are left out: `idx backtest` builds them.
    """
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    # prod reads raw tables that already live in MotherDuck, so only dev needs
    # the local DuckDB raw views.
    if target == "dev":
        con = warehouse.connect()
        try:
            views = create_raw_views(con)
            if "raw.universe" in views and "raw.prices" in views:
                ensure_actions_view(con)
        finally:
            # Close before dbt starts: DuckDB allows only one process on the file.
            con.close()
        if "raw.universe" not in views or "raw.prices" not in views:
            typer.echo(NO_RAW_DATA_MESSAGE)
            raise typer.Exit(code=1)
    try:
        ensure_packages()
    except RuntimeError as error:
        typer.echo(f"Cannot install dbt packages (are you offline?): {error}")
        raise typer.Exit(code=1) from None
    try:
        ok = run_dbt(
            ["build"] + (["--select", select] if select else []) + DAILY_EXCLUDES,
            target,
        )
    except (RuntimeError, ValueError) as error:  # e.g. token missing, bad name
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    if not ok:
        typer.echo("dbt build failed: see the dbt output above.")
        raise typer.Exit(code=1)
    typer.echo("dbt build succeeded.")


def _failure_line(result, target: str = "dev") -> str:
    """`ExceptionClass: message` of the first failed op's underlying error.

    For prod, a DuckDB error keeps only its class name: the driver's text comes
    from a cloud connection and is not worth the risk of echoing a secret.
    """
    for event in result.all_node_events:
        if event.is_failure:
            error = event.step_failure_data.error
            # error wraps Dagster's step error; its cause is the op's own exception.
            root = error.cause or error
            name = root.cls_name.rsplit(".", 1)[-1]
            # Dagster keeps only the class name, so look it up on the module.
            kind = getattr(duckdb, name, None)
            if (
                target == "prod"
                and isinstance(kind, type)
                and issubclass(kind, duckdb.Error)
            ):
                return f"{name}: MotherDuck database error (details hidden)."
            # message is Python's own "pkg.mod.Class: text"; drop that prefix
            # (we print the short class name) and fold newlines into spaces.
            text = root.message
            head, sep, rest = text.partition(": ")
            if sep and head.rsplit(".", 1)[-1] == name:
                text = rest
            return f"{name}: {' '.join(text.split())}"
    return "daily job failed"


@app.command("daily")
def daily(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
    load_date: Annotated[
        str | None,
        typer.Option(help="Folder date for saved files, YYYY-MM-DD; default today."),
    ] = None,
) -> None:
    """Run the whole daily pipeline: universe, prices, load, dbt, summary."""
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    load = _parse_date("--load-date", load_date) if load_date else _today()
    # Imported here: Dagster is slow to import and other commands don't need it.
    from idx_signal import pipeline

    cfg = pipeline.run_config(target, load)
    # Silence Dagster's own logging so a failure prints one line, not a dump.
    cfg["loggers"] = {"console": {"config": {"log_level": "CRITICAL"}}}
    result = pipeline.daily_job.execute_in_process(run_config=cfg, raise_on_error=False)
    if not result.success:
        typer.echo(_failure_line(result, target))
        raise typer.Exit(code=1)
    typer.echo("Daily run succeeded.")


@app.command("cloud-bootstrap")
def cloud_bootstrap() -> None:
    """Copy every local raw partition to MotherDuck, then build prod with dbt.

    Safe to re-run: each (source, load_date) partition is deleted and
    re-loaded, so repeating the command replaces rather than duplicates data.
    """
    try:
        con = cloud.connect()
    except (RuntimeError, ValueError) as error:
        # No token, bad database name, or a connect failure (cloud.connect
        # already replaced the driver's text with a fixed message).
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    try:
        totals = cloud.bootstrap(con)
    except duckdb.Error as error:
        # Class name only: the driver's text is not echoed (see cloud.connect).
        typer.echo(f"Cloud load failed ({type(error).__name__}); details hidden.")
        raise typer.Exit(code=1) from None
    finally:
        con.close()  # dbt opens the same database next
    for source, rows in totals.items():
        typer.echo(f"{source}: {rows} rows")
    try:
        ensure_packages()
    except RuntimeError as error:
        typer.echo(f"Cannot install dbt packages (are you offline?): {error}")
        raise typer.Exit(code=1) from None
    try:
        ok = run_dbt(["build", *DAILY_EXCLUDES], "prod")
    except (RuntimeError, ValueError) as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    if not ok:
        typer.echo("dbt build failed: see the dbt output above.")
        raise typer.Exit(code=1)
    typer.echo("Cloud bootstrap succeeded.")


def _git_commit() -> str:
    """The commit this run used: $GITHUB_SHA in Actions, else `git rev-parse`.

    A missing git or a folder that is not a repository must never fail a
    backtest, so any problem gives "unknown".
    """
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() or "unknown"


def _connect_target(target: str):
    """Open the warehouse for `target`; a clean one-line exit on failure."""
    if target == "dev":
        return warehouse.connect()
    try:
        return cloud.connect()
    except (RuntimeError, ValueError) as error:
        # No token, bad database name, or a connect failure (cloud.connect
        # already replaced the driver's text with a fixed message).
        typer.echo(str(error))
        raise typer.Exit(code=1) from None


def _snapshot_refused(data_end) -> str:
    """Why write_snapshot wrote nothing (see its docstring)."""
    return (
        f"Snapshot for {data_end} not written: a digest after that day was "
        "already sent."
    )


@app.command("backtest")
def backtest(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
) -> None:
    """Run the walk-forward backtest, store the results and build the marts."""
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    started = time.monotonic()

    # Read the marts, then close: the engine runs for minutes and an idle
    # cloud connection (or a locked local file) helps nobody meanwhile.
    con = _connect_target(target)
    try:
        prices = load_prices(con)
        ihsg = load_ihsg(con)
        companies = load_companies(con)
    except duckdb.Error as error:
        # Class name only: a cloud driver's text is not echoed (see cloud.connect).
        typer.echo(
            f"Cannot read the price marts ({type(error).__name__}): "
            "run `idx transform` first."
        )
        raise typer.Exit(code=1) from None
    finally:
        con.close()
    if ihsg.empty or not prices:
        typer.echo("No prices in the marts: run `idx transform` first.")
        raise typer.Exit(code=1)
    # The last IHSG date is the global last trading day: a delisted stock's
    # open position is closed against it instead of hanging open.
    data_end = ihsg["date"].max()

    rules = Rules.load()
    result = run_walkforward(prices, companies, rules, data_end=data_end)
    pairs = qualify(result.trades)
    baseline = chance_baseline(
        result.trades,
        prices,
        rules,
        data_end=data_end,
        first_test_year=first_test_year(result.fold_params, data_end.year),
    )

    def random_runs(strategy: str) -> pd.DataFrame:
        return random_averages(
            result.trades,
            prices,
            rules,
            strategy,
            data_end=data_end,
            first_test_year=first_test_year(result.fold_params, data_end.year),
        )

    gate = rule_gate(result.trades, random_runs)

    # Built before connecting: the snapshots are written in the same
    # transaction as the backtest tables, so all change or none does.
    snapshot = build_snapshot(result.trades, result.fold_params, companies, data_end)
    trial = build_trial_snapshot(gate, result.fold_params, companies, data_end)
    refused = []  # why a snapshot was not written; each stands on its own

    def write_the_snapshots(connection, run_id):
        if not write_snapshot(connection, snapshot, run_id, data_end=data_end):
            refused.append(_snapshot_refused(data_end))
        if not write_snapshot(connection, trial, run_id, data_end=data_end, trial=True):
            refused.append(
                f"Trial snapshot for {data_end} not written: a day after it was "
                "already logged."
            )

    con = _connect_target(target)
    try:
        write_results(
            con,
            result,
            baseline,
            gate,
            git_commit=_git_commit(),
            data_end=data_end,
            before_commit=write_the_snapshots,
        )
    except duckdb.Error as error:
        typer.echo(f"Writing results failed ({type(error).__name__}); details hidden.")
        raise typer.Exit(code=1) from None
    finally:
        con.close()  # dbt opens the same database next

    for line in refused:
        typer.echo(line)

    try:
        ensure_packages()
    except RuntimeError as error:
        typer.echo(f"Cannot install dbt packages (are you offline?): {error}")
        raise typer.Exit(code=1) from None
    try:
        ok = run_dbt(["build", "--select", "tag:backtest"], target)
    except (RuntimeError, ValueError) as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    if not ok:
        typer.echo("dbt build failed: see the dbt output above.")
        raise typer.Exit(code=1)

    # Counts only: per-stock results must not appear in a public Actions log.
    chance = baseline.groupby("strategy")["pairs_qualified"].mean().sum()
    n_open = int((result.trades["exit_reason"] == "open_at_end").sum())
    n_closed = len(result.trades) - n_open
    line = (
        f"Backtest done: {result.fold_params['strategy'].nunique()} strategies, "
        f"{result.coverage['stocks_tested']} stocks, {n_closed:,} closed OOS trades (+{n_open:,} still open), "
        f"{int(pairs['pair_qualified'].sum())} qualifying pairs "
        f"(chance {chance:.1f} pairs), "
        f"{int(gate['passes'].sum())} of {len(gate)} rules pass the gate, "
        f"{(time.monotonic() - started) / 60:.1f} min."
    )
    typer.echo(line)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


@app.command("portfolio")
def portfolio(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
) -> None:
    """Replay the saved backtest trades with limited money and store the result.

    Changes nothing the digest uses (see portfolio/simulate.py).
    """
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    started = time.monotonic()
    # As in `idx backtest`: no connection stays open during the minutes of work.
    con = _connect_target(target)
    try:
        run_id, data_end, trades = load_trades(con)
        prices = load_prices(con)
        ihsg = load_ihsg(con)
    except duckdb.CatalogException:
        typer.echo("No backtest results found: run `idx backtest` first.")
        raise typer.Exit(code=1) from None
    except duckdb.Error as error:
        typer.echo(f"Cannot read the backtest ({type(error).__name__}).")
        raise typer.Exit(code=1) from None
    finally:
        con.close()

    try:
        # The marts may hold newer days than the backtest: no signals exist for them.
        ihsg = ihsg[ihsg["date"] <= data_end]
        results, daily = run_portfolios(trades, prices, ihsg, Rules.load())
        con = _connect_target(target)
        try:
            write_portfolios(con, results, daily, run_id)
        finally:
            con.close()
    except RunChanged:
        typer.echo("A new backtest was saved meanwhile: run `idx portfolio` again.")
        raise typer.Exit(code=1) from None
    except typer.Exit:
        raise  # _connect_target already printed its one line
    except Exception as error:  # noqa: BLE001 - deliberate: hide any text
        # The text may hold a ticker or driver output; this log is public.
        typer.echo(
            f"idx portfolio failed ({type(error).__name__}); "
            "details hidden (they may contain data)."
        )
        raise typer.Exit(code=1) from None

    # Counts only: the results belong on the dashboard, not in a public log.
    settings = results[["max_positions", "max_new_per_day"]].drop_duplicates()
    _public_line(
        f"Portfolio simulation done: {int(results['is_main'].sum())} portfolios, "
        f"{results['start_balance'].nunique()} amounts, {len(settings)} settings, "
        f"{(time.monotonic() - started) / 60:.1f} min."
    )


@app.command("backtest-report")
def backtest_report(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
) -> None:
    """Write data/reports/backtest-YYYY-MM.md from the stored backtest results."""
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    con = _connect_target(target)
    try:
        path = report.write_report(con, config.data_dir() / "reports")
    except report.NoResultsError as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    except duckdb.Error as error:
        # Class name only: a cloud driver's text is not echoed (see cloud.connect).
        typer.echo(f"Report failed ({type(error).__name__}); details hidden.")
        raise typer.Exit(code=1) from None
    finally:
        con.close()
    typer.echo(f"Wrote {path}")


@app.command("signals-snapshot")
def signals_snapshot(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
    replace_unused: Annotated[
        bool,
        typer.Option(
            help="First delete every older snapshot; refused once a digest was sent.",
        ),
    ] = False,
) -> None:
    """Rebuild the signals snapshot from the stored backtest (no new backtest)."""
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    refused = False  # --replace-unused, but a digest was already sent
    con = _connect_target(target)
    try:
        trades = con.execute("SELECT * FROM backtest.trades").df()
        fold_params = con.execute("SELECT * FROM backtest.fold_params").df()
        run_id, data_end = con.execute(
            "SELECT run_id, data_end FROM backtest.runs"
        ).fetchone()
        companies = load_companies(con)
        snapshot = build_snapshot(trades, fold_params, companies, data_end)
        # Same BEGIN/COMMIT/ROLLBACK as write_results: write_snapshot leaves
        # the transaction to its caller.
        con.execute("BEGIN TRANSACTION")
        try:
            # Clear and write in one transaction: never left with no snapshot.
            if replace_unused and not clear_snapshots(con):
                refused = True
                written = False
            else:
                written = write_snapshot(con, snapshot, run_id, data_end=data_end)
            con.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(Exception):
                con.execute("ROLLBACK")
            raise
    except (duckdb.Error, TypeError) as error:
        # TypeError: fetchone() gave None, i.e. no backtest.runs row.
        typer.echo(
            f"Cannot build the snapshot ({type(error).__name__}): "
            "run `idx backtest` first."
        )
        raise typer.Exit(code=1) from None
    finally:
        con.close()
    if refused:
        typer.echo(
            "Not replaced: a digest was already sent, so the snapshots are "
            "its record and stay."
        )
        raise typer.Exit(code=1)
    if written:
        typer.echo(f"Snapshot for {data_end}: {len(snapshot)} pairs.")
    else:
        typer.echo(_snapshot_refused(data_end))


def _public_line(line: str) -> None:
    """Echo `line` and append it to the Actions summary when there is one."""
    typer.echo(line)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _print_messages(messages: list[str]) -> int:
    """The --no-send stand-in for Telegram: print the digest (dev only)."""
    for message in messages:
        typer.echo(message)
    return len(messages)


def _dashboard_url_from_env() -> str | None:
    """$DASHBOARD_URL for the digest links: None when unset, blank or not https.

    The URL is not a secret (it is a link in a private chat), so the warning
    for a bad value may name it; it never carries credentials.
    """
    value = os.environ.get("DASHBOARD_URL", "").strip()
    if not value:
        return None
    if not value.lower().startswith("https://"):
        typer.echo("DASHBOARD_URL ignored: must start with https://")
        return None
    return value


@app.command("signals")
def signals(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
    send: Annotated[
        bool | None,
        typer.Option(
            "--send/--no-send",
            help="Send to Telegram or print. Default: send on prod, print on dev.",
        ),
    ] = None,
    resend: Annotated[
        bool, typer.Option(help="Re-send the logged digest of --date as stored.")
    ] = False,
    date_text: Annotated[
        str | None,
        typer.Option(
            "--date",
            help="Run as on the evening of this day, YYYY-MM-DD; default: the "
            "last evening (before 17:00 Jakarta that is yesterday's).",
        ),
    ] = None,
) -> None:
    """Send the evening digest for every trading day not yet sent."""
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    if resend and date_text is None:
        raise typer.BadParameter("--resend needs --date (the digest's trading day)")
    if date_text:
        # As if it were that evening: the real clock says nothing about it.
        now, evening = None, _parse_date("--date", date_text)
    else:
        now = config.now_jakarta()
        evening = config.last_evening_jakarta(now)
    if send is None:
        send = target == "prod"

    try:
        sender = None
        if send:

            def sender(messages: list[str]) -> int:
                # Read only when a digest really goes out: a weekend or
                # holiday run is quiet even without the secrets. A missing
                # secret still fails before that day is logged.
                token, chat_id = credentials_from_env()
                return send_messages(token, chat_id, messages)

        def connect():
            return _connect_target(target)

        if resend:
            count = resend_digest(connect, evening, sender or _print_messages)
            if send:
                typer.echo(f"Resent the digest for {evening}: {count} messages.")
            else:
                typer.echo(
                    f"Printed the stored digest for {evening} ({count} messages)"
                )
            return
        result = run_signals(
            connect,
            today=evening,
            now=now,
            send=send,
            sender=sender,
            target=target,
            dashboard_url=_dashboard_url_from_env(),
        )
    except (SignalsFailed, TelegramError) as error:
        # These two are written to be printed: no token, no tickers.
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    except typer.Exit:
        raise  # _connect_target already printed its one line
    except Exception as error:  # noqa: BLE001 - deliberate: hide any text
        # Anything else may carry data values (tickers, prices) or a cloud
        # driver's text in its message: the class name only, on a public log.
        typer.echo(
            f"idx signals failed ({type(error).__name__}); "
            "details hidden (they may contain data)."
        )
        raise typer.Exit(code=1) from None
    _public_line(summary_line(result))


@app.command("trial")
def trial(
    target: Annotated[
        str, typer.Option(help="dev (local DuckDB) or prod (MotherDuck).")
    ] = "dev",
) -> None:
    """Follow the rules on trial for every trading day not yet logged.

    Nothing is sent: the record is for the dashboard (see signals/trial.py).
    """
    if target not in ("dev", "prod"):
        raise typer.BadParameter("--target must be dev or prod")
    try:
        result = run_trial(
            lambda: _connect_target(target),
            today=config.last_evening_jakarta(),
            target=target,
        )
    except SignalsFailed as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    except typer.Exit:
        raise  # _connect_target already printed its one line
    except Exception as error:  # noqa: BLE001 - deliberate: hide any text
        # As in `idx signals`: the text may hold data values or driver output.
        typer.echo(
            f"idx trial failed ({type(error).__name__}); "
            "details hidden (they may contain data)."
        )
        raise typer.Exit(code=1) from None
    _public_line(trial_summary_line(result))


# Telegram rejects longer messages; a reason is a short note, not a log dump.
MAX_ALERT_REASON = 500


@app.command("alert")
def alert(
    reason: Annotated[str, typer.Option(help="Which step failed, in a few words.")],
    digest_ok: Annotated[
        bool,
        typer.Option("--digest-ok", help="Say that the signal digest is not affected."),
    ] = False,
) -> None:
    """Tell the Telegram group the daily job failed.

    Not "no digest today": the failing step may come after the digest was
    sent (e.g. the dbt build of fct_signal), so the message says only that
    the digest may be missing or incomplete. --digest-ok is for a step that
    only runs once the digest is out (the rules on trial).

    Always exits 0: this runs after another step failed, and that step's
    failure (not a Telegram problem here) is what the run must report.
    """
    digest = (
        "The signal digest is not affected."
        if digest_ok
        else "Today's digest may be missing or incomplete."
    )
    text = (
        f"⚠️ Daily job failed: {html.escape(reason[:MAX_ALERT_REASON])}. "
        f"{digest} See the GitHub run."
    )
    try:
        token, chat_id = credentials_from_env()
        send_messages(token, chat_id, [text])
    except TelegramError as error:
        typer.echo(f"Alert not sent: {error}")
        return
    typer.echo("Alert sent.")


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


@app.command("dashboard-share")
def dashboard_share(
    grantee: Annotated[
        str,
        typer.Option(help="Username of the dashboard's MotherDuck service account."),
    ],
) -> None:
    """Create the read-only dashboard share and print its URL.

    Run with the OWNER's token in MOTHERDUCK_TOKEN. Prints only the URL (it
    is not a password, but keep it out of the repo); see docs/setup/dashboard.md.
    """
    try:
        con = dashboard_access.connect_with_token()
    except RuntimeError as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    try:
        url = dashboard_access.create_share(con, grantee)
    except ValueError as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    except (RuntimeError, duckdb.Error) as error:
        # Class name only: a cloud driver's text is not echoed (see cloud.connect).
        typer.echo(f"Creating the share failed ({type(error).__name__}).")
        raise typer.Exit(code=1) from None
    finally:
        con.close()
    typer.echo(url)


@app.command("dashboard-check")
def dashboard_check(
    share_url: Annotated[str, typer.Option(help="The URL printed by dashboard-share.")],
) -> None:
    """Check the app's token: it can read the share and cannot write.

    Run with the APP's (service account) token in MOTHERDUCK_TOKEN. Prints
    dates, yes/no and a problem line only. Exit 1 unless it can read and
    writing is refused; the owner's token (it can reach idx_signal) fails too.
    """
    if not dashboard_access.is_share_url(share_url):
        # Before connecting: nothing may be attached (ATTACH would create a
        # local file named after a mistyped URL).
        typer.echo(dashboard_access.NOT_A_SHARE_MESSAGE)
        raise typer.Exit(code=1)
    try:
        con = dashboard_access.connect_with_token()
    except RuntimeError as error:
        typer.echo(str(error))
        raise typer.Exit(code=1) from None
    try:
        report = dashboard_access.check_access(con, share_url)
    except Exception as error:  # noqa: BLE001 - class name only, never the text
        typer.echo(f"The check failed ({type(error).__name__}).")
        raise typer.Exit(code=1) from None
    finally:
        con.close()
    typer.echo(f"Can read: {_yes(report.can_read)}")
    if report.error:
        # The error names its own stage: attaching, reading, the account
        # check or the write probe.
        typer.echo(f"Problem: {report.error}")
    typer.echo(f"Latest price date: {report.latest_price_date or 'none'}")
    typer.echo(f"Latest digest date: {report.latest_digest_date or 'none'}")
    typer.echo(f"Write blocked: {_yes(report.write_blocked)}")
    if not (report.can_read and report.write_blocked):
        raise typer.Exit(code=1)

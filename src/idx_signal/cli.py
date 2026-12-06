"""Command line interface: `idx <command>`.

Each command is a thin wrapper that wires config and dates to a module
function, so the logic stays testable without going through the CLI.
"""

from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

import typer

from idx_signal import config, warehouse
from idx_signal.coverage import coverage_report, summary
from idx_signal.prices import backfill_prices
from idx_signal.universe import refresh_universe
from idx_signal.warehouse import create_raw_views

app = typer.Typer(help="Collect Indonesian stock data into raw Parquet files.")


def _today() -> date:
    """Today's date in Jakarta, not the machine's local date.

    IDX trading days follow Jakarta time; a machine in another timezone could
    otherwise be a day off around midnight.
    """
    return datetime.now(ZoneInfo(config.TZ)).date()


@app.command()
def universe() -> None:
    """Fetch today's list of IDX tickers (including delisted ones) and save it."""
    result = refresh_universe(_today())
    typer.echo(f"Saved universe: {len(result)} tickers")


@app.command("backfill-prices")
def backfill_prices_cmd(
    start: Annotated[
        str, typer.Option(help="First day of history, YYYY-MM-DD.")
    ] = config.BACKFILL_START.isoformat(),
    end: Annotated[
        str | None, typer.Option(help="Last day, YYYY-MM-DD; default today.")
    ] = None,
) -> None:
    """Download daily prices for every ticker in the latest universe plus IHSG.

    Safe to rerun: tickers already saved today are skipped.
    """
    end_date = date.fromisoformat(end) if end else _today()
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
        typer.echo("No universe found: run `idx universe` first.")
        raise typer.Exit(code=1)

    tickers = [r[0] for r in rows]
    empty = backfill_prices(tickers, date.fromisoformat(start), end_date, _today())
    typer.echo(
        f"Done: {len(tickers)} tickers requested, {len(empty)} empty "
        "(expected for delisted companies)."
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
    create_raw_views(con)
    try:
        report = coverage_report(con)
    finally:
        con.close()
    path = config.data_dir() / "coverage_report.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(path, index=False)
    typer.echo(summary(report))
    typer.echo(f"Wrote {path}")

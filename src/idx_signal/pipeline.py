"""The daily job as a Dagster graph of five ops.

Dagster is used only as a job graph plus a local UI (`uv run dagster dev -m
idx_signal.pipeline`). The schedule lives in GitHub Actions cron, so no
always-on Dagster daemon is needed. Each op is a thin wrapper over a module
function; the logic stays testable without Dagster.
"""

import os
from datetime import date, timedelta

from dagster import Definitions, OpExecutionContext, job, op

from idx_signal import cloud, config, prices, transform, universe, warehouse

OP_CONFIG = {"target": str, "load_date": str}
_OP_NAMES = (
    "refresh_universe_op",
    "update_prices_op",
    "load_to_cloud_op",
    "transform_op",
    "summary_op",
)


def run_config(target: str, load_date: date | None = None) -> dict:
    """Build the Dagster run config once, so the CLI and tests don't repeat it."""
    load = (load_date or config.today_jakarta()).isoformat()
    return {
        "ops": {
            name: {"config": {"target": target, "load_date": load}}
            for name in _OP_NAMES
        }
    }


def _load_date(context: OpExecutionContext) -> date:
    return date.fromisoformat(context.op_config["load_date"])


@op(config_schema=OP_CONFIG)
def refresh_universe_op(context: OpExecutionContext):
    """Step 1: refresh the ticker list (new listings, delistings)."""
    return universe.refresh_universe(_load_date(context))


@op(config_schema=OP_CONFIG)
def update_prices_op(context: OpExecutionContext, universe_df):
    """Step 2: fetch the new trading day(s) and any full reloads.

    Prod asks MotherDuck what it already holds (the blocked-fetch check, which
    tickers still need a full history, where the window must start). Full loads
    and prices from today's own load_date are ignored: a same-day re-run
    replaces today's files, so it must redo everything an earlier run of today
    did. Dev has no blocking check; it reads the same facts from the local files.

    Two dates, on purpose: load_date says when we fetched (the folder name);
    last_evening_jakarta says which prices can exist. They differ when GitHub
    starts the run after midnight.
    """
    tickers = list(universe_df["ticker"])
    load = _load_date(context)
    last_day = config.last_evening_jakarta()
    held_from = last_day - timedelta(days=prices.DAILY_WINDOW_DAYS)
    if context.op_config["target"] == "prod":
        con = cloud.connect()
        try:
            expected_active = cloud.recently_active_tickers(con)
            needs_full = set(tickers) - cloud.tickers_with_full_load(con, before=load)
            since = cloud.latest_ihsg_date(con, before=load)
            held = cloud.recent_closes(con, held_from, before=load)
        finally:
            con.close()
    else:
        con = warehouse.connect()
        try:
            warehouse.create_raw_views(con)
            needs_full = set(tickers) - warehouse.tickers_with_full_load(
                con, before=load
            )
            since = warehouse.latest_ihsg_date(con, before=load)
            held = warehouse.recent_closes(con, held_from, before=load)
        finally:
            con.close()  # DuckDB allows one process on the file at a time
        expected_active = None
    return prices.update_prices(
        tickers,
        last_day,
        load,
        expected_active=expected_active,
        needs_full=needs_full,
        loaded_closes=held,
        since=since,
    )


@op(config_schema=OP_CONFIG)
def load_to_cloud_op(context: OpExecutionContext, update):
    """Step 3: push this run's raw files to MotherDuck (prod only)."""
    if update.no_new_data or context.op_config["target"] != "prod":
        return None
    con = cloud.connect()
    try:
        return cloud.load_day(con, _load_date(context))
    finally:
        con.close()  # dbt opens the same database next


@op(config_schema=OP_CONFIG)
def transform_op(context: OpExecutionContext, update, loaded):
    """Step 4: dbt build. `loaded` only orders this step after the load."""
    if update.no_new_data:
        return None
    target = context.op_config["target"]
    if target == "dev":
        con = warehouse.connect()
        try:
            warehouse.create_raw_views(con)
            warehouse.ensure_actions_view(con)
        finally:
            con.close()  # dbt opens the same file next
    transform.ensure_packages()
    # The backtest and signals models read tables that only exist after a
    # backtest run / the evening signal step; on a fresh warehouse the daily
    # build would fail without these exclusions.
    if not transform.run_dbt(["build", *transform.DAILY_EXCLUDES], target):
        raise RuntimeError("dbt build failed: see the dbt output above")
    return "dbt build succeeded"


def render_summary(update, dbt_result) -> str:
    """Markdown for the run (GitHub shows it on the workflow run page)."""
    lines = ["## idx daily run", ""]
    waiting = (
        f"- Not loaded yet: {update.waiting_day}, {update.waiting_stocks} "
        f"{'stock has' if update.waiting_stocks == 1 else 'stocks have'} "
        "no closing price at Yahoo yet; a later run loads it."
        if update.waiting_day
        else None
    )
    if update.no_new_data and waiting:
        lines += ["Run succeeded with no new complete trading day.", waiting]
    elif update.no_new_data:
        lines.append(
            "Run succeeded with no new trading data: every trading day is already loaded."
        )
    else:
        lines += [
            f"- Latest trading day: {update.latest_day}",
            f"- Rows written: {update.rows_written}",
            f"- Full reloads: {len(update.full_tickers)}",
            f"- Empty tickers: {len(update.empty_tickers)}",
            f"- no_new_data: {update.no_new_data}",
            f"- dbt: {dbt_result}",
        ]
        if waiting:
            lines.append(waiting)
    return "\n".join(lines) + "\n"


@op(config_schema=OP_CONFIG)
def summary_op(context: OpExecutionContext, update, dbt_result) -> None:
    """Step 5: write the summary to GITHUB_STEP_SUMMARY, else print it."""
    text = render_summary(update, dbt_result)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:  # the runner's file is appended to
            f.write(text)
    else:
        print(text)


@job
def daily_job():
    """Universe, prices, load, transform, summary: strictly in that order."""
    update = update_prices_op(refresh_universe_op())
    loaded = load_to_cloud_op(update)
    summary_op(update, transform_op(update, loaded))


defs = Definitions(jobs=[daily_job])

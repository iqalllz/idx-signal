from datetime import date
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest
from typer.testing import CliRunner

from idx_signal import cli, cloud, pipeline
from idx_signal.prices import FetchLooksBlocked, UpdateResult

LOAD = date(2026, 12, 4)

# The daily build must skip the backtest models: their source tables only exist
# after a backtest run, so on a fresh warehouse the build would fail.
DAILY_BUILD = [
    "build",
    "--exclude",
    "tag:backtest",
    "--exclude",
    "tag:signals",
    "--exclude",
    "tag:trial",
]


@pytest.fixture
def calls(tmp_path, monkeypatch):
    """Replace every step with a recorder; no network, no MotherDuck, no dbt."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path / "dagster"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    log: list = []
    state = {
        "result": UpdateResult(
            no_new_data=False, rows_written=7, latest_day=date(2026, 12, 3)
        )
    }

    def fake_universe(load_date):
        log.append(("universe", load_date))
        return pd.DataFrame({"ticker": ["BBCA", "GOTO"]})

    def fake_prices(tickers, last_day, load_date, **kwargs):
        log.append(("prices", list(tickers), load_date, kwargs))
        state["last_day"] = last_day
        return state["result"]

    class FakeCon:
        """Stands in for the MotherDuck connection; records that it was closed."""

        def close(self):
            log.append(("close",))

    monkeypatch.setattr(pipeline.universe, "refresh_universe", fake_universe)
    monkeypatch.setattr(pipeline.prices, "update_prices", fake_prices)
    monkeypatch.setattr(pipeline.cloud, "connect", lambda: FakeCon())
    monkeypatch.setattr(pipeline.cloud, "recently_active_tickers", lambda con: {"BBCA"})
    monkeypatch.setattr(
        pipeline.cloud,
        "tickers_with_full_load",
        lambda con, before=None: log.append(("full_before", before)) or {"BBCA"},
    )
    monkeypatch.setattr(
        pipeline.cloud,
        "latest_ihsg_date",
        lambda con, before=None: (
            log.append(("since_before", before)) or date(2026, 12, 3)
        ),
    )
    monkeypatch.setattr(
        pipeline.cloud,
        "recent_closes",
        lambda con, start, before=None: (
            log.append(("held_from", start, before)) or "the closes held"
        ),
    )
    monkeypatch.setattr(
        pipeline.config, "last_evening_jakarta", lambda: date(2026, 12, 3)
    )
    monkeypatch.setattr(
        pipeline.cloud,
        "load_day",
        lambda con, load_date: log.append(("load_day", load_date)) or {"prices": 7},
    )
    monkeypatch.setattr(pipeline.transform, "ensure_packages", lambda: None)
    monkeypatch.setattr(
        pipeline.transform,
        "run_dbt",
        lambda args, target: log.append(("dbt", args, target)) or True,
    )
    log_state = {"log": log, "state": state}
    return type("Calls", (), log_state)


def _run(target):
    return pipeline.daily_job.execute_in_process(
        run_config=pipeline.run_config(target, LOAD)
    )


def test_daily_job_runs_steps_in_order_dev(calls):
    result = _run("dev")
    assert result.success
    assert [c[0] for c in calls.log] == ["universe", "prices", "dbt"]
    assert calls.log[-1][1:] == (DAILY_BUILD, "dev")
    prices_kwargs = calls.log[1][3]
    assert prices_kwargs["expected_active"] is None  # no blocking check locally


def test_daily_job_prod_loads_then_transforms(calls):
    assert _run("prod").success
    # Each connection is closed before the next step (dbt opens the database too).
    assert [c[0] for c in calls.log] == [
        "universe",
        "full_before",
        "since_before",
        "held_from",
        "close",
        "prices",
        "load_day",
        "close",
        "dbt",
    ]
    assert calls.log[-1][1:] == (DAILY_BUILD, "prod")
    # Today's own full loads are ignored, so a same-day re-run redoes them.
    assert calls.log[1] == ("full_before", LOAD)
    assert calls.log[2] == ("since_before", LOAD)
    assert calls.log[3] == ("held_from", date(2026, 11, 23), LOAD)
    kwargs = calls.log[5][3]
    assert kwargs["loaded_closes"] == "the closes held"
    assert kwargs["expected_active"] == {"BBCA"}
    assert kwargs["needs_full"] == {"GOTO"}  # universe minus already fully loaded
    assert kwargs["since"] == date(2026, 12, 3)


@pytest.mark.parametrize("target", ["dev", "prod"])
def test_prices_stop_at_the_last_evening_not_at_the_load_date(calls, target):
    # A run at 05:00 on the 4th saves under load_date 4 but asks for prices up
    # to the 3rd: the 4th has no end-of-day data yet.
    assert _run(target).success
    assert calls.state["last_day"] == date(2026, 12, 3)
    assert next(c for c in calls.log if c[0] == "prices")[2] == LOAD


def _fake_yahoo(symbols, start, end, **kwargs):
    """Every weekday in [start, end) for each symbol, in yfinance's shape."""
    index = pd.bdate_range(start, end, inclusive="left", tz="Asia/Jakarta")
    fields = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    columns = pd.MultiIndex.from_product([list(symbols), fields])
    return pd.DataFrame(100.0, index=index, columns=columns)


def test_same_day_rerun_after_a_long_outage_keeps_the_caught_up_days(
    tmp_path, monkeypatch
):
    """The real ops on a local "cloud" file; only Yahoo, universe and dbt are fake.

    The re-run replaces the whole load_date, so its window must reach back as
    far as the first run's did. If it started from the days the first run had
    just loaded, replacing the partition would delete the older ones.
    """
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path / "dagster"))
    monkeypatch.setenv("IDX_CLOUD_PATH", str(tmp_path / "cloud.duckdb"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(
        pipeline.universe,
        "refresh_universe",
        lambda load_date: pd.DataFrame({"ticker": ["BBCA"]}),
    )
    monkeypatch.setattr(pipeline.transform, "ensure_packages", lambda: None)
    monkeypatch.setattr(pipeline.transform, "run_dbt", lambda args, target: True)
    monkeypatch.setattr(pipeline.prices.time, "sleep", lambda s: None)
    real_update = pipeline.prices.update_prices
    monkeypatch.setattr(
        pipeline.prices,
        "update_prices",
        lambda *a, **kw: real_update(
            *a, **kw, download=_fake_yahoo, sleep=lambda s: None
        ),
    )

    def run_on(load_date, last_evening):
        monkeypatch.setattr(
            pipeline.config, "last_evening_jakarta", lambda: last_evening
        )
        cfg = pipeline.run_config("prod", load_date)
        assert pipeline.daily_job.execute_in_process(run_config=cfg).success

    def loaded_days():
        con = duckdb.connect(str(tmp_path / "cloud.duckdb"))
        try:
            return con.execute(
                "SELECT ticker, date, count(*) FROM raw.prices "
                "WHERE load_date = '2026-12-04' GROUP BY ALL ORDER BY ALL"
            ).fetchall()
        finally:
            con.close()

    run_on(date(2026, 11, 3), date(2026, 11, 2))
    # A month later, at 05:00 on 4 December: catches up 3 Nov to 3 Dec.
    run_on(date(2026, 12, 4), date(2026, 12, 3))
    first = loaded_days()
    assert min(d for _, d, _ in first) == date(2026, 11, 3)
    assert max(d for _, d, _ in first) == date(2026, 12, 3)
    run_on(date(2026, 12, 4), date(2026, 12, 3))
    assert loaded_days() == first
    # The same evening the 4th has closed: its row joins the same partition.
    run_on(date(2026, 12, 4), date(2026, 12, 4))
    later = loaded_days()
    assert set(first) < set(later)
    assert max(d for _, d, _ in later) == date(2026, 12, 4)


def test_no_new_data_skips_load_and_transform(calls, tmp_path, monkeypatch):
    calls.state["result"] = UpdateResult(no_new_data=True)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert _run("prod").success
    assert [c[0] for c in calls.log] == [
        "universe",
        "full_before",
        "since_before",
        "held_from",
        "close",
        "prices",
    ]
    assert "no new trading data" in summary.read_text()


def test_summary_written_to_github_step_summary(calls, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert _run("dev").success
    assert "Rows written" in summary.read_text()
    assert "Latest trading day: 2026-12-03" in summary.read_text()


def test_cli_daily_failure_exit_code(calls, monkeypatch):
    def blocked(*args, **kwargs):
        raise FetchLooksBlocked("only 3 of 900 tickers returned")

    monkeypatch.setattr(pipeline.prices, "update_prices", blocked)
    result = CliRunner().invoke(cli.app, ["daily", "--load-date", "2026-12-04"])
    assert result.exit_code == 1
    assert result.output == "FetchLooksBlocked: only 3 of 900 tickers returned\n"


def test_cli_daily_failure_multiline_message_is_one_line(calls, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("first line\nsecond line")

    monkeypatch.setattr(pipeline.prices, "update_prices", broken)
    result = CliRunner().invoke(cli.app, ["daily", "--load-date", "2026-12-04"])
    assert result.exit_code == 1
    assert result.output == "ValueError: first line second line\n"


def test_failure_line_fallback_without_failure_event():
    no_events = SimpleNamespace(all_node_events=[])
    assert cli._failure_line(no_events) == "daily job failed"


def test_cli_daily_success(calls):
    result = CliRunner().invoke(cli.app, ["daily", "--load-date", "2026-12-04"])
    assert result.exit_code == 0, result.output
    assert "Daily run succeeded." in result.output


def test_daily_prod_missing_token_is_one_clean_line(tmp_path, monkeypatch):
    """No fakes for the cloud: the real connect() must fail before any network."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path / "dagster"))
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)
    monkeypatch.setattr(
        pipeline.universe,
        "refresh_universe",
        lambda load_date: pd.DataFrame({"ticker": ["BBCA"]}),
    )
    result = CliRunner().invoke(
        cli.app, ["daily", "--target", "prod", "--load-date", "2026-12-04"]
    )
    assert result.exit_code == 1
    assert result.output.startswith("RuntimeError: MOTHERDUCK_TOKEN")
    assert len(result.output.splitlines()) == 1
    assert "Traceback" not in result.output


def test_daily_prod_connection_error_is_fixed_and_token_free(tmp_path, monkeypatch):
    """A rejected token: the driver's text (which may hold the token) is dropped."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path / "dagster"))
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "super-secret-token")
    monkeypatch.setattr(
        pipeline.universe,
        "refresh_universe",
        lambda load_date: pd.DataFrame({"ticker": ["BBCA"]}),
    )

    def rejected(*args, **kwargs):
        raise duckdb.IOException("bad token super-secret-token")

    monkeypatch.setattr(cloud.duckdb, "connect", rejected)
    result = CliRunner().invoke(
        cli.app, ["daily", "--target", "prod", "--load-date", "2026-12-04"]
    )
    assert result.exit_code == 1
    assert result.output == f"RuntimeError: {cloud.CONNECT_FAILED_MESSAGE}\n"
    assert "super-secret-token" not in result.output


def test_daily_prod_post_connect_duckdb_error_is_sanitized(calls, monkeypatch):
    """A DuckDB error after connecting prints the class name, not driver text."""

    def failing(con, load_date):
        raise duckdb.IOException("HTTP error, token super-secret-token")

    monkeypatch.setattr(pipeline.cloud, "load_day", failing)
    result = CliRunner().invoke(
        cli.app, ["daily", "--target", "prod", "--load-date", "2026-12-04"]
    )
    assert result.exit_code == 1
    assert result.output.startswith("IOException:")
    assert "super-secret-token" not in result.output
    assert len(result.output.splitlines()) == 1


@pytest.mark.parametrize("target", ["dev", "prod"])
def test_daily_build_excludes_backtest(calls, target):
    assert _run(target).success
    dbt_args = calls.log[-1][1]
    assert dbt_args[:1] == ["build"]
    assert dbt_args[-6:] == [
        "--exclude",
        "tag:backtest",
        "--exclude",
        "tag:signals",
        "--exclude",
        "tag:trial",
    ]

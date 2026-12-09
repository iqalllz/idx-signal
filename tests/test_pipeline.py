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
DAILY_BUILD = ["build", "--exclude", "tag:backtest", "--exclude", "tag:signals"]


@pytest.fixture
def calls(tmp_path, monkeypatch):
    """Replace every step with a recorder; no network, no MotherDuck, no dbt."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAGSTER_HOME", str(tmp_path / "dagster"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    log: list = []
    state = {"result": UpdateResult(no_new_data=False, rows_written=7)}

    def fake_universe(load_date):
        log.append(("universe", load_date))
        return pd.DataFrame({"ticker": ["BBCA", "GOTO"]})

    def fake_prices(tickers, today, load_date, **kwargs):
        log.append(("prices", list(tickers), load_date, kwargs))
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
        pipeline.cloud, "latest_ihsg_date", lambda con: date(2026, 12, 3)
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
        "close",
        "prices",
        "load_day",
        "close",
        "dbt",
    ]
    assert calls.log[-1][1:] == (DAILY_BUILD, "prod")
    # Today's own full loads are ignored, so a same-day re-run redoes them.
    assert calls.log[1] == ("full_before", LOAD)
    kwargs = calls.log[3][3]
    assert kwargs["expected_active"] == {"BBCA"}
    assert kwargs["needs_full"] == {"GOTO"}  # universe minus already fully loaded
    assert kwargs["since"] == date(2026, 12, 3)


def test_no_new_data_skips_load_and_transform(calls, tmp_path, monkeypatch):
    calls.state["result"] = UpdateResult(no_new_data=True)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert _run("prod").success
    assert [c[0] for c in calls.log] == ["universe", "full_before", "close", "prices"]
    assert "no new trading data" in summary.read_text()


def test_summary_written_to_github_step_summary(calls, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert _run("dev").success
    assert "Rows written" in summary.read_text()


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
    assert dbt_args[-4:] == ["--exclude", "tag:backtest", "--exclude", "tag:signals"]

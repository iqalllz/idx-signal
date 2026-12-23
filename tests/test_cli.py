import re
from datetime import date

import duckdb
import pandas as pd
import pytest
from typer.testing import CliRunner

from idx_signal import cli, config, storage, warehouse

runner = CliRunner()


def _write_universe(tickers):
    frame = pd.DataFrame({"ticker": tickers, "delisted_on": [None] * len(tickers)})
    storage.write_raw(frame, "universe", "load_date=2026-12-01", "universe")


def test_backfill_prices_requires_universe(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["backfill-prices"])
    assert result.exit_code == 1
    assert "run `idx universe` first" in result.output


def test_backfill_prices_uses_latest_universe(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA", "GOTO"])
    seen = {}

    def fake_backfill(tickers, start, end, load_date):
        seen.update(tickers=tickers, start=start, end=end, load=load_date)
        return ["GOTO"]

    monkeypatch.setattr(cli, "backfill_prices", fake_backfill)
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 12, 6))
    result = runner.invoke(
        cli.app, ["backfill-prices", "--start", "2026-11-23", "--end", "2026-11-30"]
    )
    assert result.exit_code == 0, result.output
    assert seen["tickers"] == ["BBCA", "GOTO"]
    assert seen["start"] == date(2026, 11, 23)
    assert seen["end"] == date(2026, 11, 30)
    assert "1 empty" in result.output
    assert seen["load"] == date(2026, 12, 6)
    assert "--load-date 2026-12-06" in result.output


def test_backfill_prices_prints_resume_hint_before_downloading(tmp_path, monkeypatch):
    """A crash mid-download must not hide the date needed to resume."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA"])
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 12, 6))

    def crashing_backfill(tickers, start, end, load_date):
        raise RuntimeError("network died")

    monkeypatch.setattr(cli, "backfill_prices", crashing_backfill)
    result = runner.invoke(cli.app, ["backfill-prices"])
    assert result.exit_code != 0
    assert "load_date used: 2026-12-06" in result.output
    assert "--load-date 2026-12-06" in result.output


def test_backfill_prices_passes_load_date(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA"])
    seen = {}
    monkeypatch.setattr(
        cli,
        "backfill_prices",
        lambda tickers, start, end, load_date: seen.update(load=load_date) or [],
    )
    result = runner.invoke(cli.app, ["backfill-prices", "--load-date", "2026-12-01"])
    assert result.exit_code == 0, result.output
    assert seen["load"] == date(2026, 12, 1)


def test_backfill_prices_rejects_bad_dates(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    bad = runner.invoke(cli.app, ["backfill-prices", "--start", "12/01/2021"])
    assert bad.exit_code == 2
    assert "12/01/2021" in bad.output
    order = runner.invoke(
        cli.app, ["backfill-prices", "--start", "2026-12-02", "--end", "2026-12-01"]
    )
    assert order.exit_code == 2
    assert "after" in order.output


def test_universe_command(monkeypatch):
    monkeypatch.setattr(
        cli, "refresh_universe", lambda d: pd.DataFrame({"ticker": ["BBCA"]})
    )
    result = runner.invoke(cli.app, ["universe"])
    assert result.exit_code == 0, result.output
    assert "1 tickers" in result.output


def test_coverage_command_writes_csv(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA", "GOTO"])
    result = runner.invoke(cli.app, ["coverage"])
    assert result.exit_code == 0, result.output
    assert "with_prices" in result.output
    csv = pd.read_csv(tmp_path / "coverage_report.csv")
    assert list(csv["ticker"]) == ["BBCA", "GOTO"]


def test_coverage_requires_universe(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["coverage"])
    assert result.exit_code == 1
    assert "run `idx universe` first" in result.output


def test_seed_companies_command_writes_csv(tmp_path, monkeypatch):
    xlsx = tmp_path / "ds.xlsx"
    pd.DataFrame(
        [[1, "AAAA", "PT A Tbk", "09 Des 1997", "1", "Utama"]],
        columns=[
            "No",
            "Kode",
            "Nama Perusahaan",
            "Tanggal Pencatatan",
            "Saham",
            "Papan Pencatatan",
        ],
    ).to_excel(xlsx, index=False)
    out = tmp_path / "companies.csv"
    monkeypatch.setattr(cli, "SEED_COMPANIES_PATH", out)
    result = runner.invoke(cli.app, ["seed-companies", str(xlsx)])
    assert result.exit_code == 0, result.output
    assert "1 companies" in result.output
    assert out.read_text() == (
        "ticker,name,sector,board,listing_date\nAAAA,PT A Tbk,,Utama,1997-12-09\n"
    )


def test_init_warehouse_prints_views(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA"])
    result = runner.invoke(cli.app, ["init-warehouse"])
    assert result.exit_code == 0, result.output
    assert "raw.universe" in result.output


def _write_raw_universe_and_prices():
    _write_universe(["BBCA"])
    prices = pd.DataFrame({"ticker": ["BBCA"], "date": ["2026-12-01"], "close": [1.0]})
    storage.write_raw(prices, "prices", "load_date=2026-12-01", "BBCA")


def test_transform_requires_raw_data(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 1
    assert "run `idx universe` and `idx backfill-prices` first" in result.output


def test_transform_runs_build_and_passes_select(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_raw_universe_and_prices()
    calls = []
    monkeypatch.setattr(cli, "ensure_packages", lambda: calls.append("deps"))
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append(args) or True
    )
    result = runner.invoke(cli.app, ["transform", "--select", "fct_daily_price"])
    assert result.exit_code == 0, result.output
    assert calls == [
        "deps",
        [
            "build",
            "--select",
            "fct_daily_price",
            "--exclude",
            "tag:backtest",
            "--exclude",
            "tag:signals",
            "--exclude",
            "tag:trial",
        ],
    ]
    calls.clear()
    runner.invoke(cli.app, ["transform"])
    assert calls[-1] == [
        "build",
        "--exclude",
        "tag:backtest",
        "--exclude",
        "tag:signals",
        "--exclude",
        "tag:trial",
    ]


def test_transform_exit_code_on_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_raw_universe_and_prices()
    monkeypatch.setattr(cli, "ensure_packages", lambda: None)
    monkeypatch.setattr(cli, "run_dbt", lambda args, target="dev": False)
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 1
    assert "dbt build failed" in result.output


def test_transform_deps_failure_is_a_clean_error(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_raw_universe_and_prices()

    def offline():
        raise RuntimeError("dbt deps failed")

    monkeypatch.setattr(cli, "ensure_packages", offline)
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 1
    assert "dbt deps failed" in result.output
    assert "Traceback" not in result.output
    assert not isinstance(result.exception, RuntimeError)


def test_transform_creates_empty_actions_view_when_no_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_raw_universe_and_prices()  # no actions file written
    monkeypatch.setattr(cli, "ensure_packages", lambda: None)
    monkeypatch.setattr(cli, "run_dbt", lambda args, target="dev": True)
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 0, result.output
    con = duckdb.connect(str(config.warehouse_path()), read_only=True)
    try:
        rows = con.execute("SELECT * FROM raw.actions").fetchall()
        columns = [d[0] for d in con.description]
    finally:
        con.close()
    assert rows == []
    assert {"ticker", "date", "dividend", "split_ratio"} <= set(columns)


def test_transform_cli_target_prod_skips_local_warehouse(monkeypatch):
    """prod builds in the cloud database, so the local warehouse is never opened."""

    def no_duckdb():
        raise AssertionError("prod must not open the local warehouse")

    calls = []
    monkeypatch.setattr(cli.warehouse, "connect", no_duckdb)
    monkeypatch.setattr(cli, "ensure_packages", lambda: None)
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append((args, target)) or True
    )
    result = runner.invoke(cli.app, ["transform", "--target", "prod"])
    assert result.exit_code == 0
    assert calls == [
        (
            [
                "build",
                "--exclude",
                "tag:backtest",
                "--exclude",
                "tag:signals",
                "--exclude",
                "tag:trial",
            ],
            "prod",
        )
    ]


def test_cloud_bootstrap_missing_token_is_a_clean_error(monkeypatch):
    """Without MOTHERDUCK_TOKEN nothing may load or run dbt."""
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)

    def must_not_run(*args, **kwargs):
        raise AssertionError("cloud-bootstrap must stop before any cloud work")

    monkeypatch.setattr(cli.cloud, "bootstrap", must_not_run)
    monkeypatch.setattr(cli, "run_dbt", must_not_run)
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert "MOTHERDUCK_TOKEN" in result.output
    assert len(result.output.strip().splitlines()) == 1
    assert "Traceback" not in result.output


def test_cloud_bootstrap_connection_error_is_clean_and_hides_token(monkeypatch):
    """A rejected token or network failure: one line, and the token is not echoed."""
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "super-secret-token")

    def refused():
        raise duckdb.IOException("Failed to connect (token super-secret-token)")

    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.setattr(cli.cloud.duckdb, "connect", lambda *a, **k: refused())
    monkeypatch.setattr(cli, "run_dbt", lambda *a, **k: 1 / 0)
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert result.output.strip() == cli.cloud.CONNECT_FAILED_MESSAGE
    assert len(result.output.strip().splitlines()) == 1
    assert "super-secret-token" not in result.output
    assert "Traceback" not in result.output


def test_cloud_bootstrap_load_error_hides_driver_text(monkeypatch):
    """A DuckDB error after connecting: class name only, no traceback."""
    closed = []

    class FakeCon:
        def close(self):
            closed.append(True)

    def failing(con):
        raise duckdb.IOException("HTTP error, token super-secret-token")

    monkeypatch.setattr(cli.cloud, "connect", lambda: FakeCon())
    monkeypatch.setattr(cli.cloud, "bootstrap", failing)
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert "IOException" in result.output
    assert "super-secret-token" not in result.output
    assert "Traceback" not in result.output
    assert closed == [True]


def test_cloud_bootstrap_loads_then_builds_prod(monkeypatch):
    calls = []

    class FakeCon:
        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(cli.cloud, "connect", lambda: FakeCon())

    def fake_bootstrap(con):
        calls.append(("bootstrap", type(con).__name__))
        return {"universe": 1, "prices": 2, "actions": 0}

    monkeypatch.setattr(cli.cloud, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(cli, "ensure_packages", lambda: calls.append(("deps",)))
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append((args, target)) or True
    )
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 0, result.output
    assert "prices: 2 rows" in result.output
    # The connection is closed before dbt opens the same database.
    assert calls == [
        ("bootstrap", "FakeCon"),
        ("close",),
        ("deps",),
        (
            [
                "build",
                "--exclude",
                "tag:backtest",
                "--exclude",
                "tag:signals",
                "--exclude",
                "tag:trial",
            ],
            "prod",
        ),
    ]


def test_cloud_bootstrap_bad_database_name_is_a_clean_error(monkeypatch):
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.setenv("MOTHERDUCK_DATABASE", "bad name; drop")
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert "MOTHERDUCK_DATABASE" in result.output
    assert len(result.output.strip().splitlines()) == 1
    assert "Traceback" not in result.output


# ---- idx backtest / idx backtest-report ----


def _fake_engine(monkeypatch, calls):
    """Replace the data loaders, engine and dbt with recorders."""
    from idx_signal.backtest.walkforward import (
        FOLD_PARAMS_COLUMNS,
        SKIPS_COLUMNS,
        TRADES_COLUMNS,
        BacktestResult,
    )

    ihsg = pd.DataFrame({"date": [date(2026, 1, 14), date(2026, 1, 15)]})
    result = BacktestResult(
        trades=pd.DataFrame(
            [["ma_cross", "AAAA", "signal"]] * 2
            + [["ma_cross", "AAAA", "open_at_end"]],
            columns=["strategy", "ticker", "exit_reason"],
        ).reindex(columns=TRADES_COLUMNS),
        fold_params=pd.DataFrame(
            [["ma_cross", "2026"], ["rsi", "2026"], ["rsi", "live"]],
            columns=["strategy", "fold"],
        ).reindex(columns=FOLD_PARAMS_COLUMNS),
        skips=pd.DataFrame(columns=SKIPS_COLUMNS),
        coverage={"stocks_tested": 7},
    )
    monkeypatch.setattr(cli, "load_prices", lambda con: {"AAAA": 1})
    monkeypatch.setattr(cli, "load_ihsg", lambda con: ihsg)
    monkeypatch.setattr(cli, "load_companies", lambda con: "companies")

    def fake_walkforward(prices, companies, rules, **kwargs):
        calls.append(("walkforward", kwargs["data_end"]))
        return result

    monkeypatch.setattr(cli, "run_walkforward", fake_walkforward)
    monkeypatch.setattr(
        cli,
        "qualify",
        lambda trades: pd.DataFrame(
            {
                "strategy": ["ma_cross"] * 3,
                "ticker": ["A", "B", "C"],
                "pair_qualified": [True, True, False],
            }
        ),
    )
    monkeypatch.setattr(
        cli,
        "chance_baseline",
        lambda trades, prices, rules, **kw: (
            kw["first_test_year"] == 2026  # the first numeric fold
            and pd.DataFrame(
                {
                    "strategy": ["ma_cross"] * 2,
                    "repeat": [0, 1],
                    "pairs_qualified": [1, 2],
                }
            )
        ),
    )

    def fake_write(con, result, baseline, gate, *, git_commit, data_end, before_commit):
        calls.append(("write", git_commit, data_end))
        return "run-id"

    monkeypatch.setattr(cli, "build_snapshot", lambda *args: "snapshot")
    monkeypatch.setattr(cli, "build_trial_snapshot", lambda *args: "trial")
    monkeypatch.setattr(
        cli, "rule_gate", lambda *args: pd.DataFrame({"passes": [True, False, False]})
    )

    monkeypatch.setattr(cli, "write_results", fake_write)
    monkeypatch.setattr(cli, "ensure_packages", lambda: calls.append(("deps",)))
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append((args, target)) or True
    )


def test_backtest_dev_runs_engine_writes_then_builds_dbt(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_SHA", "deadbeef")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    calls = []
    _fake_engine(monkeypatch, calls)
    result = runner.invoke(cli.app, ["backtest"])
    assert result.exit_code == 0, result.output
    # data_end is the last IHSG date; the commit comes from $GITHUB_SHA.
    assert calls == [
        ("walkforward", date(2026, 1, 15)),
        ("write", "deadbeef", date(2026, 1, 15)),
        ("deps",),
        (["build", "--select", "tag:backtest"], "dev"),
    ]
    line = result.output.strip().splitlines()[-1]
    assert line.startswith(
        "Backtest done: 2 strategies, 7 stocks, 2 closed OOS trades (+1 still open)"
    )
    assert "2 qualifying pairs" in line
    assert "chance 1.5 pairs" in line
    assert "1 of 3 rules pass the gate" in line
    assert "min" in line


def test_backtest_writes_counts_to_step_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    _fake_engine(monkeypatch, [])
    result = runner.invoke(cli.app, ["backtest"])
    assert result.exit_code == 0, result.output
    text = summary.read_text()
    assert "2 closed OOS trades (+1 still open)" in text
    assert "AAAA" not in text  # counts only, never per-stock results


def test_backtest_dbt_failure_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _fake_engine(monkeypatch, [])
    monkeypatch.setattr(cli, "run_dbt", lambda args, target="dev": False)
    result = runner.invoke(cli.app, ["backtest"])
    assert result.exit_code == 1
    assert "dbt build failed" in result.output


def test_backtest_prod_missing_token_is_a_clean_error(monkeypatch):
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)

    def must_not_run(*args, **kwargs):
        raise AssertionError("must stop before any engine work")

    monkeypatch.setattr(cli, "run_walkforward", must_not_run)
    monkeypatch.setattr(cli, "run_dbt", must_not_run)
    result = runner.invoke(cli.app, ["backtest", "--target", "prod"])
    assert result.exit_code == 1
    assert "MOTHERDUCK_TOKEN" in result.output
    assert "Traceback" not in result.output


def test_backtest_prod_connection_error_hides_token(monkeypatch):
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "super-secret-token")
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)

    def refused(*args, **kwargs):
        raise duckdb.IOException("Failed (token super-secret-token)")

    monkeypatch.setattr(cli.cloud.duckdb, "connect", refused)
    result = runner.invoke(cli.app, ["backtest", "--target", "prod"])
    assert result.exit_code == 1
    assert "super-secret-token" not in result.output
    assert "Traceback" not in result.output


def test_backtest_bad_target_is_rejected():
    result = runner.invoke(cli.app, ["backtest", "--target", "staging"])
    assert result.exit_code != 0


# ---- idx portfolio ----


@pytest.fixture
def fake_simulation(tmp_path, monkeypatch):
    """A saved backtest without real work: the simulation and the write are faked."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    calls = {}
    ihsg = pd.DataFrame({"date": [date(2026, 1, 14), date(2026, 1, 15)]})
    trades = pd.DataFrame({"ticker": ["AAAA"]})
    monkeypatch.setattr(
        cli, "load_trades", lambda con: ("run-1", date(2026, 1, 14), trades)
    )
    monkeypatch.setattr(cli, "load_prices", lambda con: {"AAAA": 1})
    monkeypatch.setattr(cli, "load_ihsg", lambda con: ihsg)

    def fake_run(trades, prices, ihsg, rules):
        calls["last_day"] = ihsg["date"].max()
        results = pd.DataFrame(
            [("digest", i == 0, 10 + i % 9, 1 + i % 5) for i in range(13)] * 15,
            columns=["portfolio", "is_main", "max_positions", "start_balance"],
        ).assign(max_new_per_day=2)
        return results, "daily"

    def fake_write(con, results, daily, run_id):
        calls["written"] = (len(results), daily, run_id)

    monkeypatch.setattr(cli, "run_portfolios", fake_run)
    monkeypatch.setattr(cli, "write_portfolios", fake_write)
    return calls


def test_portfolio_prints_counts_only(tmp_path, monkeypatch, fake_simulation):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = runner.invoke(cli.app, ["portfolio"])
    assert result.exit_code == 0, result.output
    line = r"Portfolio simulation done: 15 portfolios, 5 amounts, 9 settings, \d+\.\d min\."
    assert re.fullmatch(line, result.output.strip())
    assert summary.read_text() == result.output
    assert fake_simulation["written"] == (195, "daily", "run-1")


def test_portfolio_stops_at_the_end_of_the_backtest(fake_simulation):
    # Prices may be newer than the backtest; after its last day there are no signals.
    assert runner.invoke(cli.app, ["portfolio"]).exit_code == 0
    assert fake_simulation["last_day"] == date(2026, 1, 14)


def test_portfolio_without_a_backtest(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["portfolio"])
    assert result.exit_code == 1
    assert "No backtest results found: run `idx backtest` first." in result.output


def test_portfolio_bad_target_is_rejected():
    result = runner.invoke(cli.app, ["portfolio", "--target", "staging"])
    assert result.exit_code != 0


def test_portfolio_error_hides_details(monkeypatch, fake_simulation):
    def broken(*args):
        raise ValueError("AAAA super-secret-token")

    monkeypatch.setattr(cli, "run_portfolios", broken)
    result = runner.invoke(cli.app, ["portfolio"])
    assert result.exit_code == 1
    assert "ValueError" in result.output
    assert "super-secret-token" not in result.output
    assert "Traceback" not in result.output


def test_portfolio_run_changed(monkeypatch, fake_simulation):
    def changed(*args):
        raise cli.RunChanged

    monkeypatch.setattr(cli, "write_portfolios", changed)
    result = runner.invoke(cli.app, ["portfolio"])
    assert result.exit_code == 1
    assert (
        "A new backtest was saved meanwhile: run `idx portfolio` again."
        in result.output
    )


def test_git_commit_prefers_env_and_never_fails(monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", "abc")
    assert cli._git_commit() == "abc"
    monkeypatch.delenv("GITHUB_SHA")

    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(cli.subprocess, "run", no_git)
    assert cli._git_commit() == "unknown"


def test_backtest_report_writes_file_under_data_reports(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    con = warehouse.connect()
    con.execute("CREATE SCHEMA backtest")
    con.close()
    seen = {}

    def fake_write(con, folder):
        seen["folder"] = folder
        return folder / "backtest-2026-01.md"

    monkeypatch.setattr(cli.report, "write_report", fake_write)
    result = runner.invoke(cli.app, ["backtest-report"])
    assert result.exit_code == 0, result.output
    assert seen["folder"] == tmp_path / "reports"
    assert "backtest-2026-01.md" in result.output


def test_backtest_report_database_error_shows_class_only(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))

    def failing(con, folder):
        raise duckdb.IOException("HTTP error, token super-secret-token")

    monkeypatch.setattr(cli.report, "write_report", failing)
    result = runner.invoke(cli.app, ["backtest-report"])
    assert result.exit_code == 1
    assert "IOException" in result.output
    assert "super-secret-token" not in result.output


def test_backtest_report_without_results_is_a_clean_error(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["backtest-report"])
    assert result.exit_code == 1
    assert "idx backtest" in result.output
    assert "Traceback" not in result.output


def test_backtest_report_marts_from_another_run_is_a_clean_error(tmp_path, monkeypatch):
    from test_backtest_report import _marts
    from test_backtest_store import make_baseline, make_gate, make_result

    from idx_signal.backtest.store import write_results

    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    con = warehouse.connect()
    write_results(
        con,
        make_result(),
        make_baseline(),
        make_gate(),
        git_commit="abc1234",
        data_end=date(2026, 1, 15),
    )
    _marts(con, "an-older-run")  # as if the dbt step of the latest run failed
    con.close()
    result = runner.invoke(cli.app, ["backtest-report"])
    assert result.exit_code == 1
    assert "different runs" in result.output
    assert "idx backtest" in result.output
    assert "Traceback" not in result.output


def _stored_backtest(tmp_path, monkeypatch):
    """A dev warehouse holding one backtest run and a company table."""
    from test_backtest_store import make_baseline, make_gate, make_result

    from idx_signal.backtest.store import write_results

    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    con = warehouse.connect()
    write_results(
        con,
        make_result(),
        make_baseline(),
        make_gate(),
        git_commit="abc1234",
        data_end=date(2026, 1, 15),
    )
    return con


def test_signals_snapshot_builds_from_stored_backtest(tmp_path, monkeypatch):
    con = _stored_backtest(tmp_path, monkeypatch)
    con.close()
    companies = pd.DataFrame(
        {"ticker": ["AAAA"], "board": ["Utama"], "is_delisted": [False]}
    )
    monkeypatch.setattr(cli, "load_companies", lambda con: companies)
    result = runner.invoke(cli.app, ["signals-snapshot"])
    assert result.exit_code == 0, result.output
    # One trade is far below the 15 a pair needs: counts only, zero pairs.
    assert result.output.strip() == "Snapshot for 2026-01-15: 0 pairs."
    assert "AAAA" not in result.output
    con = warehouse.connect()
    assert con.execute("SELECT count(*) FROM signals.snapshots").fetchone() == (0,)


def test_signals_snapshot_without_backtest_exits_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    result = runner.invoke(cli.app, ["signals-snapshot"])
    assert result.exit_code == 1
    assert "idx backtest" in result.output


def test_backtest_reports_kept_snapshot_without_tickers(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    _fake_engine(monkeypatch, [])

    def write_that_runs_the_callback(con, *frames, before_commit, **kw):
        before_commit(con, "run-id")
        return "run-id"

    monkeypatch.setattr(cli, "write_results", write_that_runs_the_callback)
    monkeypatch.setattr(cli, "write_snapshot", lambda *a, **kw: False)
    result = runner.invoke(cli.app, ["backtest"])
    assert result.exit_code == 0, result.output
    assert (
        "Snapshot for 2026-01-15 not written: a digest after that day was already "
        "sent." in result.output
    )


def _snapshot_runs(con):
    return [
        (str(d), r)
        for d, r in con.execute(
            "SELECT data_end, run_id FROM signals.snapshot_runs ORDER BY data_end"
        ).fetchall()
    ]


def test_signals_snapshot_replace_unused_drops_older_snapshots(tmp_path, monkeypatch):
    from idx_signal.signals import store
    from idx_signal.signals.snapshot import SNAPSHOT_COLUMNS

    con = _stored_backtest(tmp_path, monkeypatch)
    old = date(2025, 12, 1)
    empty = pd.DataFrame(columns=SNAPSHOT_COLUMNS)
    store.write_snapshot(con, empty, "old-run", data_end=old)
    con.close()
    companies = pd.DataFrame(
        {"ticker": ["AAAA"], "board": ["Utama"], "is_delisted": [False]}
    )
    monkeypatch.setattr(cli, "load_companies", lambda con: companies)

    # Without the flag the old snapshot stays: catch-up would start there.
    assert runner.invoke(cli.app, ["signals-snapshot"]).exit_code == 0
    con = warehouse.connect()
    assert [d for d, _ in _snapshot_runs(con)] == ["2025-12-01", "2026-01-15"]
    con.close()

    result = runner.invoke(cli.app, ["signals-snapshot", "--replace-unused"])
    assert result.exit_code == 0, result.output
    assert "Snapshot for 2026-01-15: 0 pairs." in result.output
    con = warehouse.connect()
    assert [d for d, _ in _snapshot_runs(con)] == ["2026-01-15"]

    # Once a digest was sent, the flag refuses and changes nothing.
    store.record_digest(
        con, date(2026, 1, 16), pd.DataFrame(columns=store.DECISIONS), "t", 1, False
    )
    before = _snapshot_runs(con)
    con.close()
    result = runner.invoke(cli.app, ["signals-snapshot", "--replace-unused"])
    assert result.exit_code == 1
    assert "digest" in result.output
    con = warehouse.connect()
    assert _snapshot_runs(con) == before
    con.close()


def test_backtest_writes_the_live_and_the_trial_snapshot_together(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    _fake_engine(monkeypatch, [])
    written = []

    def write_that_runs_the_callback(con, *frames, before_commit, **kw):
        before_commit(con, "run-id")
        return "run-id"

    def fake_snapshot(con, frame, run_id, *, data_end, trial=False):
        written.append((frame, run_id, trial))
        return not trial  # the trial one is refused: the live one still goes in

    monkeypatch.setattr(cli, "build_trial_snapshot", lambda *args: "trial")
    monkeypatch.setattr(cli, "write_results", write_that_runs_the_callback)
    monkeypatch.setattr(cli, "write_snapshot", fake_snapshot)
    result = runner.invoke(cli.app, ["backtest"])
    assert result.exit_code == 0, result.output
    assert written == [("snapshot", "run-id", False), ("trial", "run-id", True)]
    assert (
        "Trial snapshot for 2026-01-15 not written: a day after it was already "
        "logged." in result.output
    )
    assert "digest after that day" not in result.output

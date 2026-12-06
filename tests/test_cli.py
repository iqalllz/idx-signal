from datetime import date

import duckdb
import pandas as pd
from google.auth.exceptions import DefaultCredentialsError
from typer.testing import CliRunner

from idx_signal import cli, config, storage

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
    assert calls == ["deps", ["build", "--select", "fct_daily_price"]]
    calls.clear()
    runner.invoke(cli.app, ["transform"])
    assert calls[-1] == ["build"]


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


def test_transform_cli_target_prod_skips_duckdb(monkeypatch):
    """prod builds in BigQuery, so DuckDB must never be opened."""

    def no_duckdb():
        raise AssertionError("prod must not open DuckDB")

    calls = []
    monkeypatch.setattr(cli.warehouse, "connect", no_duckdb)
    monkeypatch.setattr(cli, "ensure_packages", lambda: None)
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append((args, target)) or True
    )
    result = runner.invoke(cli.app, ["transform", "--target", "prod"])
    assert result.exit_code == 0
    assert calls == [(["build"], "prod")]


def test_cloud_bootstrap_requires_project(monkeypatch):
    """Without GCP_PROJECT_ID nothing may touch BigQuery or dbt."""
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)

    def must_not_run(*args, **kwargs):
        raise AssertionError("cloud-bootstrap must stop before any cloud work")

    monkeypatch.setattr(cli.cloud, "ensure_dataset", must_not_run)
    monkeypatch.setattr(cli.cloud, "bootstrap", must_not_run)
    monkeypatch.setattr(cli, "run_dbt", must_not_run)
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert "GCP_PROJECT_ID" in result.output
    assert "Traceback" not in result.output


def test_cloud_bootstrap_loads_then_builds_prod(monkeypatch):
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    monkeypatch.delenv("BQ_LOCATION", raising=False)
    calls = []
    monkeypatch.setattr(cli.cloud, "client", lambda: "fake-bq")

    def fake_ensure_dataset(bq, location):
        calls.append(("dataset", bq, location))

    def fake_bootstrap(bq):
        calls.append(("bootstrap", bq))
        return {"universe": 1, "prices": 2, "actions": 0}

    monkeypatch.setattr(cli.cloud, "ensure_dataset", fake_ensure_dataset)
    monkeypatch.setattr(cli.cloud, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(cli, "ensure_packages", lambda: calls.append(("deps",)))
    monkeypatch.setattr(
        cli, "run_dbt", lambda args, target="dev": calls.append((args, target)) or True
    )
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 0, result.output
    assert "prices: 2 rows" in result.output
    assert calls == [
        ("dataset", "fake-bq", "asia-southeast2"),
        ("bootstrap", "fake-bq"),
        ("deps",),
        (["build"], "prod"),
    ]


def test_cloud_bootstrap_missing_credentials_is_a_clean_error(monkeypatch):
    """First cloud run without `gcloud auth application-default login`."""
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")

    def no_credentials():
        raise DefaultCredentialsError("no ADC found")

    def must_not_run(*args, **kwargs):
        raise AssertionError("must stop before any BigQuery or dbt work")

    monkeypatch.setattr(cli.cloud, "client", no_credentials)
    monkeypatch.setattr(cli.cloud, "ensure_dataset", must_not_run)
    monkeypatch.setattr(cli, "run_dbt", must_not_run)
    result = runner.invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 1
    assert "gcloud auth application-default login" in result.output
    assert "Traceback" not in result.output

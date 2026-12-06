from datetime import date

import pandas as pd
from typer.testing import CliRunner

from idx_signal import cli, storage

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


def test_init_warehouse_prints_views(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    _write_universe(["BBCA"])
    result = runner.invoke(cli.app, ["init-warehouse"])
    assert result.exit_code == 0, result.output
    assert "raw.universe" in result.output

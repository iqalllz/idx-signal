import json
import os
import re
from datetime import date
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest
from dbt_fixtures import build_raw_fixture
from test_backtest_store import make_gate
from typer.testing import CliRunner

from idx_signal import cli, config, storage, transform, warehouse
from idx_signal.backtest.store import write_results
from idx_signal.backtest.walkforward import (
    FOLD_PARAMS_COLUMNS,
    SKIPS_COLUMNS,
    TRADES_COLUMNS,
    BacktestResult,
    qualify,
)
from idx_signal.transform import PROJECT_DIR, ensure_packages, run_dbt

# Status and failing-row count of every dbt test of the module's build, by test name.
TEST_RESULTS: dict[str, tuple[str, int | None]] = {}


def test_dbt_debug_connects(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    assert run_dbt(["debug"]) is True


@pytest.fixture(scope="module")
def built_warehouse(tmp_path_factory):
    """Build the fixture data, run `dbt build`, yield a DuckDB connection.

    Module scope: dbt is slow, so every test in a file shares one build.
    tmp_path/monkeypatch are function-scoped, hence MonkeyPatch.context().
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("IDX_DATA_DIR", str(tmp_path_factory.mktemp("data")))
        build_raw_fixture()
        ensure_packages()
        # The daily build: it must work with no backtest tables in the warehouse.
        assert run_dbt(
            [
                "build",
                "--exclude",
                "tag:backtest",
                "--exclude",
                "tag:signals",
                "--exclude",
                "tag:trial",
            ]
        )
        # target/ is shared and overwritten by later dbt runs, so read it now.
        results = json.loads((PROJECT_DIR / "target" / "run_results.json").read_text())
        TEST_RESULTS.clear()
        TEST_RESULTS.update(
            {
                r["unique_id"].split(".")[2]: (r["status"], r["failures"])
                for r in results["results"]
                if r["unique_id"].startswith("test.")
            }
        )
        # Not read_only: dbt keeps its own connection open in-process, and
        # DuckDB rejects opening the same file with a different configuration.
        con = duckdb.connect(str(config.warehouse_path()))
        yield con
        con.close()


def test_build_succeeds_on_fixture(built_warehouse):
    assert built_warehouse is not None


def test_stg_universe_latest_load_only_and_board_blank_to_null(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT ticker, board FROM staging.stg_universe"
    ).fetchall()
    assert {t for t, _ in rows} == {
        "AAAA",
        "BBBB",
        "CCCC",
        "DDDD",
        "EEEE",
        "FFFF",
        "GGGG",
        "HHHH",
        "IIII",
    }
    assert dict(rows)["CCCC"] is None


def test_stg_prices_latest_load_wins(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT close FROM staging.stg_prices WHERE ticker = 'AAAA' AND date = DATE '2026-01-05'"
    ).fetchall()
    assert rows == [(999.0,)]


def _closes(con, ticker):
    return dict(
        con.execute(
            "SELECT date, close FROM staging.stg_prices WHERE ticker = ? ORDER BY date",
            [ticker],
        ).fetchall()
    )


def test_stitch_full_plus_later_daily(built_warehouse):
    closes = _closes(built_warehouse, "GGGG")
    assert sorted(closes) == [
        date(2026, 1, 5),
        date(2026, 1, 6),
        date(2026, 1, 7),
        date(2026, 1, 8),
        date(2026, 1, 12),
    ]
    assert closes[date(2026, 1, 8)] == 99.0  # on base_end the newest load wins
    assert closes[date(2026, 1, 12)] == 54.0


def test_newest_full_load_wins_whole_series(built_warehouse):
    closes = _closes(built_warehouse, "HHHH")
    assert len(closes) == 5
    assert set(closes.values()) == {5.0}


def test_daily_only_ticker_kept(built_warehouse):
    assert _closes(built_warehouse, "IIII") == {date(2026, 1, 12): 7.0}


def test_stg_types(built_warehouse):
    sector_type, delisted_type, delisted_on = built_warehouse.execute(
        "SELECT typeof(sector), typeof(delisted_on), delisted_on "
        "FROM staging.stg_universe WHERE ticker = 'DDDD'"
    ).fetchone()
    assert sector_type == "VARCHAR"
    assert delisted_type == "DATE"
    assert delisted_on == date(2025, 6, 30)


def test_dim_date_calendar(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT date, trading_day_index, prev_trading_date FROM marts.dim_date ORDER BY date"
    ).fetchall()
    assert len(rows) == 8
    dates = [r[0] for r in rows]
    assert date(2026, 1, 9) not in dates  # holiday: IHSG has no row
    assert date(2026, 1, 7) in dates  # IHSG volume is 0 that day, still a trading day
    assert [r[1] for r in rows] == list(range(1, 9))
    assert {r[0]: r[2] for r in rows}[date(2026, 1, 12)] == date(2026, 1, 8)


def test_dim_company_padding_and_missing(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT ticker, last_trade_date, trading_days_with_volume, has_prices, is_delisted "
        "FROM marts.dim_company"
    ).fetchall()
    by_ticker = {r[0]: r[1:] for r in rows}
    assert set(by_ticker) == {
        "AAAA",
        "BBBB",
        "CCCC",
        "DDDD",
        "EEEE",
        "FFFF",
        "GGGG",
        "HHHH",
        "IIII",
    }
    assert by_ticker["BBBB"][0] == date(2026, 1, 15)
    assert by_ticker["BBBB"][1] == 6
    assert by_ticker["CCCC"][2] is False
    assert by_ticker["DDDD"][2] is False
    assert by_ticker["DDDD"][3] is True
    assert by_ticker["CCCC"][1] == 0


def test_stg_dates_are_dates(built_warehouse):
    types = built_warehouse.execute(
        "SELECT typeof(p.date), typeof(a.date) "
        "FROM staging.stg_prices p, staging.stg_actions a LIMIT 1"
    ).fetchone()
    assert types == ("DATE", "DATE")


def _fact(con, ticker, column):
    """Return {date: value} of one fct_daily_price column for one ticker."""
    rows = con.execute(
        f"SELECT date, {column} FROM marts.fct_daily_price WHERE ticker = ? ORDER BY date",
        [ticker],
    ).fetchall()
    return dict(rows)


def test_split_as_traded_prices(built_warehouse):
    aaaa = _fact(built_warehouse, "AAAA", "split_factor_after")
    for day in (5, 6, 7):
        assert aaaa[date(2026, 1, day)] == pytest.approx(2.0)
    for day in (8, 12, 13, 14, 15):
        assert aaaa[date(2026, 1, day)] == pytest.approx(1.0)
    assert _fact(built_warehouse, "AAAA", "close_traded")[
        date(2026, 1, 6)
    ] == pytest.approx(202.0)

    bbbb = _fact(built_warehouse, "BBBB", "split_factor_after")
    assert bbbb[date(2026, 1, 5)] == pytest.approx(2.0)  # 0.5 x 4
    for day in (6, 7, 8, 12, 13):
        assert bbbb[date(2026, 1, day)] == pytest.approx(4.0)
    assert bbbb[date(2026, 1, 14)] == pytest.approx(1.0)
    assert bbbb[date(2026, 1, 15)] == pytest.approx(1.0)
    assert _fact(built_warehouse, "BBBB", "volume_traded")[
        date(2026, 1, 5)
    ] == pytest.approx(250)


def test_dividend_adjustment(built_warehouse):
    factor = _fact(built_warehouse, "AAAA", "adj_factor")
    for d, value in factor.items():
        expected = 0.95 if d < date(2026, 1, 13) else 1.0
        assert value == pytest.approx(expected, abs=1e-9)


def test_padding_rows_flagged_and_return_zero(built_warehouse):
    has_trade = _fact(built_warehouse, "BBBB", "has_trade")
    ret = _fact(built_warehouse, "BBBB", "return_1d")
    for day in (12, 13):
        assert has_trade[date(2026, 1, day)] is False
        assert ret[date(2026, 1, day)] == 0.0
    firsts = built_warehouse.execute(
        "SELECT ticker, return_1d FROM marts.fct_daily_price "
        "WHERE (ticker, date) IN (SELECT ticker, MIN(date) FROM marts.fct_daily_price GROUP BY ticker)"
    ).fetchall()
    assert firsts and all(r[1] is None for r in firsts)


def test_value_traded_and_index_flag(built_warehouse):
    assert _fact(built_warehouse, "AAAA", "value_traded")[
        date(2026, 1, 6)
    ] == pytest.approx(101 * 1000)
    ihsg = built_warehouse.execute(
        "SELECT is_index, trading_day_index FROM marts.fct_daily_price WHERE ticker = 'IHSG'"
    ).fetchall()
    assert len(ihsg) == 8
    assert all(r[0] is True and r[1] is not None for r in ihsg)


def test_split_factor_and_traded_values_are_exact(built_warehouse):
    # 20 and 5/3 are not exact in binary floating point: exp(ln(20)) is
    # 19.999999999999996. Rounding the factor and the traded values fixes that,
    # so these use exact == on purpose.
    eeee = _fact(built_warehouse, "EEEE", "split_factor_after")
    assert eeee[date(2026, 1, 5)] == 20.0
    assert eeee[date(2026, 1, 13)] == 1.0
    assert _fact(built_warehouse, "EEEE", "close_traded")[date(2026, 1, 5)] == 12800.0
    volume = _fact(built_warehouse, "EEEE", "volume_traded")
    assert volume[date(2026, 1, 5)] == 1470
    assert volume[date(2026, 1, 13)] == 1470

    ffff = _fact(built_warehouse, "FFFF", "split_factor_after")
    assert ffff[date(2026, 1, 5)] == 1.666667
    assert _fact(built_warehouse, "FFFF", "close_traded")[date(2026, 1, 5)] == 500.0
    assert _fact(built_warehouse, "FFFF", "volume_traded")[date(2026, 1, 5)] == 600


def test_volume_traded_is_a_whole_number(built_warehouse):
    assert built_warehouse.execute(
        "SELECT typeof(volume_traded) FROM marts.fct_daily_price LIMIT 1"
    ).fetchone() == ("BIGINT",)
    assert built_warehouse.execute(
        "SELECT typeof(split_factor_after) FROM marts.fct_daily_price LIMIT 1"
    ).fetchone() == ("DOUBLE",)


def test_is_tick_consistent(built_warehouse):
    rows = built_warehouse.execute(
        "SELECT ticker, date FROM marts.fct_daily_price "
        "WHERE NOT is_index AND NOT is_tick_consistent ORDER BY ticker, date"
    ).fetchall()
    # AAAA 2026-01-05: close 999 x 2 = 1998 is not a multiple of Rp5.
    # FFFF 2026-01-14: close 301 is not a multiple of Rp2.
    assert rows == [("AAAA", date(2026, 1, 5)), ("FFFF", date(2026, 1, 14))]
    # On-grid rows: 12,800 (tick 25), 202 (tick 2) and the IHSG row is NULL.
    assert all(_fact(built_warehouse, "EEEE", "is_tick_consistent").values())
    assert _fact(built_warehouse, "AAAA", "is_tick_consistent")[date(2026, 1, 6)]
    assert set(_fact(built_warehouse, "IHSG", "is_tick_consistent").values()) == {None}


def test_month_end_flag_unknown_on_last_loaded_day(built_warehouse):
    flags = dict(
        built_warehouse.execute(
            "SELECT date, is_month_end_trading_day FROM marts.dim_date"
        ).fetchall()
    )
    assert flags[date(2026, 1, 15)] is None  # last loaded day: not known yet
    assert [d for d, f in flags.items() if f] == []  # fixture has no month end
    assert all(f is False for d, f in flags.items() if d != date(2026, 1, 15))


def test_warn_tests_report_expected_rows(built_warehouse):
    by_name = {
        name: result
        for name, result in TEST_RESULTS.items()
        if "tick_consistent" in name or "return_1d" in name
    }
    tick = [r for n, r in by_name.items() if "tick_consistent" in n]
    assert tick == [("warn", 2)]
    big_moves = [r for n, r in by_name.items() if "return_1d" in n]
    # AAAA 2026-01-06: close 101 after the reloaded close of 999 is a -90% move.
    # GGGG 2026-01-08 (53 -> 99, +87%) and 2026-01-12 (99 -> 54, -45%): the daily
    # load's corrected 99 wins on base_end, so both neighbours jump.
    assert big_moves == [("warn", 3)]


def test_warns_about_ticker_without_full_load(built_warehouse):
    # Only IIII (daily load only) has no full base.
    assert TEST_RESULTS["warn_ticker_without_full_load"] == ("warn", 1)


def test_models_use_portable_type_names():
    # Engines name types differently; the dbt.type_*() macros pick the right name.
    forbidden = re.compile(
        r"\b(varchar|double|real|float|text|bigint)\b|::", re.IGNORECASE
    )
    for sql_file in (PROJECT_DIR / "models").rglob("*.sql"):
        code = "\n".join(
            line.split("--")[0] for line in sql_file.read_text().splitlines()
        )
        assert not forbidden.search(code), f"{sql_file.name} uses an engine type name"


def test_split_without_price_row_fails_build(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    orphan = pd.DataFrame(
        {
            "ticker": ["AAAA"],
            "date": pd.to_datetime(["2026-01-16"]),  # after AAAA's last price: no row
            "dividend": [0.0],
            "split_ratio": [2.0],
        }
    )
    storage.write_raw(orphan, "actions", "load_date=2026-12-08", "actions")
    con = duckdb.connect(str(config.warehouse_path()))
    warehouse.create_raw_views(con)
    con.close()
    ensure_packages()
    assert not run_dbt(
        ["build", "--select", "stg_prices", "stg_actions", "assert_split_has_price_row"]
    )


def test_transform_without_any_actions(tmp_path, monkeypatch):
    """No ticker has an action yet: raw.actions has no files, dbt must still build."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture(with_actions=False)
    result = CliRunner().invoke(cli.app, ["transform"])
    assert result.exit_code == 0, result.output
    # Not read_only: dbt's in-process connection is still open (see built_warehouse).
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        factors = con.execute(
            "SELECT DISTINCT split_factor_after FROM marts.fct_daily_price"
        ).fetchall()
    finally:
        con.close()
    assert factors == [(1.0,)]


def test_missing_load_kind_treated_as_full(tmp_path, monkeypatch):
    """Phase 1 files have no load_kind at all: the views add it, rows count as full."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    # Drop the column from every file, as if written before Phase 3.
    for path in (config.raw_dir()).rglob("*.parquet"):
        frame = pd.read_parquet(path)
        if "load_kind" in frame:
            frame.drop(columns="load_kind").to_parquet(path, index=False)
    result = CliRunner().invoke(cli.app, ["transform"])
    assert result.exit_code == 0, result.output
    con = duckdb.connect(str(config.warehouse_path()))
    try:
        # Newest full load per ticker wins: HHHH's 12-09 load has 5 rows; the
        # GGGG's "daily" load (2 rows) is now its newest full load and replaces the rest.
        counts = dict(
            con.execute(
                "SELECT ticker, count(*) FROM staging.stg_prices "
                "WHERE ticker IN ('GGGG', 'HHHH', 'IIII') GROUP BY ticker"
            ).fetchall()
        )
    finally:
        con.close()
    # Distinguishes the semantics: if NULL meant 'daily', no ticker would have a
    # base, nothing would be dropped and GGGG would keep all 5 dates (HHHH 5, IIII 1
    # would not tell them apart). With NULL = 'full', GGGG's newest load (2 rows)
    # is the base and its older load is ignored.
    assert counts == {"GGGG": 2, "HHHH": 5, "IIII": 1}


def test_prod_target_parses_offline(tmp_path, monkeypatch, restore_env):
    """`dbt parse` only reads project files, so the prod profile can be
    checked with a local file as the cloud path and no token or network."""
    monkeypatch.setenv("IDX_CLOUD_PATH", str(tmp_path / "cloud.duckdb"))
    ensure_packages()
    assert run_dbt(["parse"], target="prod") is True


@pytest.fixture
def restore_env():
    """run_dbt assigns os.environ directly; put back what it may have set."""
    names = ("IDX_CLOUD_PATH", "motherduck_token", "IDX_WAREHOUSE_PATH")
    saved = {n: os.environ.get(n) for n in names}
    yield
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def test_run_dbt_prod_requires_token_for_md(monkeypatch, restore_env):
    """An md: path without a token fails before dbt is invoked."""
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.delenv("MOTHERDUCK_TOKEN", raising=False)

    def dbt_must_not_run(*args, **kwargs):
        raise AssertionError("dbt must not be invoked without a token")

    monkeypatch.setattr(transform, "dbtRunner", dbt_must_not_run)
    with pytest.raises(RuntimeError, match="motherduck.md"):
        run_dbt(["parse"], target="prod")


def test_run_dbt_prod_passes_token_to_extension(monkeypatch, restore_env):
    """The DuckDB motherduck extension reads `motherduck_token` from the env."""
    monkeypatch.delenv("IDX_CLOUD_PATH", raising=False)
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "fake-token")
    monkeypatch.setenv("MOTHERDUCK_DATABASE", "somedb")

    class FakeRunner:
        def invoke(self, args):
            return SimpleNamespace(success=True)

    class FakeCon:
        def close(self):
            events.append("close")

    events = []
    monkeypatch.setattr(
        transform.cloud, "connect", lambda: events.append("connect") or FakeCon()
    )
    monkeypatch.setattr(transform, "dbtRunner", FakeRunner)
    assert run_dbt(["parse"], target="prod") is True
    assert os.environ["IDX_CLOUD_PATH"] == "md:somedb"
    assert os.environ["motherduck_token"] == "fake-token"
    # The database is created (connect) and released before dbt runs.
    assert events == ["connect", "close"]


def test_run_dbt_prod_local_path_does_not_connect(monkeypatch, restore_env, tmp_path):
    monkeypatch.setenv("IDX_CLOUD_PATH", str(tmp_path / "c.duckdb"))
    monkeypatch.setattr(
        transform.cloud, "connect", lambda: pytest.fail("must not connect")
    )
    monkeypatch.setattr(
        transform,
        "dbtRunner",
        lambda: SimpleNamespace(invoke=lambda a: SimpleNamespace(success=True)),
    )
    assert run_dbt(["parse"], target="prod") is True


def _row_count(path, table):
    con = duckdb.connect(str(path))
    try:
        return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def test_prod_target_builds_on_cloud_file(tmp_path, monkeypatch, restore_env):
    """End to end without network: bootstrap into a local DuckDB file standing
    in for MotherDuck, and compare with the dev build of the same raw data."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    cloud_file = tmp_path / "cloud.duckdb"
    monkeypatch.setenv("IDX_CLOUD_PATH", str(cloud_file))
    build_raw_fixture()
    dev = CliRunner().invoke(cli.app, ["transform"])
    assert dev.exit_code == 0, dev.output
    result = CliRunner().invoke(cli.app, ["cloud-bootstrap"])
    assert result.exit_code == 0, result.output
    assert "Cloud bootstrap succeeded." in result.output
    dev_rows = _row_count(config.warehouse_path(), "marts.fct_daily_price")
    assert dev_rows > 0
    assert _row_count(cloud_file, "marts.fct_daily_price") == dev_rows


def test_cloud_bootstrap_twice_same_counts(tmp_path, monkeypatch, restore_env):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    cloud_file = tmp_path / "cloud.duckdb"
    monkeypatch.setenv("IDX_CLOUD_PATH", str(cloud_file))
    build_raw_fixture()
    tables = ("raw.prices", "raw.universe", "raw.actions", "marts.fct_daily_price")
    counts = []
    for _ in range(2):
        result = CliRunner().invoke(cli.app, ["cloud-bootstrap"])
        assert result.exit_code == 0, result.output
        counts.append([_row_count(cloud_file, t) for t in tables])
    assert counts[0] == counts[1]


# --- Backtest marts (Phase 4) ----------------------------------------------


def _trade(strategy, ticker, entry_day, net, holding=1, reason="signal", idx=0):
    day = pd.Timestamp(entry_day).date()
    return {
        "strategy": strategy,
        "fold": "2026",
        "params_key": "p=1",
        "ticker": ticker,
        "entry_signal_date": day,
        "entry_date": day,
        "entry_price": 100.0,
        "shares": 100,
        "exit_signal_date": day,
        "exit_date": day,
        "exit_price": 100.0,
        "exit_reason": reason,
        "holding_days": holding,
        "gross_return": net,
        "net_return": net,
        "entry_idx": idx,
        "exit_idx": idx + holding,
    }


def _backtest_result() -> BacktestResult:
    days = [d.date() for d in pd.to_datetime(DAYS_ISO)]
    rows = [
        # AAAA: 16 closed trades (enough to qualify) + one open_at_end that must
        # be left out of every number except fct_backtest_trade.
        *[
            _trade(
                "ma_cross",
                "AAAA",
                days[i % 8],
                -0.01 if i % 4 == 0 else 0.02,
                idx=i,
            )
            for i in range(16)
        ],
        _trade("ma_cross", "AAAA", "2026-01-14", -0.5, reason="open_at_end", idx=99),
        # BBBB: three trades given out of order; the equity curve follows entry_date.
        _trade("ma_cross", "BBBB", "2026-01-13", 0.02, holding=1, idx=3),
        _trade("ma_cross", "BBBB", "2026-01-05", 0.10, holding=1, idx=1),
        _trade("ma_cross", "BBBB", "2026-01-08", -0.05, holding=2, idx=2),
        # Qualification edges (bollinger): 14 trades (one short), exactly 15,
        # and a mean of exactly zero (+-0.25 are exact in binary floating point).
        *[_trade("bollinger", "HHHH", days[i % 8], 0.02, idx=i) for i in range(14)],
        *[_trade("bollinger", "GGGG", days[i % 8], 0.02, idx=i) for i in range(15)],
        *[
            _trade("bollinger", "EEEE", days[i % 8], 0.25 if i % 2 else -0.25, idx=i)
            for i in range(16)
        ],
        # A second strategy that loses money, so strategy_qualified differs.
        _trade("donchian", "EEEE", "2026-01-06", -0.03, holding=2, idx=1),
        # IIII has a board that makes its history unknown.
        _trade("donchian", "IIII", "2026-01-12", 0.01, holding=1, idx=1),
    ]
    trades = pd.DataFrame(rows, columns=TRADES_COLUMNS)
    skips = pd.DataFrame(
        [
            ("ma_cross", "BBBB", "2026", 2, 1, 0, 0, 1),
            ("ma_cross", "BBBB", "2027", 1, 0, 4, 5, 2),
            # Tested but never traded: still gets a row, with zero trades.
            ("ma_cross", "GGGG", "2026", 3, 2, 1, 0, 0),
        ],
        columns=SKIPS_COLUMNS,
    )
    fold_params = pd.DataFrame(
        [("ma_cross", "2026", "p=1", 4, 3, 40, 0.01)], columns=FOLD_PARAMS_COLUMNS
    )
    coverage = {
        "stocks_tested": 4,
        "delisted_included": 0,
        "delisted_without_prices": 1,
        "board_history_unknown": 1,
    }
    return BacktestResult(trades, fold_params, skips, coverage)


DAYS_ISO = [
    "2026-01-05",
    "2026-01-06",
    "2026-01-07",
    "2026-01-08",
    "2026-01-12",
    "2026-01-13",
    "2026-01-14",
    "2026-01-15",
]


@pytest.fixture(scope="module")
def backtest_marts(built_warehouse):
    """Write a hand-made backtest result, then `dbt build --select tag:backtest`."""
    result = _backtest_result()
    baseline = pd.DataFrame(
        {
            "strategy": ["ma_cross"] * 2,
            "repeat": [0, 1],
            "pairs_qualified": [0, 1],
        }
    )
    # bollinger is marked on trial: its GGGG pair qualifies but may not signal.
    gate = pd.concat(
        [make_gate(), make_gate(strategy="bollinger", on_trial=True, passes=True)]
    )
    write_results(
        built_warehouse,
        result,
        baseline,
        gate,
        git_commit="test123",
        data_end=date(2026, 1, 15),
    )
    assert run_dbt(["build", "--select", "tag:backtest"])
    run_results = json.loads((PROJECT_DIR / "target" / "run_results.json").read_text())
    statuses = {
        r["unique_id"].split(".")[2]: r["status"] for r in run_results["results"]
    }
    return built_warehouse, result, statuses


def _performance(con):
    frame = con.execute(
        "SELECT * FROM marts.fct_strategy_performance ORDER BY strategy, ticker"
    ).df()
    return frame.set_index(["strategy", "ticker"])


def test_backtest_dbt_tests_pass(backtest_marts):
    _, _, statuses = backtest_marts
    assert statuses, "no results read"
    assert set(statuses.values()) == {"success", "pass"}


def test_marts_carry_the_run_id_of_the_stored_run(backtest_marts):
    con, _, _ = backtest_marts
    (run_id,) = con.execute("SELECT run_id FROM backtest.runs").fetchone()
    for mart in ("fct_backtest_trade", "fct_strategy_performance"):
        ids = con.execute(f"SELECT DISTINCT run_id FROM marts.{mart}").fetchall()
        assert ids == [(run_id,)], mart


def test_may_signal_is_pair_and_strategy_qualified_and_not_on_trial(backtest_marts):
    con, _, _ = backtest_marts
    performance = _performance(con)
    on_trial = performance.index.get_level_values("strategy") == "bollinger"
    expected = (
        performance["pair_qualified"] & performance["strategy_qualified"] & ~on_trial
    )
    assert performance["may_signal"].tolist() == expected.tolist()
    # donchian is negative overall, ma_cross AAAA qualifies and is positive:
    assert performance.loc[("ma_cross", "AAAA"), "may_signal"]
    assert not performance.loc[("ma_cross", "BBBB"), "may_signal"]  # 3 trades
    assert performance["may_signal"].any() and not performance["may_signal"].all()


def test_fct_backtest_trade_keeps_every_trade_with_board(backtest_marts):
    con, result, _ = backtest_marts
    rows = con.execute(
        "SELECT ticker, board, board_history_unknown, exit_reason"
        " FROM marts.fct_backtest_trade"
    ).fetchall()
    assert len(rows) == len(result.trades)  # open_at_end trade is kept here
    by_ticker = {t: (b, unknown) for t, b, unknown, _ in rows}
    assert by_ticker["BBBB"] == ("Development", False)
    assert by_ticker["IIII"] == ("Akselerasi", True)  # current board only
    assert ("AAAA", "Main", False, "open_at_end") in rows


def test_known_row_of_fct_strategy_performance(backtest_marts):
    con, _, _ = backtest_marts
    row = _performance(con).loc[("ma_cross", "BBBB")]
    assert row["trades"] == 3
    assert row["win_rate"] == pytest.approx(2 / 3)
    assert row["mean_net"] == pytest.approx(0.07 / 3)
    assert row["median_net"] == pytest.approx(0.02)
    # Equity after each trade (by entry_date): 1.10, 1.045, 1.0659.
    assert row["total_compounded"] == pytest.approx(1.1 * 0.95 * 1.02 - 1)
    assert row["max_drawdown"] == pytest.approx(0.95 - 1)  # 1.10 -> 1.045
    # Window 2026-01-01..2026-01-15 has 8 trading days; 1 + 2 + 1 held.
    assert row["exposure_pct"] == pytest.approx(100 * 4 / 8)
    assert (row["ara_no_fill"], row["liquidity"]) == (3, 1)
    assert (row["zero_lots"], row["no_trade_day"]) == (4, 5)
    assert row["overlap"] == 3  # summed over the two folds
    assert not row["pair_qualified"]  # only 3 trades
    assert row["strategy_qualified"]  # ma_cross pooled mean is positive
    assert row["ihsg_return"] == pytest.approx(7070 / 7000 - 1)
    close = dict(
        con.execute(
            "SELECT date, adj_close FROM marts.fct_daily_price WHERE ticker = 'BBBB'"
        ).fetchall()
    )
    first, last = close[date(2026, 1, 5)], close[date(2026, 1, 15)]
    assert row["buy_and_hold_return"] == pytest.approx(last / first - 1)


def test_open_at_end_trades_are_left_out_of_metrics(backtest_marts):
    con, _, _ = backtest_marts
    row = _performance(con).loc[("ma_cross", "AAAA")]
    assert row["trades"] == 16
    assert row["pair_qualified"]


def test_qualification_in_sql_equals_python_qualify(backtest_marts):
    con, result, _ = backtest_marts
    expected = qualify(result.trades).set_index(["strategy", "ticker"])
    got = _performance(con).loc[expected.index]  # skips-only pairs are not in qualify()
    assert list(got["trades"]) == list(expected["trades"])
    assert got["mean_net"].tolist() == pytest.approx(expected["mean_net"].tolist())
    assert list(got["pair_qualified"]) == list(expected["pair_qualified"])
    assert list(got["strategy_qualified"]) == list(expected["strategy_qualified"])
    assert set(got["strategy_qualified"]) == {True, False}  # both cases covered


def test_board_history_unknown_flows_to_performance(backtest_marts):
    con, _, _ = backtest_marts
    performance = _performance(con)
    assert performance.loc[("donchian", "IIII"), "board_history_unknown"]
    assert not performance.loc[("donchian", "EEEE"), "board_history_unknown"]


def test_pair_with_skips_only_gets_a_row(backtest_marts):
    con, _, _ = backtest_marts
    row = _performance(con).loc[("ma_cross", "GGGG")]
    assert row["trades"] == 0
    assert pd.isna(row["win_rate"]) and pd.isna(row["mean_net"])
    assert (row["ara_no_fill"], row["liquidity"]) == (3, 2)
    assert (row["zero_lots"], row["no_trade_day"]) == (1, 0)
    assert row["exposure_pct"] == 0
    assert not row["pair_qualified"]


def test_qualification_edges_14_15_trades_and_zero_mean(backtest_marts):
    con, _, _ = backtest_marts
    performance = _performance(con)
    assert performance.loc[("bollinger", "HHHH"), "trades"] == 14
    assert not performance.loc[("bollinger", "HHHH"), "pair_qualified"]
    assert performance.loc[("bollinger", "GGGG"), "trades"] == 15
    assert performance.loc[("bollinger", "GGGG"), "pair_qualified"]
    assert performance.loc[("bollinger", "GGGG"), "strategy_qualified"]
    assert not performance.loc[("bollinger", "GGGG"), "may_signal"]  # on trial
    assert performance.loc[("bollinger", "EEEE"), "mean_net"] == 0
    assert not performance.loc[("bollinger", "EEEE"), "pair_qualified"]


def _write_last_bar(ticker, close, load_date):
    """A later daily load that brings one bar, 2026-01-15, for `ticker`."""
    bar = pd.DataFrame(
        {
            "ticker": [ticker],
            "date": [pd.Timestamp("2026-01-15")],
            "open": [100.0],
            "high": [110.0],
            "low": [90.0],
            "close": [close],
            "adj_close": [close],
            "volume": [0 if close is None else 1000],
            "load_kind": ["daily"],
        }
    ).astype({"close": "float64", "adj_close": "float64"})
    storage.write_raw(bar, "prices", f"load_date={load_date}", ticker)
    con = warehouse.connect()
    warehouse.create_raw_views(con)
    con.close()


PRICE_MODELS = ["build", "--select", "+fct_daily_price", "+dim_company"]


def test_missing_index_close_passes_and_a_later_load_fills_it(tmp_path, monkeypatch):
    # The morning after a trading day Yahoo can still lack the index's close.
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    ensure_packages()

    def index_close():
        con = warehouse.connect()
        try:
            return con.execute(
                "SELECT close FROM marts.fct_daily_price "
                "WHERE ticker = 'IHSG' AND date = '2026-01-15'"
            ).fetchall()
        finally:
            con.close()

    _write_last_bar("IHSG", None, "2026-12-10")
    assert run_dbt(PRICE_MODELS)
    assert index_close() == [(None,)]  # the trading day is there, without a close
    _write_last_bar("IHSG", 105.0, "2026-12-11")
    assert run_dbt(PRICE_MODELS)
    assert index_close() == [(105.0,)]


def test_missing_stock_close_still_fails_the_build(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    build_raw_fixture()
    ensure_packages()
    _write_last_bar("BBBB", None, "2026-12-10")
    assert not run_dbt(PRICE_MODELS)
    results = json.loads((PROJECT_DIR / "target" / "run_results.json").read_text())
    failed = [r["unique_id"] for r in results["results"] if r["status"] == "fail"]
    # Staging catches it first; dbt then skips everything built on it.
    assert [name.split(".")[2] for name in failed] == ["not_null_stg_prices_close"]


def _corrected(con, ticker, *corrections):
    """stg_prices of one ticker with these rows in the corrections list.

    stg_prices is a view, so it answers for whatever the list holds; the list is put
    back afterwards because every test in this file shares the warehouse.
    """
    con.execute("BEGIN")
    try:
        for row in corrections:
            con.execute(
                "INSERT INTO staging.price_corrections VALUES (?,?,?,?,?,?,'test')",
                [ticker, *row],
            )
        return con.execute(
            "SELECT date, close, adj_close, volume FROM staging.stg_prices"
            " WHERE ticker = ? ORDER BY date",
            [ticker],
        ).fetchall()
    finally:
        con.execute("ROLLBACK")


# GGGG closes at 50, 51, 52 (5 to 7 January), 99 (the 8th) and 54 (the 12th).
JAN = {d: date(2026, 1, d) for d in (5, 6, 7, 8, 12)}


def test_a_correction_scales_the_rows_it_names(built_warehouse):
    # Everything before the 8th is on an old basis: halve it.
    rows = _corrected(built_warehouse, "GGGG", (None, JAN[7], 0.5, JAN[8], 99 / 52))
    assert [r[1] for r in rows] == pytest.approx([25.0, 25.5, 26.0, 99.0, 54.0])
    assert [r[2] for r in rows] == pytest.approx([25.0, 25.5, 26.0, 99.0, 54.0])
    # Twice the shares at half the price: the money traded stays the same.
    assert [r[3] for r in rows] == [2000, 2000, 2000, 1000, 1000]


def test_a_correction_stops_once_yahoo_has_repaired_the_prices(built_warehouse):
    # The list says the 8th was 0.95 of the day before; it is not (any more).
    rows = _corrected(built_warehouse, "GGGG", (None, JAN[7], 0.5, JAN[8], 0.95))
    assert [r[1] for r in rows] == [50.0, 51.0, 52.0, 99.0, 54.0]


def test_corrections_of_one_stock_multiply(built_warehouse):
    rows = _corrected(
        built_warehouse,
        "GGGG",
        (None, JAN[7], 0.5, JAN[8], 99 / 52),
        (JAN[6], JAN[6], 2.0, JAN[6], 51 / 50),
    )
    assert [r[1] for r in rows] == pytest.approx([25.0, 51.0, 26.0, 99.0, 54.0])


def test_a_correction_without_a_factor_drops_the_rows(built_warehouse):
    rows = _corrected(built_warehouse, "GGGG", (None, JAN[6], None, JAN[7], 52 / 51))
    assert [r[0] for r in rows] == [JAN[7], JAN[8], JAN[12]]

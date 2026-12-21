"""One end-to-end run on the fixture warehouse, through every seam.

load_prices / load_ihsg / load_companies -> run_walkforward -> chance_baseline
-> write_results -> `dbt build --select tag:backtest` -> build_report.

The other backtest tests cover each piece alone with hand-made inputs; this one
guards against the pieces drifting apart (column names, run ids, the window).
A toy strategy keeps it fast.
"""

from datetime import date
from typing import ClassVar

import duckdb
import numpy as np
import pandas as pd
import pytest
from dbt_fixtures import build_raw_fixture

from idx_signal import config
from idx_signal.backtest import report
from idx_signal.backtest.baseline import chance_baseline, random_averages
from idx_signal.backtest.data import load_companies, load_ihsg, load_prices
from idx_signal.backtest.gate import rule_gate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.store import write_results
from idx_signal.backtest.strategies.base import Strategy
from idx_signal.backtest.walkforward import first_test_year, qualify, run_walkforward
from idx_signal.transform import ensure_packages, run_dbt


class EveryN(Strategy):
    """Enter every `period` rows, exit one row later."""

    name = "every_n"
    grid: ClassVar[list[dict]] = [{"period": 3}, {"period": 4}]

    def signals(self, prices):
        idx = np.arange(len(prices))
        p = self.params["period"]
        return idx % p == 0, idx % p == 1


def _with_history(frame: pd.DataFrame) -> pd.DataFrame:
    """Prepend second-half-2025 rows and make the stock liquid.

    The fixture warehouse has eight days in January 2026 only, so there is no
    year to tune on and the tiny fixture volumes would block every fill. The
    padding copies the first real row (flat prices); the loaders, engine and
    marts then run unchanged.
    """
    days = pd.bdate_range("2025-07-01", "2025-12-31").date
    pad = pd.concat([frame.iloc[[0]]] * len(days), ignore_index=True)
    pad["date"] = days
    out = pd.concat([pad, frame], ignore_index=True)
    out["trading_day_index"] = range(len(out))
    out["has_trade"] = True
    out["value_traded"] = 1e10
    out["adv20"] = 1e10
    return out


@pytest.fixture(scope="module")
def warehouse_con(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("IDX_DATA_DIR", str(tmp_path_factory.mktemp("data")))
        build_raw_fixture()
        ensure_packages()
        assert run_dbt(
            [
                "build",
                "--exclude",
                "tag:backtest",
                "--exclude",
                "tag:signals",
                "--exclude",
                "tag:trial",
            ],
            "dev",
        )
        # Same-process connection, like the dbt tests in test_transform.py.
        con = duckdb.connect(str(config.warehouse_path()))
        yield con
        con.close()


def test_pipeline_from_marts_to_report(warehouse_con):
    con = warehouse_con
    prices = {t: _with_history(f) for t, f in load_prices(con).items()}
    ihsg = load_ihsg(con)
    companies = load_companies(con)
    data_end = ihsg["date"].max()
    assert data_end == date(2026, 1, 15)
    rules = Rules.load()

    result = run_walkforward(
        prices, companies, rules, {"every_n": EveryN}, data_end=data_end
    )
    assert len(result.trades) > 0, "the toy run must trade, or this test is vacuous"
    assert set(result.fold_params["fold"]) == {"2026", "live"}
    baseline = chance_baseline(
        result.trades,
        prices,
        rules,
        repeats=2,
        data_end=data_end,
        first_test_year=first_test_year(result.fold_params, data_end.year),
    )
    runs = random_averages(
        result.trades,
        prices,
        rules,
        "every_n",
        repeats=2,
        data_end=data_end,
        first_test_year=2026,
    )
    assert runs["mean_net"].notna().all()
    gate = rule_gate(result.trades, lambda strategy: runs, {"every_n": EveryN})
    assert gate["trades"].item() > 0
    run_id = write_results(
        con, result, baseline, gate, git_commit="e2e", data_end=data_end
    )
    assert run_dbt(["build", "--select", "tag:backtest"], "dev")

    # The marts hold this run's rows, trade for trade.
    for mart in ("fct_backtest_trade", "fct_strategy_performance"):
        ids = con.execute(f"SELECT DISTINCT run_id FROM marts.{mart}").fetchall()
        assert ids == [(run_id,)], mart
    (n_trades,) = con.execute(
        "SELECT count(*) FROM marts.fct_backtest_trade"
    ).fetchone()
    assert n_trades == len(result.trades)
    # SQL qualification agrees with Python on the real engine's output.
    expected = qualify(result.trades).set_index(["strategy", "ticker"])
    got = (
        con.execute(
            "SELECT strategy, ticker, trades, pair_qualified, may_signal"
            " FROM marts.fct_strategy_performance"
        )
        .df()
        .set_index(["strategy", "ticker"])
        .loc[expected.index]
    )
    assert got["trades"].tolist() == expected["trades"].tolist()
    assert got["pair_qualified"].tolist() == expected["pair_qualified"].tolist()
    assert (
        got["may_signal"].tolist()
        == (expected["pair_qualified"] & expected["strategy_qualified"]).tolist()
    )

    # The report renders from those tables and its trade count matches.
    month, text = report.build_report(con)
    assert month == "2026-01"
    closed = int((result.trades["exit_reason"] != "open_at_end").sum())
    assert f"| every_n | {closed} |" in text
    for heading in ("Pooled out-of-sample results", "Skipped signals"):
        assert heading in text

"""One end-to-end signal run on the dbt fixture warehouse, through every seam.

dbt marts -> a hand-written snapshot (what `idx signals-snapshot` would
store) -> run_signals(send=False) -> signals.positions -> real
`dbt build --select tag:signals` -> marts.fct_signal.

The other signal tests cover each piece alone; this one guards against the
pieces drifting apart (table and column names, dates, the dbt selector). The
fixture has eight days, so adv20 is undefined and every entry is "not sent"
(liquidity estimate); those rows still reach fct_signal.
"""

import json
from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest
from dbt_fixtures import build_raw_fixture

from idx_signal import config
from idx_signal.backtest.strategies import STRATEGIES, Strategy
from idx_signal.signals import store
from idx_signal.signals.run import run_signals
from idx_signal.signals.snapshot import SNAPSHOT_COLUMNS
from idx_signal.signals.trial import run_trial
from idx_signal.transform import ensure_packages, run_dbt


class Always(Strategy):
    """Enter on every row, never exit by rule."""

    name = "always"

    def signals(self, prices):
        n = len(prices)
        return np.ones(n, dtype=bool), np.zeros(n, dtype=bool)

    def describe_exit(self):
        return "Never exits by rule."


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    monkeypatch.setitem(STRATEGIES, "always", Always)
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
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
    con = duckdb.connect(str(config.warehouse_path()))
    snapshot = pd.DataFrame(
        [
            {
                "data_end": date(2026, 1, 7),
                "strategy": "always",
                "params_key": "",
                "params_json": json.dumps({}),
                "ticker": "AAAA",
                "oos_trades": 20,
                "win_rate": 0.6,
                "mean_net": 0.01,
            }
        ],
        columns=SNAPSHOT_COLUMNS,
    )
    store.write_snapshot(con, snapshot, "e2e")
    con.close()
    return config.warehouse_path()


def test_signal_run_from_marts_to_fct_signal(warehouse, capsys):
    result = run_signals(
        lambda: duckdb.connect(str(warehouse)),
        today=date(2026, 1, 15),
        send=False,
        sender=None,
        target="dev",
    )
    assert result.status == "printed"
    out = capsys.readouterr().out
    # Trading days after the snapshot: 01-08, 01-12, 01-13, 01-14, 01-15.
    assert out.count("IDX signals for") == 5
    con = duckdb.connect(str(warehouse))
    try:
        (n,) = con.execute("SELECT count(*) FROM marts.fct_signal").fetchone()
        (logged,) = con.execute("SELECT count(*) FROM signals.digests").fetchone()
    finally:
        con.close()
    assert n > 0
    assert logged == 0  # --no-send records nothing


def test_trial_run_from_marts_to_fct_trial_signal(warehouse):
    with duckdb.connect(str(warehouse)) as con:
        snapshot = store.read_snapshots(con)[SNAPSHOT_COLUMNS]
        store.write_snapshot(con, snapshot, "e2e", trial=True)
    result = run_trial(
        lambda: duckdb.connect(str(warehouse)), today=date(2026, 1, 15), target="dev"
    )
    assert (result.status, result.days_logged) == ("logged", 5)
    with duckdb.connect(str(warehouse)) as con:
        # Eight days are too few for adv20, so no entry passes the liquidity
        # estimate; the mart exists and is empty (test_signals_mart.py fills it).
        (n,) = con.execute("SELECT count(*) FROM marts.fct_trial_signal").fetchone()
        (sent,) = con.execute("SELECT count(*) FROM signals.digests").fetchone()
    assert n == 0 and sent == 0

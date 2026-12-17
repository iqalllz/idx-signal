"""Tests for `idx trial`: rules followed live without sending anything.

Same small hand-written warehouse as test_signals_run.py: AAAA spikes on rows 24
and 28 (entries) and dips on row 27 (exit); the snapshot ends on row 22.
"""

import ast
from pathlib import Path

import duckdb
import pytest
from test_signals_run import (
    DAYS,
    SNAPSHOT_END,
    FakeDbt,
    FakeSender,
    Toy,
    _snapshot,
    build_warehouse,
    factory,
    read,
    run,
)
from typer.testing import CliRunner

from idx_signal import cli, config
from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.signals import store, trial
from idx_signal.signals.run import SignalsFailed
from idx_signal.signals.trial import TrialSummary, run_trial, summary_line

TRIAL_DAY_SQL = "SELECT trading_date FROM signals.trial_days ORDER BY 1"
DECISIONS_SQL = (
    "SELECT trading_date, strategy, ticker, kind, snapshot_data_end"
    " FROM signals.trial_decisions ORDER BY trading_date, kind"
)
POSITIONS_SQL = "SELECT * FROM signals.trial_positions ORDER BY signal_id"


@pytest.fixture(autouse=True)
def toy_strategy(monkeypatch):
    monkeypatch.setitem(STRATEGIES, "toy", Toy)


@pytest.fixture
def wh(tmp_path):
    """A warehouse with a trial snapshot and no live one."""
    path = tmp_path / "w.duckdb"
    build_warehouse(path, snapshot=False)
    with duckdb.connect(str(path)) as con:
        store.write_snapshot(con, _snapshot(), "t-1", trial=True)
    return path


def follow(path, *, today=DAYS[-1], dbt=None):
    return run_trial(factory(path), today=today, target="dev", dbt=dbt or FakeDbt())


def days(frame):
    return [d.date() for d in frame["trading_date"]]


def test_first_run_logs_every_pending_day_and_tracks_positions(wh):
    dbt = FakeDbt()
    result = follow(wh, dbt=dbt)
    assert result == TrialSummary(
        "logged", days_logged=7, new_entries=2, open_positions=1
    )
    assert days(read(wh, TRIAL_DAY_SQL)) == DAYS[23:]
    got = read(wh, DECISIONS_SQL)
    assert list(zip(days(got), got["kind"], strict=True)) == [
        (DAYS[24], "entry"),
        (DAYS[27], "exit"),
        (DAYS[28], "entry"),
    ]
    assert read(wh, POSITIONS_SQL)["status"].tolist() == ["closed", "open"]
    assert dbt.calls == [(["build", "--select", "tag:trial"], "dev")]


def test_rerun_changes_nothing(wh):
    follow(wh)
    before = [read(wh, sql) for sql in (TRIAL_DAY_SQL, DECISIONS_SQL, POSITIONS_SQL)]
    assert follow(wh) == TrialSummary("up_to_date", open_positions=1)
    after = [read(wh, sql) for sql in (TRIAL_DAY_SQL, DECISIONS_SQL, POSITIONS_SQL)]
    for a, b in zip(before, after, strict=True):
        assert a.equals(b)


def test_missed_evenings_are_caught_up_like_single_ones(wh, tmp_path):
    other = tmp_path / "each.duckdb"
    build_warehouse(other, snapshot=False)
    with duckdb.connect(str(other)) as con:
        store.write_snapshot(con, _snapshot(), "t-1", trial=True)
    for day in DAYS[23:]:
        follow(other, today=day)
    follow(wh)
    for sql in (TRIAL_DAY_SQL, DECISIONS_SQL, POSITIONS_SQL):
        assert read(wh, sql).equals(read(other, sql))


def test_logged_day_survives_rewritten_prices(wh):
    follow(wh, today=DAYS[25])
    entry = f"toy|AAAA|{DAYS[24]}"
    assert entry in read(wh, POSITIONS_SQL)["signal_id"].tolist()
    with duckdb.connect(str(wh)) as con:  # a dividend rewrites the spike away
        con.execute(
            "UPDATE marts.fct_daily_price SET adj_close = 1000"
            " WHERE ticker = 'AAAA' AND date = ?",
            [DAYS[24]],
        )
    follow(wh)
    assert entry in read(wh, POSITIONS_SQL)["signal_id"].tolist()


def test_a_newer_empty_snapshot_stops_entries_but_not_exits(wh):
    # A later backtest in which no rule passes the gate: an empty snapshot.
    with duckdb.connect(str(wh)) as con:
        empty = _snapshot().iloc[0:0]
        store.write_snapshot(con, empty, "t-2", data_end=DAYS[25], trial=True)
    result = follow(wh)
    assert (result.new_entries, result.open_positions) == (1, 0)
    assert read(wh, POSITIONS_SQL)["status"].tolist() == ["closed"]


def test_only_empty_snapshots_still_succeed(tmp_path):
    path = tmp_path / "w.duckdb"
    build_warehouse(path, snapshot=False)
    with duckdb.connect(str(path)) as con:
        empty = _snapshot().iloc[0:0]
        store.write_snapshot(con, empty, "t-1", data_end=SNAPSHOT_END, trial=True)
    assert follow(path) == TrialSummary("logged", days_logged=7)
    assert read(path, POSITIONS_SQL).empty


def test_without_a_trial_snapshot_it_succeeds_and_builds_nothing(tmp_path):
    path = tmp_path / "w.duckdb"
    build_warehouse(path)  # a live snapshot only
    dbt = FakeDbt()
    assert follow(path, dbt=dbt) == TrialSummary("no_snapshot")
    assert dbt.calls == []
    assert read(path, TRIAL_DAY_SQL).empty


def test_live_and_trial_do_not_touch_each_other(tmp_path):
    both, live_only = tmp_path / "both.duckdb", tmp_path / "live.duckdb"
    build_warehouse(both)
    build_warehouse(live_only)
    with duckdb.connect(str(both)) as con:
        store.write_snapshot(con, _snapshot(), "t-1", trial=True)
    senders = FakeSender(), FakeSender()
    follow(both, today=DAYS[25])  # before and after the live run
    run(both, sender=senders[0])
    follow(both)
    run(live_only, sender=senders[1])
    assert senders[0].calls == senders[1].calls
    for table in ("decisions", "positions"):
        sql = f"SELECT * FROM signals.{table} ORDER BY ALL"
        a, b = read(both, sql), read(live_only, sql)
        assert a.drop(columns="logged_at", errors="ignore").equals(
            b.drop(columns="logged_at", errors="ignore")
        )


def test_dbt_failure_raises_after_the_days_are_logged(wh):
    with pytest.raises(SignalsFailed, match="trial mart"):
        follow(wh, dbt=FakeDbt(ok=False))
    assert len(read(wh, TRIAL_DAY_SQL)) == 7
    assert follow(wh).status == "up_to_date"  # the next run only rebuilds


def test_trial_module_cannot_send():
    tree = ast.parse(Path(trial.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported |= {node.module or "", *(a.name for a in node.names)}
        elif isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
    banned = ("telegram", "requests", "build_digest", "send", "http")
    assert not [name for name in imported if any(b in name.lower() for b in banned)]


@pytest.mark.parametrize(
    ("summary", "line"),
    [
        (
            TrialSummary("logged", 1, 3, 12),
            "Trial: 1 day logged, 3 new entries, 12 open positions.",
        ),
        (
            TrialSummary("logged", 2, 1, 1),
            "Trial: 2 days logged, 1 new entry, 1 open position.",
        ),
        (
            TrialSummary("up_to_date", open_positions=12),
            "Trial: up to date, 12 open positions.",
        ),
        (
            TrialSummary("no_snapshot"),
            "Trial: no snapshot yet, starts after the next backtest.",
        ),
    ],
)
def test_summary_line(summary, line):
    assert summary_line(summary) == line


# --- the command --------------------------------------------------------------

runner = CliRunner()


@pytest.fixture
def dev_wh(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    path = config.warehouse_path()
    build_warehouse(path, snapshot=False)
    with duckdb.connect(str(path)) as con:
        store.write_snapshot(con, _snapshot(), "t-1", trial=True)
    monkeypatch.setattr(config, "last_evening_jakarta", lambda now=None: DAYS[-1])
    monkeypatch.setattr(trial, "build_with_packages", FakeDbt())
    return path


def test_cli_prints_counts_only_and_writes_the_summary(dev_wh, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = runner.invoke(cli.app, ["trial"])
    assert result.exit_code == 0, result.output
    line = "Trial: 7 days logged, 2 new entries, 1 open position."
    assert result.output.strip() == line
    assert summary.read_text().strip() == line


def test_cli_hides_the_text_of_unexpected_errors(dev_wh, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("AAAA at 1000, token super-secret")

    monkeypatch.setattr(cli, "run_trial", broken)
    result = runner.invoke(cli.app, ["trial"])
    assert result.exit_code == 1
    assert "ValueError" in result.output
    assert "AAAA" not in result.output and "secret" not in result.output


def test_cli_rejects_a_bad_target():
    assert runner.invoke(cli.app, ["trial", "--target", "x"]).exit_code != 0

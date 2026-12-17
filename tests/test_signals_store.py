"""Tests for the `signals` schema: snapshots, decisions, digests, positions."""

from datetime import date

import duckdb
import pandas as pd
import pytest
from test_backtest_store import make_baseline, make_gate, make_result

from idx_signal.backtest import store as backtest_store
from idx_signal.signals import store
from idx_signal.signals.snapshot import SNAPSHOT_COLUMNS

D = date(2026, 12, 7)


@pytest.fixture
def con():
    connection = duckdb.connect(":memory:")
    yield connection
    connection.close()


def snapshot(data_end=D, tickers=("AAAA",)):
    return pd.DataFrame(
        {
            "data_end": data_end,
            "strategy": "ma_cross",
            "params_key": "fast=20,slow=100",
            "params_json": '{"fast": 20, "slow": 100}',
            "ticker": list(tickers),
            "oos_trades": 20,
            "win_rate": 0.6,
            "mean_net": 0.05,
        },
        columns=SNAPSHOT_COLUMNS,
    )


def decisions(trading_date=date(2026, 12, 8)):
    return pd.DataFrame(
        {
            "trading_date": trading_date,
            "strategy": "ma_cross",
            "ticker": ["AAAA", "BBBB"],
            "kind": ["entry", "exit"],
            "snapshot_data_end": D,
        }
    )


def write(con, frame, run_id):
    """What the callers do: one transaction around write_snapshot."""
    con.execute("BEGIN TRANSACTION")
    ok = store.write_snapshot(con, frame, run_id)
    con.execute("COMMIT")
    return ok


def test_ensure_tables_is_idempotent_on_empty_db(con):
    store.ensure_tables(con)
    store.ensure_tables(con)
    for read in (store.read_snapshots, store.read_decisions, store.read_digests):
        assert read(con).empty
    assert list(store.read_snapshots(con).columns) == list(store.SNAPSHOTS)


def test_read_functions_create_missing_tables(con):
    assert store.read_digests(con).empty
    assert list(store.read_digests(con).columns) == list(store.DIGESTS)


def test_write_snapshot_stores_rows_with_run_id(con):
    assert write(con, snapshot(), "run-1") is True
    rows = store.read_snapshots(con)
    assert list(rows.ticker) == ["AAAA"]
    assert list(rows.run_id) == ["run-1"]
    assert rows.created_at.notna().all()


def test_write_snapshot_replaces_same_data_end_when_unused(con):
    write(con, snapshot(tickers=("AAAA", "BBBB")), "run-1")
    write(con, snapshot(tickers=("CCCC",)), "run-2")
    rows = store.read_snapshots(con)
    assert list(rows.ticker) == ["CCCC"]
    assert list(rows.run_id) == ["run-2"]


def test_write_snapshot_keeps_other_data_ends(con):
    write(con, snapshot(date(2026, 12, 4)), "run-0")
    write(con, snapshot(D), "run-1")
    assert len(store.read_snapshots(con)) == 2


def test_write_snapshot_refuses_when_digest_used_it(con):
    write(con, snapshot(), "run-1")
    store.record_digest(con, date(2026, 12, 8), decisions(), "text", 1, False)
    assert write(con, snapshot(tickers=("ZZZZ",)), "run-2") is False
    rows = store.read_snapshots(con)
    assert list(rows.ticker) == ["AAAA"]
    assert list(rows.run_id) == ["run-1"]


def test_write_snapshot_ignores_digest_not_after_data_end(con):
    write(con, snapshot(), "run-1")
    store.record_digest(con, D, decisions(D), "older text", 1, False)
    assert write(con, snapshot(), "run-2") is True


def test_write_snapshot_inside_open_transaction_rolls_back(con):
    con.execute("BEGIN TRANSACTION")
    store.write_snapshot(con, snapshot(), "run-1")
    con.execute("ROLLBACK")
    assert store.read_snapshots(con).empty


def test_record_digest_stores_digest_and_decisions(con):
    store.record_digest(con, date(2026, 12, 8), decisions(), "the text", 2, True)
    digest = store.read_digests(con).iloc[0]
    assert (digest.text, digest.message_count, bool(digest.late)) == (
        "the text",
        2,
        True,
    )
    assert digest.trading_date.date() == date(2026, 12, 8)
    assert len(store.read_decisions(con)) == 2
    assert store.read_decisions(con).logged_at.notna().all()


def test_record_digest_is_atomic(con):
    bad = decisions().drop(columns=["kind"])  # the decisions insert must fail
    with pytest.raises(duckdb.Error):
        store.record_digest(con, date(2026, 12, 8), bad, "text", 1, False)
    assert store.read_digests(con).empty
    assert store.read_decisions(con).empty


def test_write_positions_replaces_in_full(con):
    store.write_positions(
        con, pd.DataFrame({"ticker": ["AAAA", "BBBB"], "lots": [1, 2]})
    )
    store.write_positions(con, pd.DataFrame({"ticker": ["CCCC"], "lots": [3]}))
    rows = con.execute("SELECT ticker, lots FROM signals.positions").fetchall()
    assert rows == [("CCCC", 3)]


def test_write_results_before_commit_rolls_back_together(con):
    backtest_store.write_results(
        con,
        make_result("AAAA"),
        make_baseline(),
        make_gate(),
        git_commit="old",
        data_end=D,
    )

    def boom(connection, run_id):
        raise RuntimeError("snapshot failed")

    with pytest.raises(RuntimeError):
        backtest_store.write_results(
            con,
            make_result("ZZZZ"),
            make_baseline(),
            make_gate(),
            git_commit="new",
            data_end=D,
            before_commit=boom,
        )
    tickers = con.execute("SELECT ticker FROM backtest.trades").fetchall()
    assert tickers == [("AAAA",)]


def test_write_results_before_commit_receives_connection_and_run_id(con):
    seen = []
    run_id = backtest_store.write_results(
        con,
        make_result(),
        make_baseline(),
        make_gate(),
        git_commit="x",
        data_end=D,
        before_commit=lambda connection, rid: seen.append((connection, rid)),
    )
    assert seen == [(con, run_id)]


def test_write_snapshot_empty_frame_with_explicit_data_end_replaces(con):
    write(con, snapshot(), "run-1")
    con.execute("BEGIN TRANSACTION")
    store.write_snapshot(con, snapshot().iloc[0:0], "run-2", data_end=D)
    con.execute("COMMIT")
    assert store.read_snapshots(con).empty


def test_write_snapshot_empty_frame_without_data_end_is_an_error(con):
    with pytest.raises(ValueError):
        store.write_snapshot(con, snapshot().iloc[0:0], "run-1")


def test_write_positions_with_types_keeps_all_null_dates_as_dates(con):
    from idx_signal.signals.replay import POSITION_COLUMNS, POSITION_TYPES

    assert list(POSITION_TYPES) == POSITION_COLUMNS
    frame = pd.DataFrame([dict.fromkeys(POSITION_COLUMNS)], columns=POSITION_COLUMNS)
    frame["entry_date"] = float("nan")  # what pandas makes of an all-missing column
    store.write_positions(con, frame, POSITION_TYPES)
    types = dict(
        con.execute(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_schema = 'signals' AND table_name = 'positions'"
        ).fetchall()
    )
    assert types["entry_date"] == "DATE"
    assert types["shares"] == "BIGINT"


def test_write_snapshot_refuses_new_data_end_before_a_sent_digest(con):
    # No snapshot for 4 Dec exists yet, but the digest for 8 Dec was already
    # sent: a snapshot dated 4 Dec would claim days that digest covered.
    write(con, snapshot(), "run-1")
    store.record_digest(con, date(2026, 12, 8), decisions(), "text", 1, False)
    assert write(con, snapshot(date(2026, 12, 4)), "run-2") is False
    assert set(store.read_snapshots(con).data_end) == {pd.Timestamp(D)}
    assert list(store.read_snapshot_runs(con).run_id) == ["run-1"]
    # A later data_end is still fine.
    assert write(con, snapshot(date(2026, 12, 9)), "run-3") is True


def test_write_snapshot_records_the_run_even_when_empty(con):
    write(con, snapshot(tickers=("AAAA", "BBBB")), "run-1")
    con.execute("BEGIN TRANSACTION")
    later = date(2026, 12, 9)
    store.write_snapshot(con, snapshot(later).iloc[0:0], "run-2", data_end=later)
    con.execute("COMMIT")
    runs = store.read_snapshot_runs(con)
    assert list(runs.columns) == list(store.SNAPSHOT_RUNS)
    assert [d.date() for d in runs.data_end] == [D, later]
    assert list(runs.run_id) == ["run-1", "run-2"]
    assert list(runs.pairs) == [2, 0]


def test_write_snapshot_replaces_its_run_row(con):
    write(con, snapshot(tickers=("AAAA", "BBBB")), "run-1")
    write(con, snapshot(tickers=("CCCC",)), "run-2")
    runs = store.read_snapshot_runs(con)
    assert (list(runs.run_id), list(runs.pairs)) == (["run-2"], [1])


def test_read_snapshot_runs_falls_back_to_snapshot_rows(con):
    # Snapshots written before snapshot_runs existed: their data_ends still
    # count as runs.
    write(con, snapshot(tickers=("AAAA", "BBBB")), "run-1")
    con.execute(f"DELETE FROM {store.SCHEMA}.snapshot_runs")
    runs = store.read_snapshot_runs(con)
    assert [d.date() for d in runs.data_end] == [D]
    assert (list(runs.run_id), list(runs.pairs)) == (["run-1"], [2])


def test_read_snapshot_runs_on_empty_db_has_the_columns(con):
    runs = store.read_snapshot_runs(con)
    assert runs.empty and list(runs.columns) == list(store.SNAPSHOT_RUNS)


def test_clear_snapshots_only_before_the_first_digest(con):
    write(con, snapshot(date(2026, 12, 4)), "run-0")
    write(con, snapshot(D), "run-1")
    assert store.clear_snapshots(con) is True
    assert store.read_snapshots(con).empty and store.read_snapshot_runs(con).empty

    write(con, snapshot(D), "run-2")
    store.record_digest(con, date(2026, 12, 8), decisions(), "text", 1, False)
    assert store.clear_snapshots(con) is False  # a digest was built from it
    assert list(store.read_snapshot_runs(con).run_id) == ["run-2"]


# --- rules on trial: the same tables again, next to the live ones ----------------

NEXT = date(2026, 12, 8)
LIVE_TABLES = ("snapshots", "snapshot_runs", "decisions", "digests", "positions")


def dump(con, tables):
    return {
        t: con.execute(f"SELECT * FROM signals.{t} ORDER BY ALL").fetchall()
        for t in tables
    }


def position(ticker):
    return pd.DataFrame({"signal_id": [f"ma_cross|{ticker}|2026-12-08"]})


def test_trial_writes_never_touch_live_tables(con):
    write(con, snapshot(), "live-run")
    store.record_digest(con, NEXT, decisions(), "text", 1, False)
    store.write_positions(con, position("AAAA"))
    before = dump(con, LIVE_TABLES)

    assert store.write_snapshot(con, snapshot(tickers=("TTTT",)), "r", trial=True)
    store.record_trial_day(con, NEXT, decisions().assign(ticker="TTTT"))
    store.write_positions(con, position("TTTT"), trial=True)

    assert dump(con, LIVE_TABLES) == before
    assert store.read_snapshots(con, trial=True)["ticker"].tolist() == ["TTTT"]
    assert store.read_snapshot_runs(con, trial=True)["run_id"].tolist() == ["r"]
    assert set(store.read_decisions(con, trial=True)["ticker"]) == {"TTTT"}
    days = store.read_trial_days(con)
    assert [d.date() for d in days["trading_date"]] == [NEXT]
    assert days["logged_at"].notna().all()
    assert con.execute("SELECT signal_id FROM signals.trial_positions").fetchall() == [
        ("ma_cross|TTTT|2026-12-08",)
    ]


def test_live_writes_never_touch_trial_tables(con):
    store.write_snapshot(con, snapshot(tickers=("TTTT",)), "r", trial=True)
    store.record_trial_day(con, NEXT, decisions())
    tables = [t for t in store.TABLES if t.startswith("trial_")]
    assert len(tables) == 4
    before = dump(con, tables)
    write(con, snapshot(), "live-run")
    store.record_digest(con, NEXT, decisions(), "text", 1, False)
    assert dump(con, tables) == before


def test_trial_snapshot_is_refused_once_a_later_trial_day_is_logged(con):
    assert store.write_snapshot(con, snapshot(), "r1", trial=True)
    store.record_trial_day(con, NEXT, decisions())
    assert not store.write_snapshot(con, snapshot(tickers=("Z",)), "r2", trial=True)
    assert store.read_snapshots(con, trial=True)["run_id"].tolist() == ["r1"]


def test_a_sent_digest_does_not_refuse_the_trial_snapshot(con):
    store.record_digest(con, NEXT, decisions(), "text", 1, False)
    assert store.write_snapshot(con, snapshot(), "r", trial=True)
    # and the other way round: a logged trial day does not refuse a live one
    store.record_trial_day(con, date(2026, 12, 9), decisions())
    assert write(con, snapshot(NEXT), "live-run")


def test_record_trial_day_is_atomic(con):
    bad = decisions().drop(columns=["kind"])
    with pytest.raises(duckdb.Error):
        store.record_trial_day(con, NEXT, bad)
    assert store.read_trial_days(con).empty
    assert store.read_decisions(con, trial=True).empty

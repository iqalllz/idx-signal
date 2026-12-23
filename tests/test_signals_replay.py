"""Replay tests on tiny hand-made frames with a toy strategy.

The toy strategy reads adj_close only: an entry fires when adj_close rises
above `above`, an exit when it falls below `below`. Traded prices stay flat at
Rp1,000, so a test "draws" signals by spiking or dipping adj_close on the rows
it wants, without touching fills (the engine fills on open_traded).
"""

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.engine import simulate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.strategies import Strategy
from idx_signal.signals import replay as replay_module
from idx_signal.signals.digest import decisions_for_day
from idx_signal.signals.replay import POSITION_COLUMNS, replay

S1_PARAMS = {"above": 1050, "below": 950, "hold": 100}
S2_PARAMS = {"above": 1050, "below": 900, "hold": 100}  # stricter exit than S1


class Toy(Strategy):
    name = "toy"

    def signals(self, prices):
        close = prices["adj_close"]
        entries = (close > self.params["above"]).to_numpy(dtype=bool)
        exits = (close < self.params["below"]).to_numpy(dtype=bool)
        return entries, exits

    def time_stop(self):
        return self.params["hold"]


@pytest.fixture(autouse=True)
def toy_strategy(monkeypatch):
    monkeypatch.setitem(replay_module.STRATEGIES, "toy", Toy)


@pytest.fixture(scope="module")
def rules():
    return Rules.load()


def make_frame(n=30, *, entries=(), exits=(), **overrides):
    """Flat Rp1,000 stock on business days from 2 May 2024, deep liquidity.

    `entries` / `exits` are rows where adj_close spikes to 1,100 / dips to 920,
    which fires the toy strategy. Other overrides: column -> {row: value}.
    """
    dates = pd.bdate_range("2024-05-02", periods=n).date
    f = pd.DataFrame(
        {
            "date": dates,
            "open_traded": 1000.0,
            "close_traded": 1000.0,
            "adj_open": 1000.0,
            "adj_close": 1000.0,
            "volume": 1_000_000.0,
            "value_traded": 2e9,
            "has_trade": True,
            "split_factor_after": 1.0,
            "adv20": 2e9,  # Rp10m position = 0.5% of adv20 -> "deep"
        }
    )
    for row in entries:
        f.loc[row, "adj_close"] = 1100.0
    for row in exits:
        f.loc[row, "adj_close"] = 920.0
    for col, values in overrides.items():
        for row, v in values.items():
            f.loc[row, col] = v
    return f


DATES = make_frame().date.tolist()


def snap(data_end, params=S1_PARAMS, ticker="AAAA", strategy="toy"):
    """One snapshot row (one pair)."""
    return {
        "data_end": data_end,
        "run_id": f"run-{data_end}",
        "created_at": pd.Timestamp("2024-06-01"),
        "strategy": strategy,
        "params_key": ",".join(f"{k}={v}" for k, v in params.items()),
        "params_json": json.dumps(params),
        "ticker": ticker,
        "oos_trades": 12,
        "win_rate": 0.6,
        "mean_net": 0.02,
    }


def snapshots(*rows):
    return pd.DataFrame(list(rows))


def decisions(*rows):
    """rows: (trading_date, kind) for toy x AAAA."""
    return pd.DataFrame(
        [
            {
                "trading_date": d,
                "strategy": "toy",
                "ticker": "AAAA",
                "kind": kind,
                "snapshot_data_end": DATES[0],
                "logged_at": pd.Timestamp("2024-06-01"),
            }
            for d, kind in rows
        ],
        columns=[
            "trading_date",
            "strategy",
            "ticker",
            "kind",
            "snapshot_data_end",
            "logged_at",
        ],
    )


NO_DECISIONS = decisions()


def run(rules, frame, snaps, *, decs=NO_DECISIONS, digested=(), delisted=()):
    return replay(
        {"AAAA": frame},
        snaps,
        decs,
        set(digested),
        set(delisted),
        rules,
        frame.date.iloc[-1],
    )


def test_entries_only_inside_snapshot_window(rules):
    # Spikes on rows 3, 5 and 8; the snapshot's data ends on row 5 (that close
    # was already in its backtest), so only the row-8 signal is the
    # snapshot's (no newer snapshot: no upper bound).
    frame = make_frame(entries=[3, 5, 8])
    out = run(rules, frame, snapshots(snap(DATES[5])))
    assert out.signal_date.tolist() == [DATES[8]]
    (row,) = out.itertuples()
    assert row.signal_id == f"toy|AAAA|{DATES[8]:%Y-%m-%d}"
    assert row.status == "open" and row.entry_date == DATES[9]
    assert (row.oos_trades, row.win_rate, row.mean_net) == (12, 0.6, 0.02)
    assert json.loads(row.params_json) == S1_PARAMS  # for the digest's exit rule


def test_signal_day_uses_snapshot_with_data_end_strictly_before(rules):
    # S2's data ends on row 10. A signal ON row 10 was decided with S1 (S2 did
    # not exist yet at that close); a signal on row 14 belongs to S2.
    frame = make_frame(entries=[10, 14], exits=[11])
    out = run(rules, frame, snapshots(snap(DATES[2]), snap(DATES[10], S2_PARAMS)))
    assert out.signal_date.tolist() == [DATES[10], DATES[14]]
    assert out.snapshot_data_end.tolist() == [DATES[2], DATES[10]]
    assert out.params_key.tolist() == [
        "above=1050,below=950,hold=100",
        "above=1050,below=900,hold=100",
    ]
    assert out.status.tolist() == ["closed", "open"]


def test_position_from_s1_exits_under_s1_rule_after_s2_changes_params(rules):
    # Entry on row 4 under S1. S2 (row 8) has a stricter exit (below 900), so
    # the dip to 920 on row 12 would not exit under S2 - but the position is
    # S1's and exits under S1's rule: sell at row 13's open.
    frame = make_frame(entries=[4], exits=[12])
    out = run(rules, frame, snapshots(snap(DATES[2]), snap(DATES[8], S2_PARAMS)))
    (row,) = out.itertuples()
    assert row.status == "closed" and row.exit_reason == "signal"
    assert (row.exit_signal_date, row.exit_date) == (DATES[12], DATES[13])
    assert row.snapshot_data_end == DATES[2]


def test_pair_dropped_by_s2_still_exits(rules):
    # S2 holds only another stock: AAAA gets no new entries after row 8 (the
    # row-15 spike is ignored), but its open position still exits.
    frame = make_frame(entries=[4, 15], exits=[12])
    snaps = snapshots(snap(DATES[2]), snap(DATES[8], ticker="BBBB"))
    out = run(rules, frame, snaps)
    (row,) = out.itertuples()
    assert row.signal_date == DATES[4]
    assert row.status == "closed" and row.exit_date == DATES[13]


def test_pair_missing_from_middle_snapshot(rules):
    # AAAA is in S1 (row 2) and S3 (row 16) but not S2 (row 8). S1's position
    # (signal row 4) exits inside the gap (dip row 12, sold row 13). Spikes on
    # rows 10, 14 and 16 fall in (S2, S3]: no entries. Row 18 is S3's.
    frame = make_frame(entries=[4, 10, 14, 16, 18], exits=[12])
    snaps = snapshots(
        snap(DATES[2]), snap(DATES[8], ticker="BBBB"), snap(DATES[16], S2_PARAMS)
    )
    out = run(rules, frame, snaps)
    assert out.signal_date.tolist() == [DATES[4], DATES[18]]
    assert out.snapshot_data_end.tolist() == [DATES[2], DATES[16]]
    first, second = out.itertuples()
    assert first.status == "closed" and first.exit_date == DATES[13]
    assert second.status == "open" and second.entry_date == DATES[19]


def test_no_overlapping_positions_across_snapshots(rules):
    # S1's position: signal row 4, exit signal row 14, sold at row 15's open.
    # S2 (from row 8) signals on rows 10 and 15: row 10 is masked (S1 still
    # holds), row 15 is allowed (decided on the exit row's close, like the
    # engine itself does) and buys at row 16.
    frame = make_frame(entries=[4, 10, 15], exits=[14])
    snaps = snapshots(snap(DATES[2]), snap(DATES[8], S2_PARAMS))
    out = run(rules, frame, snaps)
    assert out.signal_date.tolist() == [DATES[4], DATES[15]]
    assert out.entry_date.tolist() == [DATES[5], DATES[16]]
    assert out.status.tolist() == ["closed", "open"]

    # Without the exit, S1's position stays open and blocks every S2 entry.
    out = run(rules, make_frame(entries=[4, 10, 15]), snaps)
    assert out.signal_date.tolist() == [DATES[4]]
    assert out.status.tolist() == ["open"]


def test_estimate_failure_is_not_sent_and_never_fills(rules):
    # Row 6: estimate at the close (1,000): 10,000 shares = Rp10m, over 5% of
    # adv20 Rp199.9m (Rp9.995m) -> not sent. The next open (760) would pass:
    # 131 lots x 760 = Rp9.956m. Prove the engine alone would fill it...
    frame = make_frame(entries=[6], adv20={6: 199.9e6}, open_traded={7: 760.0})
    signal = np.zeros(len(frame), dtype=bool)
    signal[6] = True
    trades, _ = simulate(frame, signal, np.zeros(len(frame), bool), rules)
    assert len(trades) == 1
    # ...but replay never hands it to the engine.
    out = run(rules, frame, snapshots(snap(DATES[2])))
    (row,) = out.itertuples()
    assert row.status == "not_filled"
    assert row.not_filled_reason == "liquidity_estimate"
    assert pd.isna(row.entry_date) and pd.isna(row.shares)
    assert row.est_adv_share == pytest.approx(1e7 / 199.9e6)
    assert row.liquidity_label is None


def test_estimate_failure_while_holding_gets_no_row(rules):
    # Row 8 fails the estimate, but a position (signal row 4) is held, so the
    # engine would ignore that signal anyway: no row, as for any held signal.
    frame = make_frame(entries=[4, 8], adv20={8: 1e8})
    out = run(rules, frame, snapshots(snap(DATES[2])))
    assert out.signal_date.tolist() == [DATES[4]]


def test_zero_lots_estimate(rules):
    # One lot at a Rp200,000 close costs Rp20m, over the Rp10m position.
    frame = make_frame(entries=[6], close_traded={6: 200_000.0})
    out = run(rules, frame, snapshots(snap(DATES[2])))
    (row,) = out.itertuples()
    assert (row.status, row.not_filled_reason) == ("not_filled", "zero_lots_estimate")
    assert np.isnan(row.est_adv_share) and row.liquidity_label is None


def test_sent_entry_that_fails_at_real_open_is_not_filled_liquidity(rules):
    # Estimate at the 960 close: 104 lots = Rp9.984m <= Rp9.995m cap -> sent,
    # label "thin" (4.99% of adv20). The real open is 1,000: 100 lots = Rp10m,
    # over the cap -> the engine skips it for liquidity.
    frame = make_frame(
        entries=[6],
        adv20={6: 199.9e6},
        close_traded={6: 960.0},
        open_traded={7: 1000.0},
    )
    out = run(rules, frame, snapshots(snap(DATES[2])))
    (row,) = out.itertuples()
    assert (row.status, row.not_filled_reason) == ("not_filled", "liquidity")
    assert row.est_adv_share == pytest.approx(10_400 * 960 / 199.9e6)
    assert row.liquidity_label == "thin"


def test_statuses_signalled_and_exit_signalled(rules):
    # Row 4 enters; the last row's dip decides an exit that fills tomorrow.
    # A second stock signals on the last row: its buy is tomorrow's open.
    frame = make_frame(entries=[4], exits=[29])
    other = make_frame(entries=[29])
    snaps = snapshots(snap(DATES[2]), snap(DATES[2], ticker="BBBB"))
    out = replay(
        {"AAAA": frame, "BBBB": other},
        snaps,
        NO_DECISIONS,
        set(),
        set(),
        rules,
        DATES[29],
    )
    assert out.ticker.tolist() == ["AAAA", "BBBB"]
    a, b = out.itertuples()
    assert a.status == "exit_signalled" and a.exit_signal_date == DATES[29]
    assert pd.isna(a.exit_date) and a.liquidity_label == "deep"
    assert b.status == "signalled" and pd.isna(b.not_filled_reason)
    assert pd.isna(b.entry_date)


def test_replay_is_deterministic(rules):
    frame = make_frame(entries=[4, 10, 15, 20], exits=[7, 12, 25])
    snaps = snapshots(snap(DATES[2]), snap(DATES[8], S2_PARAMS))
    pd.testing.assert_frame_equal(run(rules, frame, snaps), run(rules, frame, snaps))


def test_sent_digest_stays_true(rules):
    # Replay as of row 12, log what those digests said, then replay as of row
    # 17 with rows 3-12 digested: every earlier signal is still there (and the
    # row-13 exit, decided after the cut, frees the stock for row 15's entry).
    frame = make_frame(entries=[4, 10, 15], exits=[7, 13])
    snaps = snapshots(snap(DATES[2]))
    before = run(rules, frame.iloc[:13], snaps)
    logged = [(d, "entry") for d in before.signal_date]
    logged += [(d, "exit") for d in before.exit_signal_date.dropna()]
    after = run(
        rules,
        frame.iloc[:18],
        snaps,
        decs=decisions(*logged),
        digested=DATES[3:13],
    )
    assert len(before) == 2
    assert set(before.signal_id) <= set(after.signal_id)
    assert len(after) == 3


def test_logged_decisions_survive_changed_adjusted_prices(rules):
    # Day 6 was digested with an entry; afterwards Yahoo rewrote adj_close so
    # the indicator no longer fires there. The sent entry stays.
    frame = make_frame()  # no spikes anywhere
    out = run(
        rules,
        frame,
        snapshots(snap(DATES[2])),
        decs=decisions((DATES[6], "entry")),
        digested=DATES[3:10],
    )
    (row,) = out.itertuples()
    assert row.signal_date == DATES[6] and row.status == "open"


def test_logged_exit_on_digested_day_closes_the_position(rules):
    frame = make_frame(entries=[4])  # no dip: the indicator never exits
    out = run(
        rules,
        frame,
        snapshots(snap(DATES[2])),
        decs=decisions((DATES[4], "entry"), (DATES[8], "exit")),
        digested=DATES[3:10],
    )
    (row,) = out.itertuples()
    assert row.status == "closed" and row.exit_signal_date == DATES[8]


def test_logged_entry_skips_the_estimate(rules):
    # Day 6 was digested with a logged entry. Today's data says the estimate
    # at the close fails (Rp10m > 5% of adv20 Rp199.9m), but the entry was
    # sent, so the engine decides it: the 760 open fills (131 lots, Rp9.956m).
    # The estimate failed, so there is no liquidity label.
    frame = make_frame(entries=[6], adv20={6: 199.9e6}, open_traded={7: 760.0})
    out = run(
        rules,
        frame,
        snapshots(snap(DATES[2])),
        decs=decisions((DATES[6], "entry")),
        digested=DATES[3:10],
    )
    (row,) = out.itertuples()
    assert row.status == "open" and pd.isna(row.not_filled_reason)
    assert (row.entry_date, row.entry_price, row.shares) == (DATES[7], 760.0, 13_100)
    assert row.liquidity_label is None


def test_unlogged_digested_day_has_no_entry(rules):
    # The indicator fires on row 6, but the digest for that day did not send
    # an entry (none was logged), so there is none.
    frame = make_frame(entries=[6])
    out = run(rules, frame, snapshots(snap(DATES[2])), digested=DATES[3:10])
    assert out.empty


def test_suspended_stays_open_delisted_forced(rules):
    # Entry row 4 (buy row 5); the stock stops trading after row 9 while the
    # market goes on. Suspended: still open. Delisted: forced exit at row 9.
    frame = make_frame(entries=[4], has_trade={r: False for r in range(10, 30)})
    (row,) = run(rules, frame, snapshots(snap(DATES[2]))).itertuples()
    assert row.status == "open" and pd.isna(row.exit_date)
    (row,) = run(
        rules, frame, snapshots(snap(DATES[2])), delisted={"AAAA"}
    ).itertuples()
    assert row.status == "closed" and row.exit_reason == "forced_exit"
    assert row.exit_date == DATES[9]

    # After a forced exit the stock never trades again: a newer snapshot's
    # signal (row 15, no trade that day) gets no row at all.
    frame = make_frame(entries=[4, 15], has_trade={r: False for r in range(10, 30)})
    snaps = snapshots(snap(DATES[2]), snap(DATES[12], S2_PARAMS))
    out = run(rules, frame, snaps, delisted={"AAAA"})
    assert out.signal_date.tolist() == [DATES[4]]


def test_ticker_missing_from_prices_is_skipped(rules):
    frame = make_frame(entries=[6])
    snaps = snapshots(snap(DATES[2]), snap(DATES[2], ticker="ZZZZ"))
    out = run(rules, frame, snaps)
    assert out.ticker.tolist() == ["AAAA"]


def test_empty_snapshots_gives_empty_frame_with_columns(rules):
    out = run(rules, make_frame(), pd.DataFrame(columns=list(snap(DATES[2]))))
    assert out.empty and list(out.columns) == POSITION_COLUMNS
    assert POSITION_COLUMNS[:2] == ["signal_id", "strategy"]
    assert isinstance(DATES[0], date)


def digest_every_day(rules, frame, snaps, first_row, last_row):
    """Replay as of each row in turn and log what that day's digest announces,
    the way the evening run does. Returns {row: positions} and the log."""
    log = NO_DECISIONS
    digested: set[date] = set()
    seen = {}
    for i in range(first_row, last_row + 1):
        out = run(rules, frame.iloc[: i + 1], snaps, decs=log, digested=digested)
        announced = decisions_for_day(out, DATES[i])
        if not announced.empty:  # concat with an empty frame warns in pandas
            announced = announced.assign(logged_at=pd.Timestamp("2024-06-01"))
            log = pd.concat([log, announced], ignore_index=True)
        digested.add(DATES[i])
        seen[i] = out
    return seen, log


def test_time_stop_exit_keeps_its_label_after_its_digest(rules):
    # Hold 3: entry signal row 5, bought row 6, time stop decided on row 8's
    # close, sold at row 9's open. Row 8's digest announces the exit, but a
    # time stop is not frozen in the log: the engine re-derives it from row
    # counts, so later replays still call it a time stop (once, it came back
    # as "signal" because the logged exit flag fired first).
    frame = make_frame(entries=[5])
    snaps = snapshots(snap(DATES[2], {"above": 1050, "below": 950, "hold": 3}))
    seen, log = digest_every_day(rules, frame, snaps, 3, 13)

    (pending,) = seen[8].itertuples()
    assert pending.status == "exit_signalled" and pending.exit_reason == "time_stop"
    assert (log["kind"] == "exit").sum() == 0
    (closed,) = seen[13].itertuples()
    assert closed.status == "closed" and closed.exit_reason == "time_stop"
    assert (closed.exit_signal_date, closed.exit_date) == (DATES[8], DATES[9])


def test_rule_exit_is_logged_and_frozen(rules):
    # The same position with a rule exit on row 8 instead: logged as an exit,
    # and still closed on row 9 after the dip is rewritten away.
    frame = make_frame(entries=[5], exits=[8])
    snaps = snapshots(snap(DATES[2]))
    seen, log = digest_every_day(rules, frame, snaps, 3, 13)

    (pending,) = seen[8].itertuples()
    assert pending.status == "exit_signalled" and pending.exit_reason == "signal"
    assert log.loc[log["kind"] == "exit", "trading_date"].tolist() == [DATES[8]]
    rewritten = make_frame(entries=[5])  # no dip any more
    out = run(rules, rewritten, snaps, decs=log, digested=DATES[3:14])
    (closed,) = out.itertuples()
    assert closed.status == "closed" and closed.exit_reason == "signal"
    assert closed.exit_date == DATES[9]


def test_empty_newer_snapshot_ends_the_older_window(rules):
    # S2 (row 8) qualified no pair at all, so it has no rows; only its run
    # says it exists. AAAA gets no entries after row 8 (row 15 is ignored),
    # but the position S1 opened (signal row 4) still exits on row 13.
    frame = make_frame(entries=[4, 15], exits=[12])
    out = replay(
        {"AAAA": frame},
        snapshots(snap(DATES[2])),
        NO_DECISIONS,
        set(),
        set(),
        rules,
        frame.date.iloc[-1],
        snapshot_ends=[DATES[2], DATES[8]],
    )
    (row,) = out.itertuples()
    assert row.signal_date == DATES[4]
    assert row.status == "closed" and row.exit_date == DATES[13]

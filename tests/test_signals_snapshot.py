"""Tests for building the snapshot of qualified strategy x stock pairs."""

import json
from datetime import date

import pandas as pd

from idx_signal.backtest.walkforward import qualify
from idx_signal.signals.snapshot import (
    SNAPSHOT_COLUMNS,
    build_snapshot,
    build_trial_snapshot,
)

DATA_END = date(2026, 12, 7)
LIVE_KEY = "fast=20,slow=100"


def trades_for(strategy, ticker, nets, *, reason="signal_exit"):
    """One out-of-sample trade per net return (only the columns that matter)."""
    return pd.DataFrame(
        {
            "strategy": strategy,
            "fold": "2025",
            "params_key": "fast=5,slow=20",
            "ticker": ticker,
            "exit_reason": reason,
            "net_return": nets,
        }
    )


def fold_params(**live_keys):
    """`live_keys` maps strategy -> live params_key (None = nothing eligible)."""
    rows = [
        {"strategy": s, "fold": "live", "params_key": k} for s, k in live_keys.items()
    ]
    # A tuned test fold must never be mistaken for the live one.
    rows.append(
        {"strategy": "ma_cross", "fold": "2025", "params_key": "fast=5,slow=20"}
    )
    return pd.DataFrame(rows)


def companies(**flags):
    """`flags` maps ticker -> (board, is_delisted)."""
    return pd.DataFrame(
        [
            {"ticker": t, "board": board, "is_delisted": gone}
            for t, (board, gone) in flags.items()
        ]
    )


GOOD = [0.1] * 12 + [-0.02] * 8  # 20 trades, win rate 0.6, positive mean
LISTED = ("Utama", False)


def test_snapshot_keeps_only_qualified_live_pairs():
    trades = pd.concat(
        [
            trades_for("ma_cross", "AAAA", GOOD),
            trades_for("ma_cross", "BBBB", GOOD[:10]),  # < 15 trades
            # Pair is positive and long enough, but the strategy pools negative.
            trades_for("donchian", "AAAA", [0.01] * 15),
            trades_for("donchian", "CCCC", [-0.5] * 40),
        ]
    )
    snap = build_snapshot(
        trades,
        fold_params(ma_cross=LIVE_KEY, donchian="entry=20,exit=10"),
        companies(AAAA=LISTED, BBBB=LISTED, CCCC=LISTED),
        DATA_END,
    )
    assert list(snap.columns) == SNAPSHOT_COLUMNS
    assert set(zip(snap.strategy, snap.ticker, strict=True)) == {("ma_cross", "AAAA")}
    assert snap.params_key.iloc[0] == LIVE_KEY
    assert json.loads(snap.params_json.iloc[0]) == {"fast": 20, "slow": 100}
    assert snap.data_end.iloc[0] == DATA_END


def test_snapshot_skips_strategy_without_live_params():
    snap = build_snapshot(
        trades_for("ma_cross", "AAAA", GOOD),
        fold_params(ma_cross=None),
        companies(AAAA=LISTED),
        DATA_END,
    )
    assert snap.empty
    assert list(snap.columns) == SNAPSHOT_COLUMNS


def test_snapshot_excludes_delisted_and_special_monitoring():
    trades = pd.concat(
        [trades_for("ma_cross", t, GOOD) for t in ("AAAA", "DEAD", "PKHS", "NEWC")]
    )
    snap = build_snapshot(
        trades,
        fold_params(ma_cross=LIVE_KEY),
        companies(
            AAAA=LISTED,
            DEAD=("Utama", True),
            PKHS=("Pemantauan Khusus", False),
            NEWC=("Akselerasi", False),
        ),
        DATA_END,
    )
    assert sorted(snap.ticker) == ["AAAA", "NEWC"]


def test_snapshot_track_record_matches_qualify():
    trades = trades_for("ma_cross", "AAAA", GOOD)
    snap = build_snapshot(
        trades, fold_params(ma_cross=LIVE_KEY), companies(AAAA=LISTED), DATA_END
    )
    pair = qualify(trades).iloc[0]
    assert snap.oos_trades.iloc[0] == pair["trades"] == 20
    assert snap.mean_net.iloc[0] == pair["mean_net"]
    assert snap.win_rate.iloc[0] == 0.6  # 12 of 20, worked out by hand


def test_open_at_end_trades_not_counted_in_win_rate():
    trades = pd.concat(
        [
            trades_for("ma_cross", "AAAA", GOOD),
            trades_for("ma_cross", "AAAA", [0.5] * 5, reason="open_at_end"),
        ]
    )
    snap = build_snapshot(
        trades, fold_params(ma_cross=LIVE_KEY), companies(AAAA=LISTED), DATA_END
    )
    assert snap.oos_trades.iloc[0] == 20
    assert snap.win_rate.iloc[0] == 0.6


def test_rules_on_trial_never_enter_the_live_snapshot():
    old = trades_for("volume_spike", "AAAA", GOOD)
    both = pd.concat([old, trades_for("volume_spike_calm", "AAAA", GOOD)])
    live = fold_params(volume_spike="x=2,h=20", volume_spike_calm="x=2,h=20")
    with_trial = build_snapshot(both, live, companies(AAAA=LISTED), DATA_END)
    without = build_snapshot(old, live, companies(AAAA=LISTED), DATA_END)
    pd.testing.assert_frame_equal(with_trial, without)
    assert with_trial["strategy"].tolist() == ["volume_spike"]


RSI_KEY = "n=14,lower=20,exit=50"


def gate(**passes):
    """`passes` maps strategy -> whether the whole rule passed the gate."""
    return pd.DataFrame(
        [
            {
                "strategy": s,
                "passes": ok,
                "trades": 674,
                "win_rate": 0.6,
                "mean_net": 0.057,
            }
            for s, ok in passes.items()
        ]
    )


def traded(frame, *without_prices):
    """Add dim_company's has_prices flag."""
    return frame.assign(has_prices=~frame["ticker"].isin(without_prices))


def test_trial_snapshot_has_every_tradable_stock_of_passing_rules_only():
    snap = build_trial_snapshot(
        gate(rsi_weak_market=True, volume_spike=False),
        fold_params(rsi_weak_market=RSI_KEY, volume_spike="x=2,h=20"),
        traded(
            companies(
                AAAA=LISTED,
                NEWC=("Akselerasi", False),
                PKHS=("Pemantauan Khusus", False),
                DEAD=("Utama", True),
                NOPX=LISTED,
            ),
            "NOPX",
        ),
        DATA_END,
    )
    assert list(snap.columns) == SNAPSHOT_COLUMNS
    assert list(zip(snap.strategy, snap.ticker, strict=True)) == [
        ("rsi_weak_market", "AAAA"),
        ("rsi_weak_market", "NEWC"),
    ]
    row = snap.iloc[0]
    # The whole rule's record: most stocks have only one or two trades.
    assert (row.oos_trades, row.win_rate, row.mean_net) == (674, 0.6, 0.057)
    assert row.params_key == RSI_KEY
    assert json.loads(row.params_json) == {"n": 14, "lower": 20, "exit": 50}
    assert row.data_end == DATA_END


def test_an_old_rule_that_passes_is_tracked_too():
    snap = build_trial_snapshot(
        gate(ma_cross=True, rsi_weak_market=True),
        fold_params(ma_cross=LIVE_KEY, rsi_weak_market=RSI_KEY),
        traded(companies(AAAA=LISTED)),
        DATA_END,
    )
    assert snap["strategy"].tolist() == ["ma_cross", "rsi_weak_market"]


def test_trial_snapshot_leaves_out_a_rule_without_live_parameters():
    snap = build_trial_snapshot(
        gate(ma_cross=True, rsi_weak_market=True),
        fold_params(ma_cross=None, rsi_weak_market=RSI_KEY),
        traded(companies(AAAA=LISTED)),
        DATA_END,
    )
    assert snap["strategy"].tolist() == ["rsi_weak_market"]


def test_no_passing_rule_gives_an_empty_trial_snapshot_with_columns():
    snap = build_trial_snapshot(
        gate(ma_cross=False),
        fold_params(ma_cross=LIVE_KEY),
        traded(companies(AAAA=LISTED)),
        DATA_END,
    )
    assert snap.empty
    assert list(snap.columns) == SNAPSHOT_COLUMNS

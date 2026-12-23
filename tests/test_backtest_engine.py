"""Engine tests on tiny hand-made frames; expected numbers are worked out inline."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from idx_signal.backtest.engine import SkipCounts, SkipEvent, simulate, size_position
from idx_signal.backtest.rules import Rules

# Rules in force in May 2024: buy fee 0.15%, sell fee 0.25%, ARA/ARB +/-25%
# (band Rp200-5,000), so with prev close 1,000: ARA 1,250 and ARB 750.
BUY, SELL = 0.9985, 0.9975


@pytest.fixture(scope="module")
def rules():
    return Rules.load()


def make_frame(n=30, **overrides):
    """Flat Rp1,000 stock on consecutive business days from 2 May 2024.

    Each override is a column name -> either a full list or {row: value}.
    adj_* default to the traded prices so a test only states what differs.
    """
    dates = pd.bdate_range("2024-05-02", periods=n).date
    f = pd.DataFrame(
        {
            "date": dates,
            "trading_day_index": range(n),
            "open_traded": 1000.0,
            "close_traded": 1000.0,
            "volume": 1_000_000.0,
            "value_traded": 1e9,
            "has_trade": True,
            "adv20": 1e9,
            "split_factor_after": 1.0,
        }
    )
    for col in ("open", "close"):
        f[f"adj_{col}"] = f[f"{col}_traded"]
    for col, val in overrides.items():
        if isinstance(val, dict):
            for row, v in val.items():
                f[col] = f[col].astype(float) if col != "has_trade" else f[col]
                f.loc[row, col] = v
        else:
            f[col] = val
    return f


def signals(n, *rows):
    a = np.zeros(n, dtype=bool)
    a[list(rows)] = True
    return a


def test_entry_at_next_open_and_fees(rules):
    # Signal on row 2 -> buy at row 3 open (1,000). Exit signal on row 5 -> sell
    # at row 6 open (1,100). 10,000,000 / 1,000 = 10,000 shares = 100 lots.
    f = make_frame(open_traded={6: 1100.0}, adj_open={6: 1100.0})
    trades, skips = simulate(f, signals(30, 2), signals(30, 5), rules)
    (t,) = trades
    assert (t.entry_idx, t.exit_idx) == (3, 6)
    assert (t.entry_signal_date, t.entry_date) == (f.date[2], f.date[3])
    assert (t.exit_signal_date, t.exit_date) == (f.date[5], f.date[6])
    assert (t.entry_price, t.exit_price, t.shares) == (1000.0, 1100.0, 10_000)
    assert t.exit_reason == "signal" and t.holding_days == 3
    assert t.gross_return == pytest.approx(0.10)
    # 0.9985 * 0.9975 * 1.1 - 1 = 0.0956...
    assert t.net_return == pytest.approx(BUY * SELL * 1.1 - 1)
    assert skips == SkipCounts()


def test_lot_rounding(rules):
    # 10,000,000 / 3,370 = 2,967.4 shares -> 29 lots = 2,900 shares.
    f = make_frame(open_traded=3370.0, close_traded=3370.0, adv20=1e10)
    (t,), _ = simulate(f, signals(30, 2), signals(30, 5), rules)
    assert t.shares == 2_900
    # At Rp120,000 one lot costs 12,000,000 > 10,000,000 -> zero lots, no trade.
    g = make_frame(open_traded=120_000.0, close_traded=120_000.0, adv20=1e12)
    trades, skips = simulate(g, signals(30, 2), signals(30, 5), rules)
    assert trades == [] and skips.zero_lots == 1


def test_buy_at_ara_not_filled(rules):
    # Prev close 1,000 -> ARA 1,250. Opening at ARA means no sellers: dropped.
    f = make_frame(open_traded={3: 1250.0})
    trades, skips = simulate(f, signals(30, 2), signals(30, 10), rules)
    assert trades == [] and skips.ara_no_fill == 1
    # One tick below ARA still fills.
    g = make_frame(open_traded={3: 1245.0})
    trades, skips = simulate(g, signals(30, 2), signals(30, 10), rules)
    assert len(trades) == 1 and skips.ara_no_fill == 0


def test_sell_at_arb_retried_next_day(rules):
    # Exit signal row 5 -> sell attempt row 6, prev close 1,000 -> ARB 750.
    # Row 6 opens at 750 (locked down): no buyers, retry. Row 7 opens 800, ARB is
    # now 0.75 * close[6]; close[6] = 750 -> 562.5 -> 565, so 800 sells.
    f = make_frame(
        open_traded={6: 750.0, 7: 800.0},
        close_traded={6: 750.0},
        adj_open={6: 750.0, 7: 800.0},
        adj_close={6: 750.0},
    )
    (t,), _ = simulate(f, signals(30, 2), signals(30, 5), rules)
    assert t.exit_idx == 7 and t.exit_price == 800.0 and t.exit_reason == "signal"
    assert t.exit_signal_date == f.date[5]
    assert t.net_return == pytest.approx(BUY * SELL * 0.8 - 1)


def test_liquidity_skip_uses_adv_up_to_signal_day(rules):
    # Planned value 10,000,000 vs 5% of adv20 at the signal row.
    # adv20 = 100M -> cap 5M -> skip.  adv20 = 200M -> cap 10M -> allowed (equal).
    f = make_frame(adv20={2: 100e6, 3: 1e12})  # row 3 (later) must not rescue it
    trades, skips = simulate(f, signals(30, 2), signals(30, 10), rules)
    assert trades == [] and skips.liquidity == 1
    g = make_frame(adv20={2: 200e6})
    trades, skips = simulate(g, signals(30, 2), signals(30, 10), rules)
    assert len(trades) == 1 and skips.liquidity == 0
    # Fewer than 20 rows of history -> adv20 NaN -> counted as a liquidity skip.
    h = make_frame(adv20={2: np.nan})
    trades, skips = simulate(h, signals(30, 2), signals(30, 10), rules)
    assert trades == [] and skips.liquidity == 1


def test_time_stop_after_20_trading_days(rules):
    # Entry at row 3; held 20 rows -> sell at row 23's open (1,200).
    f = make_frame(open_traded={23: 1200.0}, adj_open={23: 1200.0})
    (t,), _ = simulate(f, signals(30, 2), signals(30), rules)
    assert (t.entry_idx, t.exit_idx, t.holding_days) == (3, 23, 20)
    assert t.exit_reason == "time_stop" and t.exit_price == 1200.0
    # A strategy's own time stop is honoured.
    (u,), _ = simulate(f, signals(30, 2), signals(30), rules, time_stop=5)
    assert u.exit_idx == 8 and u.exit_reason == "time_stop"


def test_one_position_at_a_time(rules):
    # Signals on rows 2, 4, 6 while holding (exit signal row 8 -> sell row 9).
    # Only the first is taken; a signal on row 9 (decided after the sell) is taken.
    f = make_frame()
    trades, _ = simulate(f, signals(30, 2, 4, 6, 9), signals(30, 8, 12), rules)
    assert [(t.entry_idx, t.exit_idx) for t in trades] == [(3, 9), (10, 13)]


def test_no_trade_day_buy_dropped_sell_waits(rules):
    # Buy: fill row 3 has no trade -> dropped and counted.
    f = make_frame(has_trade={3: False}, open_traded={3: np.nan})
    trades, skips = simulate(f, signals(30, 2), signals(30, 10), rules)
    assert trades == [] and skips.no_trade_day == 1
    # Sell: exit signal row 5, rows 6 and 7 do not trade -> sells at row 8's open.
    g = make_frame(
        has_trade={6: False, 7: False},
        open_traded={6: np.nan, 7: np.nan},
        close_traded={6: np.nan, 7: np.nan},
    )
    (t,), skips = simulate(g, signals(30, 2), signals(30, 5), rules)
    assert t.exit_idx == 8 and t.exit_reason == "signal" and skips.no_trade_day == 0


def test_split_during_hold_not_a_loss(rules):
    # 1:2 split on row 8: traded price 1,000 -> 500, adjusted history is halved
    # so adj prices stay flat at 500 -> real move is +10% on row 10.
    adj = [500.0] * 30
    adj[10] = 550.0
    f = make_frame(
        open_traded=[1000.0] * 8 + [500.0] * 22,
        close_traded=[1000.0] * 8 + [500.0] * 22,
        adj_open=adj,
        adj_close=adj,
    )
    f.loc[10, "open_traded"] = 550.0
    # Shares from the traded price: 10,000,000 / 1,000 = 10,000 shares.
    (t,), _ = simulate(f, signals(30, 2), signals(30, 9), rules)
    assert t.shares == 10_000 and t.exit_idx == 10
    assert t.gross_return == pytest.approx(0.10)  # not -45%
    assert t.net_return == pytest.approx(BUY * SELL * 1.1 - 1)


def test_delisted_mid_hold_forced_exit(rules):
    # Rows 0..10 trade; rows 11+ never trade again. Entry row 3, no exit signal.
    # Close at the last traded close (row 10: 1,050), flagged forced_exit.
    nt = {r: False for r in range(11, 30)}
    nan = {r: np.nan for r in range(11, 30)}
    f = make_frame(
        has_trade=nt,
        open_traded=nan,
        close_traded={**nan, 10: 1050.0},
        adj_close={10: 1050.0},
    )
    (t,), _ = simulate(f, signals(30, 2), signals(30), rules)
    assert t.exit_reason == "forced_exit" and t.exit_idx == 10
    assert t.exit_price == 1050.0 and t.holding_days == 7
    assert t.net_return == pytest.approx(BUY * SELL * 1.05 - 1)


def test_open_at_end_flag(rules):
    # Entry fills on row 3. The frame has only 12 rows, so the time stop (row
    # 23) is never reached and no exit signal fires: the position is still open
    # when the data ends and is closed at the last row's close.
    f = make_frame(n=12, close_traded={11: 1020.0}, adj_close={11: 1020.0})
    (t,), _ = simulate(f, signals(12, 2), signals(12), rules)
    assert t.exit_reason == "open_at_end" and t.exit_idx == 11
    assert t.exit_price == 1020.0
    assert t.net_return == pytest.approx(BUY * SELL * 1.02 - 1)


def test_end_idx_closes_with_given_reason(rules):
    f = make_frame(close_traded={8: 1040.0}, adj_close={8: 1040.0})
    (t,), _ = simulate(
        f, signals(30, 2), signals(30, 15), rules, end_idx=8, end_reason="fold_end"
    )
    assert t.exit_reason == "fold_end" and t.exit_idx == 8 and t.exit_price == 1040.0
    # A signal on the last allowed row cannot fill (row 9 is out of bounds).
    trades, skips = simulate(f, signals(30, 8), signals(30), rules, end_idx=8)
    assert trades == [] and skips == SkipCounts()


def test_skipcounts_add():
    a = SkipCounts(ara_no_fill=1, liquidity=2)
    b = SkipCounts(liquidity=1, zero_lots=3, no_trade_day=4)
    assert a + b == SkipCounts(1, 3, 3, 4)


def test_trade_dates_are_dates(rules):
    f = make_frame()
    (t,), _ = simulate(f, signals(30, 2), signals(30, 5), rules)
    assert isinstance(t.entry_date, date)


def test_buy_at_ara_when_limit_is_rounded_down(rules):
    # Prev close 1,003 -> raw limit 1,253.75 -> rounded DOWN to 1,250.
    # Opening at 1,250 is the limit (no fill); 1,245 is below it (fills).
    base = {"close_traded": {2: 1003.0}, "adj_close": {2: 1003.0}}
    f = make_frame(open_traded={3: 1250.0}, **base)
    trades, skips = simulate(f, signals(30, 2), signals(30, 10), rules)
    assert trades == [] and skips.ara_no_fill == 1
    g = make_frame(open_traded={3: 1245.0}, **base)
    trades, skips = simulate(g, signals(30, 2), signals(30, 10), rules)
    assert len(trades) == 1 and skips.ara_no_fill == 0


def test_exit_signal_beats_time_stop_on_same_row(rules):
    # time_stop=5: entry row 3 -> time stop sells at row 8. An exit signal on
    # row 7 also sells at row 8. The documented precedence: reason "signal".
    f = make_frame()
    (t,), _ = simulate(f, signals(30, 2), signals(30, 7), rules, time_stop=5)
    assert t.exit_idx == 8 and t.exit_reason == "signal"
    assert t.exit_signal_date == f.date[7]


def test_no_reference_close_buy_dropped(rules):
    # Rows 0 and 1 never traded, so the fill row (1) has no earlier close to
    # compute ARA from: dropped and counted as a no-trade day, no crash.
    f = make_frame(
        has_trade={0: False},
        open_traded={0: np.nan},
        close_traded={0: np.nan},
    )
    trades, skips = simulate(f, signals(30, 0), signals(30, 10), rules)
    assert trades == [] and skips.no_trade_day == 1


def delisted_frame():
    """Frame that simply ends at row 10 (as load_prices returns delisted stocks)."""
    return make_frame(n=11, close_traded={10: 1050.0}, adj_close={10: 1050.0})


def test_frame_ends_before_data_end_is_forced_exit(rules):
    f = delisted_frame()
    later = f.date[10] + timedelta(days=30)
    (t,), _ = simulate(f, signals(11, 2), signals(11), rules, data_end=later)
    assert t.exit_reason == "forced_exit" and t.exit_idx == 10
    assert t.exit_price == 1050.0
    assert t.net_return == pytest.approx(BUY * SELL * 1.05 - 1)


def test_frame_ends_at_data_end_is_open_at_end(rules):
    f = delisted_frame()
    (t,), _ = simulate(f, signals(11, 2), signals(11), rules, data_end=f.date[10])
    assert t.exit_reason == "open_at_end"


def test_fold_end_inside_frame_for_delisted_stock_is_forced_exit(rules):
    # Fold boundary at row 8, but the stock's last traded row is 10 < data_end?
    # Not "never trades again" after row 8 (rows 9, 10 trade), so fold_end.
    f = delisted_frame()
    later = f.date[10] + timedelta(days=30)
    (t,), _ = simulate(
        f,
        signals(11, 2),
        signals(11),
        rules,
        end_idx=8,
        end_reason="fold_end",
        data_end=later,
    )
    assert t.exit_reason == "fold_end"
    # Rows 9+ never trade: the stock is gone after the boundary -> forced_exit.
    g = make_frame(n=11, has_trade={r: False for r in (9, 10)})
    (u,), _ = simulate(
        g,
        signals(11, 2),
        signals(11),
        rules,
        end_idx=9,
        end_reason="fold_end",
        data_end=later,
    )
    assert u.exit_reason == "forced_exit" and u.exit_idx == 8


# --- Live tracking additions (phase 5a) ---------------------------------------


def test_size_position_matches_engine_rules():
    assert size_position(1000.0, 1e12) == (10_000, None)
    assert size_position(200_000.0, 1e12) == (0, "zero_lots")
    assert size_position(1000.0, 1e8) == (0, "liquidity")  # 10M > 5% of 100M
    assert size_position(1000.0, float("nan")) == (0, "liquidity")


def test_skip_events_agree_with_skip_counts(rules):
    # Signal rows: 2 (fill row 3 opens at ARA 1,250), 6 (fill row 7 has no
    # trade), 10 (adv20 at the signal row too small), 14 (clean fill).
    f = make_frame(
        open_traded={3: 1250.0, 7: np.nan},
        has_trade={7: False},
        adv20={10: 100e6},
    )
    events = []
    trades, skips = simulate(
        f, signals(30, 2, 6, 10, 14), signals(30), rules, events=events
    )
    assert events == [
        SkipEvent(f.date[2], "ara_no_fill"),
        SkipEvent(f.date[6], "no_trade_day"),
        SkipEvent(f.date[10], "liquidity"),
    ]
    assert skips == SkipCounts(ara_no_fill=1, liquidity=1, zero_lots=0, no_trade_day=1)
    assert len(trades) == 1 and trades[0].entry_idx == 15


def test_zero_lots_event(rules):
    g = make_frame(open_traded=120_000.0, close_traded=120_000.0, adv20=1e12)
    events = []
    simulate(g, signals(30, 2), signals(30), rules, events=events)
    assert events == [SkipEvent(g.date[2], "zero_lots")]


def test_entry_on_last_row_is_pending_event(rules):
    f = make_frame(n=12)
    events = []
    trades, skips = simulate(
        f, signals(12, 11), signals(12), rules, live=True, events=events
    )
    assert events == [SkipEvent(f.date[11], "pending")]
    assert trades == [] and skips == SkipCounts()  # pending is not a skip count


def test_live_mode_leaves_position_open(rules):
    # Entry fills row 3; 12 rows, no exit signal, time stop (row 23) not reached.
    f = make_frame(n=12)
    (t,), _ = simulate(f, signals(12, 2), signals(12), rules, live=True)
    assert t.exit_reason == "open" and t.exit_signal_date is None
    assert t.exit_date is None and t.exit_price is None and t.exit_idx is None
    assert t.net_return is None and t.gross_return is None
    assert t.entry_idx == 3 and t.entry_price == 1000.0 and t.shares == 10_000


def test_live_mode_exit_decided_on_last_row_is_pending(rules):
    f = make_frame(n=12)
    (t,), _ = simulate(f, signals(12, 2), signals(12, 11), rules, live=True)
    assert t.exit_reason == "exit_pending" and t.exit_signal_date == f.date[11]
    assert t.exit_date is None and t.net_return is None


def test_live_mode_time_stop_decided_on_last_row_is_pending(rules):
    # Entry row 3, time stop 20: the sell fills at row 23, decided on row 22.
    f = make_frame(n=23)
    (t,), _ = simulate(f, signals(23, 2), signals(23), rules, live=True)
    assert t.exit_reason == "exit_pending" and t.exit_signal_date == f.date[22]


def test_live_mode_suspended_stock_stays_open(rules):
    # Exit decided on row 5; rows 6-11 do not trade, so the sell cannot fill.
    gap = {r: False for r in range(6, 12)}
    nan = {r: np.nan for r in range(6, 12)}
    f = make_frame(n=12, has_trade=gap, open_traded=nan, close_traded=nan)
    (t,), _ = simulate(
        f, signals(12, 2), signals(12, 5), rules, live=True, data_end=f.date[11]
    )
    assert t.exit_reason == "exit_pending" and t.exit_signal_date == f.date[5]
    assert t.exit_date is None
    # Without an exit signal the position is simply still open.
    (u,), _ = simulate(
        f, signals(12, 2), signals(12), rules, live=True, data_end=f.date[11]
    )
    assert u.exit_reason == "open" and u.net_return is None


def test_live_mode_delisted_stock_is_forced_exit(rules):
    f = delisted_frame()
    later = f.date[10] + timedelta(days=30)
    (t,), _ = simulate(
        f, signals(11, 2), signals(11), rules, live=True, delisted=True, data_end=later
    )
    assert t.exit_reason == "forced_exit" and t.exit_idx == 10
    assert t.net_return == pytest.approx(BUY * SELL * 1.05 - 1)
    # delisted=True forces the exit even if data_end is not given.
    (u,), _ = simulate(f, signals(11, 2), signals(11), rules, live=True, delisted=True)
    assert u.exit_reason == "forced_exit"


def test_live_mode_pending_exit_says_why(rules):
    # An exit_pending trade carries the reason it will be sold for, so the
    # signal replay can tell a rule exit (frozen in the log) from a time stop.
    f = make_frame(n=23)
    (t,), _ = simulate(f, signals(23, 2), signals(23), rules, live=True)
    assert t.exit_reason == "exit_pending" and t.pending_reason == "time_stop"
    (u,), _ = simulate(f.iloc[:12], signals(12, 2), signals(12, 11), rules, live=True)
    assert u.exit_reason == "exit_pending" and u.pending_reason == "signal"
    # Open and finished trades have none.
    (v,), _ = simulate(f.iloc[:12], signals(12, 2), signals(12), rules, live=True)
    assert v.exit_reason == "open" and v.pending_reason is None
    (w,), _ = simulate(f, signals(23, 2), signals(23, 5), rules)
    assert w.exit_reason == "signal" and w.pending_reason is None


def split_frame(ratio, day, **overrides):
    """A flat stock that splits on row `day`: one old share becomes `ratio` new ones."""
    after = 1000.0 / ratio
    rows = range(30)
    return make_frame(
        open_traded=[1000.0 if r < day else after for r in rows],
        close_traded=[1000.0 if r < day else after for r in rows],
        split_factor_after=[ratio if r < day else 1.0 for r in rows],
        adj_open=after,
        adj_close=after,
        **overrides,
    )


def test_sell_on_a_split_day_is_not_locked_at_the_lower_limit(rules):
    # 1:5 split on row 8: Rp1,000 becomes Rp200, and nothing was lost. Against the
    # old Rp1,000 the open looks far below the lower limit; against Rp200 it is flat.
    f = split_frame(5.0, 8)
    ((t,), _) = simulate(f, signals(30, 2), signals(30, 7), rules)
    assert (t.exit_idx, t.exit_price) == (8, 200.0)
    assert t.gross_return == pytest.approx(0.0)


def test_buy_on_a_reverse_split_day_is_not_locked_at_the_upper_limit(rules):
    # 5 old shares become 1: Rp1,000 becomes Rp5,000, which is not a jump.
    f = split_frame(0.2, 8)
    ((t,), skips) = simulate(f, signals(30, 7), signals(30, 12), rules)
    assert (t.entry_idx, t.entry_price) == (8, 5000.0)
    assert skips == SkipCounts()


def test_a_real_lock_on_a_split_day_still_holds(rules):
    # Reference Rp500 after a 1:2 split: the lower limit is 375 and it opens there.
    f = split_frame(2.0, 8)
    f.loc[8, "open_traded"] = 375.0
    ((t,), _) = simulate(f, signals(30, 2), signals(30, 7), rules)
    assert t.exit_idx == 9


def test_split_while_suspended_uses_the_new_share_price(rules):
    # No trades on rows 6 to 8, the split on row 8, the first trade on row 9.
    f = split_frame(5.0, 8, has_trade={6: False, 7: False, 8: False})
    f.loc[6:8, "close_traded"] = np.nan
    ((t,), _) = simulate(f, signals(30, 2), signals(30, 5), rules)
    assert (t.exit_idx, t.exit_price) == (9, 200.0)

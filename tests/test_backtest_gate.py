"""Tests for the rule gate: hand-made trades that fail one condition each."""

from datetime import date, timedelta

import pandas as pd
import pytest

from idx_signal.backtest.gate import GATE_COLUMNS, day_mean, rule_gate
from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.strategies.base import Strategy


class Toy(Strategy):
    name = "toy"


class ToyOnTrial(Toy):
    on_trial = True


TOY = {"toy": Toy}


def trades(year_nets: dict[int, list[float]], strategy="toy") -> pd.DataFrame:
    """Closed trades, one per signal day; `year_nets` maps fold year -> returns."""
    rows = [
        {
            "strategy": strategy,
            "fold": str(year),
            "entry_signal_date": date(year, 1, 1) + timedelta(days=i),
            "exit_reason": "time_stop",
            "net_return": net,
        }
        for year, nets in year_nets.items()
        for i, net in enumerate(nets)
    ]
    return pd.DataFrame(rows)


def luck(mean: float, day_mean: float, strategy="toy") -> pd.DataFrame:
    """20 random repeats; only the best one reaches `mean` and `day_mean`."""
    return pd.DataFrame(
        {
            "strategy": strategy,
            "repeat": range(20),
            "pairs_qualified": 0,
            "mean_net": [mean] + [mean - 0.5] * 19,
            "day_mean_net": [day_mean] + [day_mean - 0.5] * 19,
        }
    )


NO_LUCK = luck(0.0, 0.0)
GOOD = {y: [0.02] * 40 for y in (2023, 2024, 2025, 2026)}
BAD_YEAR = [-0.01] * 40


def gate_row(frame, baseline=NO_LUCK):
    out = rule_gate(frame, baseline, TOY)
    assert list(out.columns) == GATE_COLUMNS and len(out) == 1
    return out.iloc[0]


def reason(frame, baseline=NO_LUCK):
    row = gate_row(frame, baseline)
    return [bool(row.passes), row.fail_reason]


def test_good_rule_passes_with_its_numbers():
    row = gate_row(trades(GOOD), luck(0.01, 0.005))
    assert row.passes and row.fail_reason is None
    assert (row.trades, row.signal_days) == (160, 160)
    assert (row.years_judged, row.years_positive) == (4, 4)
    assert row.win_rate == 1.0
    assert row.mean_net == pytest.approx(0.02)
    assert row.day_mean_net == pytest.approx(0.02)
    assert row.random_high_mean_net == pytest.approx(0.01)
    assert row.random_high_day_mean_net == pytest.approx(0.005)
    assert row.busiest_days_share == pytest.approx(10 / 160)
    assert not row.on_trial


def test_three_good_years_of_four_are_enough_and_two_are_not():
    assert reason(trades(GOOD | {2026: BAD_YEAR})) == [True, None]
    assert reason(trades(GOOD | {2025: BAD_YEAR, 2026: BAD_YEAR})) == [
        False,
        "made money in 2 of 4 years, needs 3",
    ]


def test_year_with_29_trades_does_not_count():
    few = GOOD | {2025: [0.02] * 29, 2026: BAD_YEAR}
    assert reason(trades(few)) == [False, "made money in 2 of 3 years, needs 3"]
    enough = GOOD | {2025: [0.02] * 30, 2026: BAD_YEAR}
    assert reason(trades(enough)) == [True, None]


def test_fewer_than_three_judged_years_cannot_pass():
    assert reason(trades({2025: [0.02] * 40, 2026: [0.02] * 40})) == [
        False,
        "only 2 test years have 30 trades, needs 3",
    ]


def test_only_the_last_four_test_years_count():
    old = {y: [0.05] * 40 for y in (2021, 2022)}
    recent = {
        2023: [0.02] * 40,
        2024: [0.02] * 40,
        2025: BAD_YEAR,
        2026: BAD_YEAR,
    }
    row = gate_row(trades(old | recent))
    assert row.fail_reason == "made money in 2 of 4 years, needs 3"
    assert row.trades == 240  # the overall numbers still cover every year


def test_an_idle_year_is_not_replaced_by_an_older_one():
    # Another rule traded in 2026, so 2023..2026 are the last four test years.
    idle = trades({y: [0.02] * 40 for y in (2022, 2023, 2024)})
    other = trades({y: [0.02] * 40 for y in range(2022, 2027)}, strategy="other")
    out = rule_gate(
        pd.concat([idle, other]), NO_LUCK, {"toy": Toy, "other": Toy}
    ).set_index("strategy")
    assert out.loc["toy", "fail_reason"] == "only 2 test years have 30 trades, needs 3"


def busy_days():
    """Each year: 60 trades of +5% on one day, then 30 single days of -1%."""
    frames = []
    for year in GOOD:
        one_day = trades({year: [0.05] * 60}).assign(
            entry_signal_date=date(year, 12, 1)
        )
        frames += [one_day, trades({year: [-0.01] * 30})]
    return pd.concat(frames)


def test_one_busy_day_lifts_the_mean_but_not_the_day_mean():
    row = gate_row(busy_days())
    assert row.mean_net == pytest.approx(0.03)
    assert row.day_mean_net == pytest.approx((0.05 - 30 * 0.01) / 31)
    assert (row.years_judged, row.years_positive) == (4, 0)
    assert not row.passes


def test_day_mean_weighs_every_signal_day_the_same():
    frame = pd.DataFrame(
        {
            "entry_signal_date": [date(2025, 1, 2)] * 3 + [date(2025, 1, 3)],
            "net_return": [0.3, 0.3, 0.3, -0.1],
        }
    )
    assert day_mean(frame) == pytest.approx(0.1)
    assert pd.isna(day_mean(frame.iloc[:0]))


def test_overall_loss_fails_even_with_three_good_years():
    assert reason(trades(GOOD | {2026: [-0.9] * 40})) == [
        False,
        "average trade or average day not above zero",
    ]


@pytest.mark.parametrize("baseline", [luck(0.03, 0.0), luck(0.0, 0.03)])
def test_must_beat_the_best_random_repeat_on_both_measures(baseline):
    assert reason(trades(GOOD), baseline) == [False, "not better than random dates"]


def test_without_random_repeats_nothing_passes():
    assert reason(trades(GOOD), NO_LUCK.iloc[:0]) == [
        False,
        "not better than random dates",
    ]


def test_open_trades_are_ignored_and_a_rule_without_trades_gets_a_row():
    row = gate_row(trades(GOOD).assign(exit_reason="open_at_end"))
    assert (row.trades, row.signal_days) == (0, 0)
    assert pd.isna(row.mean_net)
    assert not row.passes
    assert row.fail_reason == "only 0 test years have 30 trades, needs 3"


def test_every_registered_rule_gets_a_row_and_says_whether_it_is_on_trial():
    out = rule_gate(trades(GOOD, "ma_cross"), luck(0.0, 0.0, "ma_cross"))
    assert out["strategy"].tolist() == list(STRATEGIES)
    flags = dict(zip(out["strategy"], out["on_trial"], strict=True))
    assert flags == {name: cls.on_trial for name, cls in STRATEGIES.items()}
    assert out.loc[out["passes"], "strategy"].tolist() == ["ma_cross"]

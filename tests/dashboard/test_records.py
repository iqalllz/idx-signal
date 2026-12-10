import pytest

import records


def test_record_of_a_list_of_returns():
    record = records.summarise([0.60, -0.10, -0.05, -0.02, 0.07])
    assert record.trades == 5
    assert record.won == 2
    assert record.typical == pytest.approx(-0.02)  # the median
    assert record.average == pytest.approx(0.10)
    assert record.worst == pytest.approx(-0.10)
    # Four trades left: (-0.10 - 0.05 - 0.02 + 0.07) / 4
    assert record.without_best == pytest.approx(-0.025)
    assert record.rests_on_one_trade


def test_a_zero_return_is_not_a_win():
    assert records.summarise([0.0, 0.01]).won == 1


def test_a_losing_record_does_not_rest_on_one_trade():
    # Its average is below zero anyway, so "one trade carries it" is not the point.
    assert not records.summarise([-0.10, -0.05, 0.01]).rests_on_one_trade


def test_missing_returns_are_left_out():
    assert records.summarise([0.1, None, float("nan")]).trades == 1


def test_one_trade_has_nothing_without_its_best():
    record = records.summarise([0.1])
    assert record.without_best is None
    assert not record.rests_on_one_trade


def test_no_trades_is_no_record():
    assert records.summarise([]) is None


@pytest.mark.parametrize(
    "passed, low, high, verdict",
    [
        (206, 140, 185, "above"),
        (5, 4, 7, "inside"),
        (7, 4, 7, "inside"),  # the edge still happened by luck
        (3, 4, 7, "below"),
        (0, 0, 0, "none"),
        (0, 2, 5, "none"),
        (5, None, None, "unknown"),
    ],
)
def test_luck_verdict(passed, low, high, verdict):
    assert records.luck_verdict(passed, low, high) == verdict

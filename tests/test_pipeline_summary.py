"""The daily run's summary text (no Dagster run, no warehouse)."""

from datetime import date

from idx_signal.pipeline import render_summary
from idx_signal.prices import UpdateResult


def test_summary_says_which_day_is_not_in_yet():
    update = UpdateResult(
        no_new_data=True, waiting_day=date(2026, 12, 21), waiting_stocks=831
    )
    text = render_summary(update, None)
    assert "2026-12-21" in text and "831 stocks" in text
    assert "already loaded" not in text


def test_summary_lists_a_waiting_day_after_a_load():
    update = UpdateResult(
        no_new_data=False,
        latest_day=date(2026, 12, 18),
        waiting_day=date(2026, 12, 21),
        waiting_stocks=831,
    )
    text = render_summary(update, "dbt build succeeded")
    assert "Latest trading day: 2026-12-18" in text
    assert "2026-12-21" in text and "831 stocks" in text


def test_summary_without_new_data_or_waiting_is_unchanged():
    text = render_summary(UpdateResult(no_new_data=True), None)
    assert "every trading day is already loaded" in text


def test_summary_says_stock_for_one():
    update = UpdateResult(
        no_new_data=True, waiting_day=date(2026, 12, 21), waiting_stocks=1
    )
    assert "1 stock has no closing price" in render_summary(update, None)

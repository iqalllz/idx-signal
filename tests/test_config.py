"""Tests for the clock helper that decides which evening a run covers."""

from datetime import UTC, date, datetime

import pytest

from idx_signal import config


@pytest.mark.parametrize(
    ("now_utc", "evening"),
    [
        # On time: 18:17 in Jakarta on the 8th.
        (datetime(2026, 12, 8, 11, 17, tzinfo=UTC), date(2026, 12, 8)),
        # 17:00 in Jakarta exactly: end-of-day data can exist from here on.
        (datetime(2026, 12, 8, 10, 0, tzinfo=UTC), date(2026, 12, 8)),
        (datetime(2026, 12, 8, 9, 59, tzinfo=UTC), date(2026, 12, 7)),
        # The real late run: 05:11 in Jakarta on the 9th is still the 8th's run.
        (datetime(2026, 12, 8, 22, 11, tzinfo=UTC), date(2026, 12, 8)),
        # Later still, with the market open again on the 9th.
        (datetime(2026, 12, 9, 4, 0, tzinfo=UTC), date(2026, 12, 8)),
    ],
)
def test_last_evening_jakarta(now_utc, evening):
    assert config.last_evening_jakarta(now_utc) == evening

from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import pytest

import charts
import drawings

PRICES = pd.DataFrame(
    {
        "date": [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)],
        "open_traded": [100.0, None, 105.0],
        "high_traded": [110.0, None, 120.0],
        "low_traded": [95.0, None, 100.0],
        "close_traded": [105.0, None, 118.0],
        "volume": [1000, 0, 4000],
        "has_trade": [True, False, True],
    }
)

# One winner and one loser, both inside PRICES' dates.
TRADES = pd.DataFrame(
    {
        "strategy": ["donchian", "donchian"],
        "entry_date": [date(2026, 12, 1), date(2026, 12, 1)],
        "entry_price": [100.0, 110.0],
        "exit_date": [date(2026, 12, 3), date(2026, 12, 3)],
        "exit_price": [110.0, 98.0],
        "net_return": [0.10, -0.02],
    }
)

# One open live position: bought, not sold.
OPEN_SIGNAL = pd.DataFrame(
    {
        "strategy": ["donchian"],
        "status": ["open"],
        "signal_date": [date(2026, 12, 1)],
        "entry_date": [date(2026, 12, 2)],
        "entry_price": [100.0],
        "exit_date": [None],
        "exit_price": [None],
        "net_return": [None],
    }
)
NONE = pd.DataFrame()


def long_prices(days=900) -> pd.DataFrame:
    """Daily bars that drift from 1000 down to 100, ending on 3 Dec 2026."""
    end = date(2026, 12, 3)
    close = [1000 - 900 * i / (days - 1) for i in range(days)]
    return pd.DataFrame(
        {
            "date": [end - timedelta(days=days - 1 - i) for i in range(days)],
            "open_traded": close,
            "high_traded": close,
            "low_traded": close,
            "close_traded": close,
            "volume": 1000,
            "has_trade": True,
        }
    )


def named(fig) -> dict:
    return {t.name: t for t in fig.data}


def test_short_ranges_are_candles_and_long_ones_a_line():
    prices = long_prices()
    for months in (3, 6):
        fig = charts.price_chart(prices, NONE, NONE, months)
        assert isinstance(named(fig)["Price"], go.Candlestick)
    # A year of candles is thinner than a phone's pixels.
    for months in (12, None):
        price = named(charts.price_chart(prices, NONE, NONE, months))["Price"]
        assert isinstance(price, go.Scatter) and price.mode == "lines"


def test_only_the_chosen_months_are_drawn_so_the_axis_fits_them():
    fig = charts.price_chart(long_prices(), NONE, NONE, 3)
    days = named(fig)["Price"].x
    assert min(days) >= date(2026, 9, 3) and max(days) == date(2026, 12, 3)
    assert (
        len(named(charts.price_chart(long_prices(), NONE, NONE, None))["Price"].x)
        == 900
    )


def test_days_without_a_trade_are_left_out():
    fig = charts.price_chart(PRICES, NONE, NONE, 3)
    assert len(named(fig)["Price"].x) == len(named(fig)["Volume"].x) == 2


def test_volume_has_its_own_panel_and_marks_the_signal_day():
    fig = charts.price_chart(PRICES, NONE, OPEN_SIGNAL, 3)
    volume = named(fig)["Volume"]
    assert list(volume.y) == [1000, 4000]
    assert volume.yaxis != named(fig)["Price"].yaxis  # never two scales in one panel
    assert list(volume.marker.color) == [drawings.ACCENT, drawings.NEUTRAL]


def test_a_trade_is_a_line_from_entry_to_exit():
    fig = charts.price_chart(PRICES, TRADES, NONE, 3)
    won = named(fig)["Past trade, won"]
    # None ends each line, so one trace can hold many separate trades.
    assert list(won.x) == [date(2026, 12, 1), date(2026, 12, 3), None]
    assert list(won.y) == [100.0, 110.0, None]
    assert won.line.color == drawings.WIN
    assert named(fig)["Past trade, lost"].line.color == drawings.LOSS
    assert "+10.0%" in won.text[0] and "2026-12-01" in won.text[0]


def test_trades_outside_the_range_are_left_out():
    old = TRADES.assign(entry_date=date(2020, 1, 1), exit_date=date(2020, 2, 1))
    assert set(named(charts.price_chart(PRICES, old, NONE, 3))) == {"Price", "Volume"}


def test_an_open_backtest_trade_is_left_out():
    still_open = TRADES.iloc[:1].assign(exit_date=None, exit_price=None)
    fig = charts.price_chart(PRICES, still_open, NONE, 3)
    assert set(named(fig)) == {"Price", "Volume"}


def test_a_held_live_position_runs_to_the_last_close():
    live = named(charts.price_chart(PRICES, NONE, OPEN_SIGNAL, 3))["Live trade"]
    assert list(live.x) == [date(2026, 12, 2), date(2026, 12, 3), None]
    assert list(live.y) == [100.0, 118.0, None]
    assert live.line.color == drawings.ACCENT
    assert "still held" in live.text[0]


def test_a_signal_not_bought_yet_draws_no_trade():
    waiting = OPEN_SIGNAL.assign(status="signalled", entry_date=None, entry_price=None)
    assert "Live trade" not in named(charts.price_chart(PRICES, NONE, waiting, 3))


@pytest.mark.parametrize("prices", [PRICES.iloc[0:0], PRICES.drop(columns="has_trade")])
def test_no_prices_give_an_empty_figure(prices):
    assert len(charts.price_chart(prices, TRADES, OPEN_SIGNAL, 3).data) == 0


def test_a_stock_that_stopped_trading_shows_its_last_months():
    # "3 months" counts back from the last traded day, not from today.
    old = long_prices().assign(
        date=lambda f: [d - timedelta(days=700) for d in f["date"]]
    )
    assert len(named(charts.price_chart(old, NONE, NONE, 3))["Price"].x) > 80


def test_the_chart_lets_the_page_scroll():
    # On a phone a chart that pans on touch traps the finger.
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, 3)
    assert fig.layout.dragmode is False
    assert fig.layout.xaxis.fixedrange and fig.layout.yaxis.fixedrange
    assert fig.layout.showlegend is False
    assert charts.CHART_CONFIG == {"displayModeBar": False, "scrollZoom": False}


# --- the balance of a portfolio -------------------------------------------------


def test_balance_chart_shows_the_line_the_band_and_the_index():
    daily = pd.DataFrame(
        {
            "date": [date(2026, 12, 3), date(2026, 12, 4)],
            "best": [100e6, 96e6],
            "random_p5": [90e6, 57e6],
            "random_p95": [110e6, 98e6],
            "ihsg": [99e6, 69e6],
        }
    )
    figure = charts.balance_chart(daily)
    named = {t.name: t for t in figure.data if t.showlegend is not False}
    assert list(named) == ["9 of 10 random runs", "IHSG", "Best record first"]
    assert list(named["Best record first"].y) == [100, 96]  # million rupiah
    assert list(named["IHSG"].y) == [99, 69]
    assert named["IHSG"].line.dash == "dash"
    # The band is filled from its upper edge down to the lower one, drawn before it.
    lower = figure.data[0]
    assert list(lower.y) == [90, 57]
    assert list(named["9 of 10 random runs"].y) == [110, 98]
    assert named["9 of 10 random runs"].fill == "tonexty"


def test_balance_chart_without_days_is_empty():
    assert not charts.balance_chart(pd.DataFrame()).data

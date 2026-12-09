from datetime import date

import pandas as pd
import plotly.graph_objects as go

import charts

PRICES = pd.DataFrame(
    {
        "date": [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)],
        "open_traded": [100.0, None, 105.0],
        "high_traded": [110.0, None, 120.0],
        "low_traded": [95.0, None, 100.0],
        "close_traded": [105.0, None, 118.0],
        "has_trade": [True, False, True],
    }
)

# One winner and one loser; both closed, so each has an entry and an exit.
TRADES = pd.DataFrame(
    {
        "strategy": ["ma_cross", "donchian"],
        "params_key": ["p1", "p2"],
        "fold": ["2025", "2025"],
        "entry_date": [date(2025, 3, 3), date(2025, 1, 6)],
        "entry_price": [100.0, 100.0],
        "exit_date": [date(2025, 3, 10), date(2025, 1, 13)],
        "exit_price": [110.0, 98.0],
        "exit_reason": ["signal", "time_stop"],
        "net_return": [0.10, -0.02],
    }
)

# One open live position: an entry marker, no exit marker.
OPEN_SIGNAL = pd.DataFrame(
    {
        "strategy": ["ma_cross"],
        "status": ["open"],
        "signal_date": [date(2026, 11, 19)],
        "entry_date": [date(2026, 11, 20)],
        "entry_price": [100.0],
        "exit_date": [None],
        "exit_price": [None],
        "net_return": [None],
    }
)


def marker_traces(fig):
    return [t for t in fig.data if isinstance(t, go.Scatter)]


def test_trace_types_and_counts():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, None)
    assert isinstance(fig.data[0], go.Candlestick)
    # candles + backtest entry win/loss + exit win/loss + live entry (open)
    assert len(fig.data) == 6
    by_name = {t.name: t for t in marker_traces(fig)}
    assert by_name["Backtest entry (win)"].marker.symbol == "triangle-up"
    assert by_name["Backtest exit (loss)"].marker.symbol == "triangle-down"
    assert by_name["Live entry (open)"].marker.symbol == "triangle-up"
    assert not any(n.startswith("Live exit") for n in by_name)
    # No legend on a phone: live markers differ by a dark outline instead
    # (the page's caption says so).
    assert by_name["Backtest entry (win)"].marker.line.color == charts.BACKTEST_OUTLINE
    assert by_name["Live entry (open)"].marker.line.color == charts.LIVE_OUTLINE
    assert charts.BACKTEST_OUTLINE != charts.LIVE_OUTLINE


def test_candles_skip_days_without_trade():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, None)
    assert len(fig.data[0].x) == 2


def test_marker_colours_win_loss_open():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, None)
    by_name = {t.name: t for t in marker_traces(fig)}
    assert by_name["Backtest entry (win)"].marker.color == charts.WIN
    assert by_name["Backtest entry (loss)"].marker.color == charts.LOSS
    assert by_name["Live entry (open)"].marker.color == charts.OPEN
    assert charts.LOSS == "#d62728"


def test_closed_live_signal_gets_both_markers_and_signalled_none():
    live = pd.DataFrame(
        {
            "strategy": ["ma_cross"] * 3,
            "status": ["closed", "signalled", "not_filled"],
            "signal_date": [date(2026, 10, 1), date(2026, 12, 3), date(2026, 12, 2)],
            "entry_date": [date(2026, 10, 2), None, None],
            "entry_price": [100.0, None, None],
            "exit_date": [date(2026, 10, 9), None, None],
            "exit_price": [95.0, None, None],
            "net_return": [-0.06, None, None],
        }
    )
    fig = charts.price_chart(PRICES, TRADES.iloc[0:0], live, None)
    by_name = {t.name: t for t in marker_traces(fig)}
    assert set(by_name) == {"Live entry (loss)", "Live exit (loss)"}
    assert len(by_name["Live exit (loss)"].x) == 1


def test_backtest_row_without_exit_gets_grey_entry_only():
    open_trade = TRADES.iloc[:1].copy()
    open_trade["exit_date"] = None
    open_trade["exit_price"] = None
    open_trade["exit_reason"] = "open_at_end"
    fig = charts.price_chart(PRICES, open_trade, pd.DataFrame(), None)
    names = [t.name for t in marker_traces(fig)]
    assert names == ["Backtest entry (open)"]
    assert fig.data[1].marker.color == charts.OPEN


def test_y_range_ignores_prices_outside_the_window():
    old = pd.DataFrame(
        {
            "date": [date(2020, 1, 2)],
            "open_traded": [1000.0],
            "high_traded": [1100.0],
            "low_traded": [950.0],
            "close_traded": [1050.0],
            "has_trade": [True],
        }
    )
    fig = charts.price_chart(
        pd.concat([old, PRICES], ignore_index=True),
        pd.DataFrame(),
        pd.DataFrame(),
        None,
    )
    low, high = fig.layout.yaxis.range
    assert 90 < low < 95 and 120 < high < 130


def test_y_range_includes_markers_in_window():
    signal = OPEN_SIGNAL.copy()
    signal["entry_price"] = 200.0
    fig = charts.price_chart(PRICES, pd.DataFrame(), signal, None)
    assert fig.layout.yaxis.range[1] > 200


def test_empty_or_malformed_prices_give_empty_figure():
    assert (
        len(charts.price_chart(PRICES.iloc[0:0], TRADES, OPEN_SIGNAL, None).data) == 0
    )
    no_flag = PRICES.drop(columns="has_trade")
    assert len(charts.price_chart(no_flag, TRADES, OPEN_SIGNAL, None).data) == 0


def test_hover_formats_timestamp_and_missing_price():
    text = charts._hover(
        "Live entry", pd.Timestamp("2025-03-03 00:00"), None, "ma_cross", None
    )
    assert text.startswith("Live entry<br>2025-03-03<br>") and "price n/a" in text


def test_strategy_filter_drops_other_strategies():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, "donchian")
    # only the donchian loss remains; the ma_cross live signal is gone
    names = [t.name for t in marker_traces(fig)]
    assert names == ["Backtest entry (loss)", "Backtest exit (loss)"]
    assert fig.data[1].marker.color == charts.LOSS


def test_empty_trades_and_signals_leave_only_candles():
    fig = charts.price_chart(PRICES, pd.DataFrame(), pd.DataFrame(), None)
    assert len(fig.data) == 1
    assert isinstance(fig.data[0], go.Candlestick)


def test_layout_height_dragmode_range_and_weekends():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, None)
    assert fig.layout.height == 380
    assert fig.layout.dragmode == "pan"
    labels = [b.label for b in fig.layout.xaxis.rangeselector.buttons]
    assert labels == ["3M", "1Y", "All"]
    assert fig.layout.xaxis.rangebreaks[0].bounds == ("sat", "mon")
    # default view: the 12 months ending at the last price
    start, end = fig.layout.xaxis.range
    assert str(end)[:10] == "2026-12-03"
    assert str(start)[:10] == "2025-12-03"
    # The legend would take a third of a phone screen; the caption explains.
    assert fig.layout.showlegend is False


def test_hover_text_has_date_price_strategy_return():
    fig = charts.price_chart(PRICES, TRADES, OPEN_SIGNAL, None)
    text = {t.name: t for t in marker_traces(fig)}["Backtest entry (win)"].text[0]
    assert "2025-03-03" in text and "100" in text
    assert "ma_cross" in text and "+10.0%" in text
    assert text.startswith("Backtest entry")  # which marker it is, in words


def test_live_vs_backtest_chart_grouped_bars():
    df = pd.DataFrame(
        {
            "strategy": ["ma_cross", "donchian"],
            "live_mean_net": [0.01, None],
            "quoted_mean_net": [0.02, 0.03],
        }
    )
    fig = charts.live_vs_backtest_chart(df)
    assert [t.name for t in fig.data] == ["Live", "Backtest (quoted)"]
    assert all(isinstance(t, go.Bar) for t in fig.data)
    assert fig.layout.barmode == "group"
    assert fig.layout.height == 300


def test_chart_config():
    assert charts.CHART_CONFIG == {"displayModeBar": False, "scrollZoom": True}

"""Plotly figures for the dashboard.

Pure functions: DataFrames in, a figure out. No Streamlit and no database, so
the pages stay thin and the tests need no fixtures.
"""

import pandas as pd
import plotly.graph_objects as go

# Passed to st.plotly_chart(config=...). Pan and scroll-zoom work on a phone;
# the toolbar only takes up room.
CHART_CONFIG = {"displayModeBar": False, "scrollZoom": True}

# Green and red are what a trader expects; these two shades stay apart in the
# common colour-blind types, and the caption under the chart names each
# outcome in words.
WIN = "#2ca02c"
LOSS = "#d62728"
OPEN = "#9e9e9e"

# The outline tells backtest trades from live signals (there is no legend).
BACKTEST_OUTLINE = "white"
LIVE_OUTLINE = "#212121"


def _outcome_colour(net_return, closed: bool) -> str:
    """Grey while a position is open, otherwise green for a win and red for a loss."""
    if not closed or pd.isna(net_return):
        return OPEN
    return WIN if net_return > 0 else LOSS


def _hover(what, day, price, strategy, net_return) -> str:
    """The hover text: what the marker is, date, price, strategy, net return.

    `what` is e.g. "Backtest entry"; the page already shows the ticker.
    """
    # A date and a Timestamp both become YYYY-MM-DD.
    when = pd.Timestamp(day).strftime("%Y-%m-%d")
    cost = "n/a" if pd.isna(price) else f"{price:,.0f}"
    ret = "open" if pd.isna(net_return) else f"{net_return:+.1%}"
    return f"{what}<br>{when}<br>price {cost}<br>{strategy}<br>net return {ret}"


def _markers(
    rows: list[tuple], name: str, what: str, symbol: str, colour: str, outline: str
) -> go.Scatter:
    """One marker trace; rows are (date, price, strategy, net_return)."""
    return go.Scatter(
        x=[r[0] for r in rows],
        y=[r[1] for r in rows],
        mode="markers",
        name=name,
        marker={
            "symbol": symbol,
            "size": 11,
            "color": colour,
            "line": {"width": 1.5, "color": outline},
        },
        text=[_hover(what, r[0], r[1], r[2], r[3]) for r in rows],
        hoverinfo="text",
    )


def _trade_rows(df: pd.DataFrame, strategy: str | None):
    """Entry and exit rows for a table of trades or live signals.

    Backtest trades and live signals share the columns used here, so one
    function serves both. A row is closed when it has an exit date and, for
    live signals, status 'closed' (an exit_signalled position is still held).
    Rows with no entry_date (signalled, not_filled) have nothing to mark.
    """
    entries, exits = [], []
    if df.empty:
        return entries, exits
    if strategy is not None:
        df = df[df["strategy"] == strategy]
    for row in df.itertuples():
        if pd.isna(row.entry_date):
            continue
        status_closed = getattr(row, "status", "closed") == "closed"
        closed = status_closed and not pd.isna(row.exit_date)
        colour = _outcome_colour(row.net_return, closed)
        entries.append(
            (row.entry_date, row.entry_price, row.strategy, row.net_return, colour)
        )
        if closed:
            exits.append(
                (row.exit_date, row.exit_price, row.strategy, row.net_return, colour)
            )
    return entries, exits


def price_chart(
    prices: pd.DataFrame,
    trades: pd.DataFrame,
    signals: pd.DataFrame,
    strategy: str | None,
) -> go.Figure:
    """Candlesticks of traded prices with backtest and live entry/exit markers."""
    # Days without a trade carry no price; drawing them would put flat fake candles.
    if prices.empty or "has_trade" not in prices.columns:
        return go.Figure().update_layout(height=380, dragmode="pan")
    traded = prices[prices["has_trade"]]
    fig = go.Figure(
        go.Candlestick(
            x=traded["date"],
            open=traded["open_traded"],
            high=traded["high_traded"],
            low=traded["low_traded"],
            close=traded["close_traded"],
            name="Price",
            showlegend=False,
        )
    )

    for label, outline, source in (
        ("Backtest", BACKTEST_OUTLINE, trades),
        ("Live", LIVE_OUTLINE, signals),
    ):
        entries, exits = _trade_rows(source, strategy)
        # One trace per kind and outcome, each with a single colour and a name
        # that says what it is ("Backtest entry (win)"): simpler to read and to
        # test than one trace with a colour per point.
        for kind, rows, symbol in (
            ("entry", entries, "triangle-up"),
            ("exit", exits, "triangle-down"),
        ):
            for outcome, colour in (("win", WIN), ("loss", LOSS), ("open", OPEN)):
                part = [r for r in rows if r[4] == colour]
                if part:
                    name = f"{label} {kind} ({outcome})"
                    what = f"{label} {kind}"
                    fig.add_trace(_markers(part, name, what, symbol, colour, outline))

    fig.update_layout(
        height=380,
        dragmode="pan",
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        # A legend with up to 12 entries would take a third of a phone
        # screen; the caption under the chart explains the markers instead.
        showlegend=False,
        xaxis_rangeslider_visible=False,
    )
    xaxis = {
        # Hide weekends only; holidays differ by year and show as small gaps.
        "rangebreaks": [{"bounds": ["sat", "mon"]}],
        "rangeselector": {
            "buttons": [
                {"count": 3, "label": "3M", "step": "month", "stepmode": "backward"},
                {"count": 1, "label": "1Y", "step": "year", "stepmode": "backward"},
                {"label": "All", "step": "all"},
            ]
        },
    }
    if not traded.empty:
        # Start on the last 12 months; the buttons and panning reach the rest.
        end = pd.Timestamp(traded["date"].max())
        start = end - pd.DateOffset(years=1)
        xaxis["range"] = [start, end]
        _fit_y(fig, traded, start, end)
    fig.update_xaxes(**xaxis)
    return fig


def _fit_y(fig: go.Figure, traded: pd.DataFrame, start, end) -> None:
    """Fit the y-axis to the first view: the 12-month window plus ~5% padding.

    A fixed y range means the 3M/1Y/All buttons do not rescale y. That is
    accepted on a phone: users pan or pinch, and a double-tap resets. Without
    it an old, much higher price would squash the visible candles.
    """
    day = pd.to_datetime(traded["date"])
    inside = traded[(day >= start) & (day <= end)]
    lows = list(inside["low_traded"].dropna())
    highs = list(inside["high_traded"].dropna())
    for trace in fig.data:
        if isinstance(trace, go.Scatter):
            for x, y in zip(trace.x, trace.y):
                if pd.notna(y) and start <= pd.Timestamp(x) <= end:
                    lows.append(y)
                    highs.append(y)
    if not lows:
        return
    low, high = min(lows), max(highs)
    pad = (high - low) * 0.05 or high * 0.05
    fig.update_yaxes(range=[low - pad, high + pad])


def live_vs_backtest_chart(df: pd.DataFrame) -> go.Figure:
    """Grouped bars: live mean net return against the quoted backtest mean."""
    fig = go.Figure(
        [
            go.Bar(name="Live", x=df["strategy"], y=df["live_mean_net"]),
            go.Bar(name="Backtest (quoted)", x=df["strategy"], y=df["quoted_mean_net"]),
        ]
    )
    fig.update_layout(
        height=300,
        barmode="group",
        dragmode="pan",
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        legend={"orientation": "h", "y": -0.25},
        yaxis={"tickformat": ".1%", "title": "Mean net return per trade"},
    )
    return fig

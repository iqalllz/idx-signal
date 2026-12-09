"""Plotly figures for the dashboard.

Pure functions: DataFrames in, a figure out. No Streamlit and no database, so
the pages stay thin and the tests need no fixtures.
"""

import pandas as pd
import plotly.graph_objects as go

# Passed to st.plotly_chart(config=...). Pan and scroll-zoom work on a phone;
# the toolbar only takes up room.
CHART_CONFIG = {"displayModeBar": False, "scrollZoom": True}

# Blue/orange would be safer for colour-blindness, but green/red is what a
# trader expects; these two shades stay apart in the common colour-blind
# types, and the note on the chart says what each colour means.
WIN = "#1b9e77"
LOSS = "#d95f02"
OPEN = "#9e9e9e"


def _outcome_colour(net_return, closed: bool) -> str:
    """Grey while a position is open, otherwise green for a win and red for a loss."""
    if not closed or pd.isna(net_return):
        return OPEN
    return WIN if net_return > 0 else LOSS


def _hover(day, price, strategy, net_return) -> str:
    """The hover text: date, price, strategy, net return (the page shows the ticker)."""
    ret = "open" if pd.isna(net_return) else f"{net_return:+.1%}"
    return f"{day}<br>price {price:,.0f}<br>{strategy}<br>net return {ret}"


def _markers(rows: list[tuple], name: str, group: str, symbol: str) -> go.Scatter:
    """One marker trace; rows are (date, price, strategy, net_return, colour)."""
    return go.Scatter(
        x=[r[0] for r in rows],
        y=[r[1] for r in rows],
        mode="markers",
        name=name,
        legendgroup=group,
        legendgrouptitle_text=group.capitalize(),
        marker={
            "symbol": symbol,
            "size": 11,
            "color": tuple(r[4] for r in rows),
            "line": {"width": 1, "color": "white"},
        },
        text=[_hover(r[0], r[1], r[2], r[3]) for r in rows],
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

    for label, group, source in (
        ("Backtest", "backtest", trades),
        ("Live", "live", signals),
    ):
        entries, exits = _trade_rows(source, strategy)
        if entries:
            fig.add_trace(_markers(entries, f"{label} entry", group, "triangle-up"))
        if exits:
            fig.add_trace(_markers(exits, f"{label} exit", group, "triangle-down"))

    fig.update_layout(
        height=380,
        dragmode="pan",
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        legend={"orientation": "h", "y": -0.25},
        xaxis_rangeslider_visible=False,
        annotations=[
            {
                "text": "Marker colour: green = win, red = loss, grey = open",
                "xref": "paper",
                "yref": "paper",
                "x": 0,
                "y": 1.08,
                "showarrow": False,
                "font": {"size": 11},
            }
        ],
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
        xaxis["range"] = [end - pd.DateOffset(years=1), end]
    fig.update_xaxes(**xaxis)
    return fig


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

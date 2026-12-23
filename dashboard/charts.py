"""The Plotly figures: the price of one stock, and the balance of a portfolio.

Pure functions: DataFrames in, a figure out. No Streamlit and no database, so
the page stays thin and the tests need no fixtures. The smaller drawings are in
drawings.py.
"""

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from drawings import ACCENT, LOSS, NEUTRAL, WIN

# Passed to st.plotly_chart(config=...). No toolbar (too small to tap) and no
# zooming: on a phone a chart that pans on touch traps the finger and the page
# cannot be scrolled past it. The range buttons above the chart do that job.
CHART_CONFIG = {"displayModeBar": False, "scrollZoom": False}

# Up to this many months each day is a candle (open, high, low, close). Beyond
# it a candle would be thinner than a pixel on a phone, so a line is drawn.
MAX_CANDLE_MONTHS = 6


def _last_months(prices: pd.DataFrame, months: int | None) -> pd.DataFrame:
    """The traded days of the last `months` months (None = all of them).

    Counted back from the stock's own last traded day, so a stock that stopped
    trading still shows something. Days without a trade carry no price.
    """
    if prices.empty or "has_trade" not in prices.columns:
        return pd.DataFrame()
    traded = prices[prices["has_trade"].fillna(False).astype(bool)]
    if traded.empty or months is None:
        return traded
    start = pd.Timestamp(traded["date"].max()) - pd.DateOffset(months=months)
    return traded[pd.to_datetime(traded["date"]) >= start]


def _hover(what: str, row, ending: str) -> str:
    """The text of one trade: what it is, its dates and prices, how it ended."""
    sold = "still held"
    if not pd.isna(row.exit_date):
        sold = f"sold {row.exit_date} at {row.exit_price:,.0f}"
    return (
        f"{what}<br>bought {row.entry_date} at {row.entry_price:,.0f}"
        f"<br>{sold}<br>{ending}"
    )


def _trade_lines(name: str, colour: str, lines: list[tuple], width: float):
    """One trace holding many trades, each a line from entry to exit.

    `lines` holds (entry day, entry price, exit day, exit price, hover text).
    A None after each trade lifts the pen, so separate trades do not connect.
    """
    x, y, text = [], [], []
    for start, start_price, end, end_price, words in lines:
        x += [start, end, None]
        y += [start_price, end_price, None]
        text += [words, words, None]
    return go.Scatter(
        x=x,
        y=y,
        text=text,
        name=name,
        mode="lines+markers",
        line={"color": colour, "width": width},
        marker={"size": 8, "color": colour},
        hoverinfo="text",
    )


def price_chart(
    prices: pd.DataFrame,
    trades: pd.DataFrame,
    signals: pd.DataFrame,
    months: int | None,
) -> go.Figure:
    """Price with past and live trades on top, traded volume underneath.

    `trades` (backtest) and `signals` (live) must already be limited to the
    strategy on the page. Only the last `months` months are drawn, so both
    axes fit what is shown.
    """
    shown = _last_months(prices, months)
    if shown.empty:
        return go.Figure()
    first, last = shown["date"].min(), shown["date"].max()
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.78, 0.22],
        vertical_spacing=0.03,
    )

    # --- the price. Grey, so that colour is left for the trades. ---
    if months is not None and months <= MAX_CANDLE_MONTHS:
        # Hollow = closed higher than it opened, filled = closed lower.
        price = go.Candlestick(
            x=shown["date"],
            open=shown["open_traded"],
            high=shown["high_traded"],
            low=shown["low_traded"],
            close=shown["close_traded"],
            name="Price",
            increasing={"line": {"color": NEUTRAL}, "fillcolor": "rgba(0,0,0,0)"},
            decreasing={"line": {"color": NEUTRAL}, "fillcolor": NEUTRAL},
            line={"width": 1},
        )
    else:
        price = go.Scatter(
            x=shown["date"],
            y=shown["close_traded"],
            name="Price",
            mode="lines",
            line={"color": NEUTRAL, "width": 1.5},
            hovertemplate="%{x|%d %b %Y}: %{y:,.0f}<extra></extra>",
        )
    fig.add_trace(price, row=1, col=1)

    # --- volume, with the days a live signal fired picked out ---
    signal_days = set() if signals.empty else set(signals["signal_date"])
    fig.add_trace(
        go.Bar(
            x=shown["date"],
            y=shown["volume"],
            name="Volume",
            marker={
                "color": [
                    ACCENT if d in signal_days else NEUTRAL for d in shown["date"]
                ],
                "line": {"width": 0},
            },
            hovertemplate="%{x|%d %b %Y}: %{y:,.0f} shares<extra></extra>",
        ),
        row=2,
        col=1,
    )

    # --- past trades of the backtest: the slope says won or lost, like the colour ---
    won, lost = [], []
    for row in trades.itertuples():
        # A trade still open when the backtest ended has no real exit.
        if pd.isna(row.exit_date) or row.entry_date < first or row.exit_date > last:
            continue
        words = _hover("Past trade", row, f"{row.net_return:+.1%} after fees")
        line = (row.entry_date, row.entry_price, row.exit_date, row.exit_price, words)
        (won if row.net_return > 0 else lost).append(line)
    if won:
        fig.add_trace(_trade_lines("Past trade, won", WIN, won, 2), row=1, col=1)
    if lost:
        fig.add_trace(_trade_lines("Past trade, lost", LOSS, lost, 2), row=1, col=1)

    # --- live trades: one colour whatever the outcome, so they stand apart ---
    live = []
    for row in signals.itertuples():
        # No entry yet (signalled), never bought, or older than the range.
        if pd.isna(row.entry_date) or not first <= row.entry_date <= last:
            continue
        if pd.isna(row.exit_date):
            # Still held: the line runs to the last close.
            end, end_price, ending = last, shown["close_traded"].iloc[-1], ""
        else:
            end, end_price = row.exit_date, row.exit_price
            ending = f"{row.net_return:+.1%} after fees"
        words = _hover("Live trade", row, ending)
        live.append((row.entry_date, row.entry_price, end, end_price, words))
    if live:
        fig.add_trace(_trade_lines("Live trade", ACCENT, live, 3.5), row=1, col=1)

    fig.update_layout(
        height=360,
        dragmode=False,
        margin={"l": 0, "r": 0, "t": 10, "b": 10},
        # The caption under the chart explains the colours in one sentence; a
        # legend would take a fifth of a phone screen.
        showlegend=False,
        bargap=0.25,
        xaxis_rangeslider_visible=False,
    )
    # Hide weekends only; holidays differ by year and show as small gaps.
    fig.update_xaxes(fixedrange=True, rangebreaks=[{"bounds": ["sat", "mon"]}])
    fig.update_yaxes(fixedrange=True, side="right", nticks=5)
    fig.update_yaxes(showticklabels=False, showgrid=False, row=2, col=1)
    return fig


def balance_chart(daily: pd.DataFrame) -> go.Figure:
    """A portfolio's balance per day, in million rupiah, against chance and IHSG.

    Only the result is coloured; everything it is compared with is grey. The band is
    two invisible lines with the space between them filled, drawn first so that the
    lines stay on top.
    """
    if daily.empty:
        return go.Figure()

    def line(column: str, name: str, style: dict, **options) -> go.Scatter:
        return go.Scatter(
            x=daily["date"],
            y=daily[column] / 1e6,
            name=name,
            mode="lines",
            line=style,
            hovertemplate="Rp%{y:,.1f}m",
            **options,
        )

    hidden = {"width": 0, "color": NEUTRAL}
    fig = go.Figure(
        [
            line("random_p5", "Random, low end", hidden, showlegend=False),
            line(
                "random_p95",
                "9 of 10 random runs",
                hidden,
                fill="tonexty",
                fillcolor="rgba(138,149,163,0.25)",  # NEUTRAL
            ),
            line("ihsg", "IHSG", {"color": NEUTRAL, "width": 2, "dash": "dash"}),
            line("best", "Best record first", {"color": ACCENT, "width": 2}),
        ]
    )
    fig.update_layout(
        height=340,
        dragmode=False,
        hovermode="x unified",
        margin={"l": 0, "r": 0, "t": 10, "b": 10},
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
    )
    fig.update_xaxes(fixedrange=True)
    fig.update_yaxes(fixedrange=True, side="right", nticks=5)
    return fig

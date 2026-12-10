"""Small drawings made of plain HTML boxes, shown with st.html.

Why not Plotly for these: the Today page shows one drawing per signal, and a
dozen Plotly charts make a phone wait. Why not SVG: st.html keeps plain HTML
only and silently drops the rest. So each mark is a <span> placed with CSS:
percentages across (the drawing fits any width) and pixels up and down.

One set of colours serves light and dark mode, because Streamlit cannot tell the
app reliably which one is on when a page first loads. They were picked with a
checker: contrast of at least 3:1 on white and on the dark background, and still
distinct for the common kinds of colour blindness. Text sets no colour at all,
so it takes the page's own.

Only numbers and fixed words go into these strings, never text from the
database, so there is nothing to escape.
"""

import math
from collections.abc import Iterable

import pandas as pd

import records

WIN = "#12a584"
LOSS = "#c93c34"
ACCENT = "#4275e0"  # live signals
NEUTRAL = "#8a95a3"  # prices, scales, anything without an outcome

# The dot strip always covers the same range, so strips can be compared by eye.
# Trades beyond it are drawn at the edge.
LOW, HIGH = -0.40, 0.60
COLUMNS = 45  # dots that fit side by side
DOT = 7.5  # pixels between two dots in a stack
MAX_STACK_HEIGHT = 90


def _box(height: float, label: str, parts: list[str]) -> str:
    """The frame of a drawing; `label` is what a screen reader says."""
    return (
        f'<div role="img" aria-label="{label}" style="position:relative;'
        f'height:{height:.0f}px;max-width:440px;font-size:12px;line-height:1">'
        + "".join(parts)
        + "</div>"
    )


def _mark(what: str, style: str) -> str:
    """One shape. `what` names it for the tests; it is not visible."""
    return f'<span data-what="{what}" style="position:absolute;{style}"></span>'


def _dot(what: str, across: float, middle: float, size: float, fill: str) -> str:
    """A round mark whose centre is at `across` percent, `middle` pixels up."""
    return _mark(
        what,
        f"left:{across:.2f}%;bottom:{middle - size / 2:.1f}px;width:{size}px;"
        f"height:{size}px;margin-left:-{size / 2}px;border-radius:50%;{fill}",
    )


def _text(words: str, bottom: float, across: float, strong: bool = False) -> str:
    """Words centred at `across` percent, kept inside the frame near its edges."""
    look = "font-weight:600" if strong else "opacity:.7"
    # Shifting the words left by the same share of their own width keeps them
    # inside: at 0% they start at the edge, at 100% they end there.
    return (
        f'<span style="position:absolute;bottom:{bottom:.0f}px;left:{across:.2f}%;'
        f'transform:translateX(-{across:.0f}%);white-space:nowrap;{look}">'
        f"{words}</span>"
    )


def _rule(what: str, bottom: float, opacity: float = 0.4) -> str:
    """A thin horizontal line over the full width."""
    return _mark(
        what,
        f"left:0%;width:100%;bottom:{bottom:.0f}px;height:1px;"
        f"background:{NEUTRAL};opacity:{opacity}",
    )


def dot_strip(returns: Iterable) -> str:
    """One dot per trade on a scale of returns; a small triangle marks the median.

    Dots that would overlap are stacked. Wins lie right of the zero line and
    losses left of it, so the outcome does not depend on seeing the colours.
    """
    values = sorted(float(r) for r in returns if not pd.isna(r))
    record = records.summarise(values)
    if record is None:
        return ""

    # Whole columns of dots on each side of zero, so a dot is never on the line.
    losing = round(COLUMNS * -LOW / (HIGH - LOW))

    def column(value: float) -> int:
        """Which column a return falls in, counted from the left edge."""
        steps = value / (HIGH - LOW) * COLUMNS
        if value > 0:
            return min(losing + math.floor(steps), COLUMNS - 1)
        return max(losing - 1 + min(math.ceil(steps), 0), 0)

    def across(index: float) -> float:
        return index / COLUMNS * 100

    stacks: dict[int, list[float]] = {}
    for value in values:
        stacks.setdefault(column(value), []).append(value)
    tallest = max(len(stack) for stack in stacks.values())
    # Squeeze tall stacks instead of letting them grow into a tower.
    step = min(DOT, MAX_STACK_HEIGHT / tallest)

    floor = 18  # pixels under the dots, for the triangle and the scale
    top = floor + 6 + (tallest - 1) * step
    zero = across(losing)
    parts = [
        _rule("floor", floor),
        _mark(
            "zero",
            f"left:{zero:.2f}%;bottom:{floor}px;width:1px;"
            f"height:{top - floor + 5:.0f}px;background:{NEUTRAL}",
        ),
    ]
    for index, stack in stacks.items():
        for level, value in enumerate(stack):
            what, colour = ("win", WIN) if value > 0 else ("loss", LOSS)
            height = floor + 6 + level * step
            parts.append(
                _dot(what, across(index + 0.5), height, 6.5, f"background:{colour}")
            )
    middle = across(column(record.typical) + 0.5)
    # The borders of an empty box make a triangle; currentColor is the text's colour.
    parts.append(
        _mark(
            "typical",
            f"left:{middle:.2f}%;bottom:{floor - 9}px;margin-left:-5px;width:0;height:0;"
            "border-left:5px solid transparent;border-right:5px solid transparent;"
            "border-bottom:8px solid currentColor",
        )
    )
    parts.append(_text(f"{LOW:+.0%} or less", 0, 0))
    parts.append(_text(f"{HIGH:+.0%} or more", 0, 100))
    if abs(middle - zero) > 5:  # otherwise the triangle points at it already
        parts.append(_text("0", 0, zero))
    label = (
        f"{record.trades} trades: {record.won} won,"
        f" {record.trades - record.won} did not. Typical {record.typical:+.1%}."
    )
    return _box(top + 8, label, parts)


def luck_band(passed: int, low: int, high: int) -> str:
    """How many stocks passed, against the range that random dates gave."""
    most = max(passed, high, 1)

    def across(count: float) -> float:
        return 4 + 92 * count / most  # 4% of air on both sides

    start, end = across(low), across(high)
    stocks = f"{passed} stock" if passed == 1 else f"{passed} stocks"
    parts = [
        _rule("floor", 24),
        _mark(
            "band",
            f"left:{start:.2f}%;width:{max(end - start, 1):.2f}%;bottom:17px;"
            f"height:14px;border-radius:3px;background:{NEUTRAL};opacity:.45",
        ),
        _dot("result", across(passed), 24, 12, f"background:{ACCENT}"),
        _text(stocks, 38, across(passed), strong=True),
        _text(f"luck: {low} to {high}", 0, (start + end) / 2),
    ]
    label = f"{stocks} passed; on random dates {low} to {high} would."
    return _box(52, label, parts)


def promise_gap(live: float, promised: float) -> str:
    """Average live return (filled dot) against what the digest quoted (ring)."""
    low, high = min(live, promised, 0), max(live, promised, 0)

    def across(value: float) -> float:
        return 10 + 80 * (value - low) / ((high - low) or 1)

    at_live, at_promised = across(live), across(promised)
    start = min(at_live, at_promised)
    parts = [
        _mark(
            "zero",
            f"left:{across(0):.2f}%;bottom:17px;width:1px;height:20px;"
            f"background:{NEUTRAL}",
        ),
        _mark(
            "gap",
            f"left:{start:.2f}%;width:{abs(at_live - at_promised):.2f}%;bottom:26px;"
            f"height:2px;background:{NEUTRAL}",
        ),
        _dot("promised", at_promised, 27, 10, f"border:2px solid {NEUTRAL}"),
        _dot("live", at_live, 27, 10, f"background:{ACCENT}"),
        # One above and one below the line, so close values do not collide.
        _text(f"promised {promised:+.1%}", 42, at_promised),
        _text(f"live {live:+.1%}", 0, at_live, strong=True),
    ]
    label = f"Live average {live:+.1%}, promised {promised:+.1%}."
    return _box(56, label, parts)


def progress(done: float, total: float) -> str:
    """A thin bar: how far along something is."""
    share = min(max(done / total, 0), 1)
    shape = "left:0%;bottom:0px;height:5px;border-radius:3px;"
    parts = [
        _mark("track", f"{shape}width:100%;background:{NEUTRAL};opacity:.3"),
        _mark("done", f"{shape}width:{share:.1%};background:{ACCENT}"),
    ]
    return _box(5, f"{done:.0f} of {total:.0f}", parts)


def year_bars(years: list[tuple[int, float]]) -> str:
    """One bar per year: average return per trade, left of zero for a loss.

    `years` holds (year, mean return), oldest first. The bars share one scale
    within a drawing, not between drawings: the numbers beside them compare.
    """
    if not years:
        return ""
    low = min(0, *(value for _, value in years))
    high = max(0, *(value for _, value in years))

    def across(value: float) -> float:
        # The first 14% is for the year, the last 16% for the number.
        return 14 + 70 * (value - low) / ((high - low) or 1)

    row = 20  # pixels per year
    height = row * len(years)
    zero = across(0)
    parts = [
        _mark(
            "zero",
            f"left:{zero:.2f}%;bottom:0px;width:1px;height:{height}px;"
            f"background:{NEUTRAL}",
        )
    ]
    for index, (year, value) in enumerate(years):
        bottom = height - row * (index + 1) + 4
        what, colour = ("win", WIN) if value > 0 else ("loss", LOSS)
        start = min(zero, across(value))
        parts.append(_text(str(year), bottom, 0))
        parts.append(
            _mark(
                what,
                f"left:{start:.2f}%;width:{abs(across(value) - zero):.2f}%;"
                f"bottom:{bottom}px;height:11px;background:{colour}",
            )
        )
        parts.append(_text(f"{value:+.1%}", bottom, 100, strong=True))
    said = ", ".join(f"{year} {value:+.1%}" for year, value in years)
    return _box(height, f"Average per trade: {said}.", parts)

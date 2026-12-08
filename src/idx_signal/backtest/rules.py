"""IDX trading rules: fees, price-limit percentages and tick sizes.

A backtest is only honest if it trades under the rules that applied on each
day. Those rules changed (most visibly the lower price limit, ARB: 7%, then
15%, then symmetric, then 15% again), so they live in a dated table
(seeds/idx_trading_rules.csv) instead of constants in code. Each row says:
"from valid_from to valid_to, for prices in (price_min, price_max], this rule
has this value". Looking something up means finding the one row that matches.

Terms: ARA / ARB = auto-rejection above / below; IDX rejects any order beyond
+/- a percentage of the previous close. Tick = the smallest allowed price step.
"""

import math
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import pandas as pd

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "seeds" / "idx_trading_rules.csv"

# (price below which the tick applies, tick in Rp). Checked in order.
_TICK_BANDS = [(200, 1), (500, 2), (2000, 5), (5000, 10)]
_TICK_TOP = 25  # Rp5,000 and above


def tick_size(price: float) -> int:
    """Smallest price step at this price."""
    for upper, tick in _TICK_BANDS:
        if price < upper:
            return tick
    return _TICK_TOP


def round_to_tick(price: float, direction: Literal["down", "up"]) -> float:
    """Snap a price onto the tick grid, down or up.

    The tick is taken from the price itself. round(..., 6) first removes float
    noise such as 930.0000000000001, which would otherwise ceil to the next tick.
    """
    tick = tick_size(price)
    steps = round(price / tick, 6)
    steps = math.floor(steps) if direction == "down" else math.ceil(steps)
    return float(steps * tick)


def _check_tiling(df: pd.DataFrame) -> None:
    """Fail loudly at load time if a rule has a gap, an overlap or no open end.

    For each (rule, board, price band) the date ranges must follow each other
    day by day, and the last must be open-ended. Catching this once on load is
    better than a ValueError in the middle of a backtest or the monthly job.
    """
    keys = ["rule", "board", "price_min", "price_max"]
    for key, grp in df.groupby(keys, dropna=False):
        rows = grp.sort_values("valid_from")
        label = "/".join(str(k) for k in key)
        previous_end = None
        for start, end in zip(rows["valid_from"], rows["valid_to"]):
            if previous_end is not None and start != previous_end + timedelta(days=1):
                raise ValueError(
                    f"rules table: gap or overlap before {start} for {label}"
                )
            previous_end = end
        if previous_end != date.max:
            raise ValueError(
                f"rules table: last row for {label} must have a blank valid_to"
            )


class Rules:
    """The dated rules table, with lookups by day (and price band)."""

    def __init__(self, table: pd.DataFrame):
        self._table = table
        # Speed: the engine asks for a rule several times per trade, and a
        # pandas filter costs ~0.4 ms each time (a full backtest makes
        # millions of lookups). So split the all-boards rows once into plain
        # tuples per rule, and remember each (rule, day)'s price bands.
        self._rows: dict[str, list[tuple]] = {}
        everyone = table[table["board"] == "*"]  # phase 4 uses only these rows
        for row in everyone.itertuples(index=False):
            self._rows.setdefault(row.rule, []).append(
                (row.valid_from, row.valid_to, row.price_min, row.price_max, row.value)
            )
        self._bands: dict[tuple[str, date], list[tuple[float, float, float]]] = {}

    @classmethod
    def load(cls, path: Path | None = None) -> "Rules":
        # comment="#" skips both header comment lines and trailing '# ...' notes.
        df = pd.read_csv(path or DEFAULT_PATH, comment="#", dtype={"board": str})
        df["valid_from"] = pd.to_datetime(df["valid_from"]).dt.date
        # A blank end means "still in force": use a far-future date so one comparison works.
        df["valid_to"] = pd.to_datetime(df["valid_to"]).dt.date.where(
            df["valid_to"].notna(), date.max
        )
        df["price_min"] = df["price_min"].fillna(0.0)
        df["price_max"] = df["price_max"].fillna(math.inf)
        _check_tiling(df)
        return cls(df)

    def _value(self, rule: str, day: date, price: float = 1.0) -> float:
        key = (rule, day)
        bands = self._bands.get(key)
        if bands is None:
            # The rows in force on this day: a handful of price bands.
            bands = [
                (lo, hi, value)
                for start, end, lo, hi, value in self._rows.get(rule, [])
                if start <= day <= end
            ]
            self._bands[key] = bands
        hit = [value for lo, hi, value in bands if lo < price <= hi]
        # Exactly one row must match; zero means a gap in the table, more means an overlap.
        if len(hit) != 1:
            raise ValueError(
                f"{len(hit)} rows match rule={rule} day={day} price={price}; expected 1"
            )
        return float(hit[0])

    def buy_fee(self, day: date) -> float:
        return self._value("buy_fee", day)

    def sell_fee(self, day: date) -> float:
        return self._value("sell_fee", day)

    def ara_price(self, prev_close: float, day: date) -> float:
        """Highest allowed price: round DOWN so the result never exceeds the limit."""
        pct = self._value("ara_pct", day, prev_close)
        return round_to_tick(prev_close * (1 + pct), "down")

    def arb_price(self, prev_close: float, day: date) -> float:
        """Lowest allowed price: round UP so the result never goes below the limit."""
        pct = self._value("arb_pct", day, prev_close)
        return round_to_tick(prev_close * (1 - pct), "up")

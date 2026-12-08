"""Walk-forward testing: tune on the past, trade the next year, repeat.

Why: if we picked each strategy's best parameters using all the data and then
reported how those parameters did on that same data, the result would look
far better than anything we could have achieved live. Walk-forward avoids
this: for test year Y we choose the parameters using only data up to the end
of Y-1 ("tuning"), then record how that choice traded during Y
("out-of-sample"). The out-of-sample record, 2023 onwards, is the honest one.

Folds (data starts 2021-12-01):
- "2023": tune on 2021-12-01 .. 2022-12-31, test 2023.
- "2024": tune on 2021-12-01 .. 2023-12-31, test 2024. And so on, for every
  test year that has data; the last one is year-to-date.
- "live": tune on everything up to the last data date, no test. These are the
  parameters phase 5 trades with.

Tuning never sees test-year prices: a tuning simulation stops at the last row
on or before the tune end (`end_idx`), and a position still open there is
closed at that row's close with exit_reason "fold_end". Strategies' flags on
row t only use rows up to t (tested per strategy), so computing the signals
once on the full history and reusing them for every fold is safe.

Choosing a parameter set: mean net return per tuning trade, pooled over all
stocks; a set needs at least 30 tuning trades; a tie goes to the set with
more trades. If no set has 30 trades, the fold has no chosen set and no
out-of-sample trades for that strategy.

Out-of-sample trades for fold Y come from simulating the chosen set over the
full history, keeping trades whose ENTRY date is in Y. Simulating the full
history (not just year Y) means a position that set would hold from late Y-1
blocks new entries early in Y. That is an approximation of live trading, not
an exact replay: the set chosen for Y-1 may differ, so the position held
from Y-1 may belong to another set (or may never have been opened live).

One position per strategy x stock is enforced across the stitched
out-of-sample sequence: a trade whose entry date is on or before the previous
kept trade's exit date (a Y-1 trade still open in January plus a new entry of
Y's set) is dropped and counted in the skips table as "overlap". The reverse
effect, a phantom Y-1 position of set Y blocking an early-Y entry that the
real, different Y-1 set would not have blocked, is not corrected.
"""

from bisect import bisect_right
from dataclasses import asdict, dataclass, fields
from datetime import date

import numpy as np
import pandas as pd

from idx_signal.backtest.engine import SkipCounts, Trade, simulate
from idx_signal.backtest.rules import Rules
from idx_signal.backtest.strategies import STRATEGIES, Strategy
from idx_signal.prices import IHSG_TICKER

FIRST_TEST_YEAR = 2023  # 2021-12 .. 2022 is the first tuning window
MIN_TUNE_TRADES = 30  # fewer tuning trades than this: too noisy to choose on
MIN_PAIR_TRADES = 15  # qualification: trades a strategy x stock pair needs

_SKIP_FIELDS = [f.name for f in fields(SkipCounts)]
_TRADE_FIELDS = [f.name for f in fields(Trade)]
FOLD_PARAMS_COLUMNS = [
    "strategy",
    "fold",
    "params_key",
    "sets_tried",
    "sets_eligible",
    "tune_trades",
    "tune_mean_net",
]
# "overlap" is not an engine skip: walkforward counts it when stitching folds.
SKIPS_COLUMNS = ["strategy", "ticker", "fold", *_SKIP_FIELDS, "overlap"]
TRADES_COLUMNS = ["strategy", "fold", "params_key", *_TRADE_FIELDS]


@dataclass(frozen=True)
class Fold:
    name: str  # "2023", "2024", ... or "live"
    tune_start: date
    tune_end: date
    test_start: date | None  # None for "live"
    test_end: date | None


@dataclass(frozen=True)
class TuneStats:
    """One parameter set's pooled tuning result for one fold."""

    params_key: str
    trades: int
    mean_net: float


@dataclass
class BacktestResult:
    trades: pd.DataFrame  # out-of-sample trades
    fold_params: pd.DataFrame  # chosen set per strategy x fold (incl. live)
    skips: pd.DataFrame  # skipped entry signals per strategy x ticker x fold
    coverage: dict  # which stocks were (and were not) tested


def folds(first_date: date, last_date: date) -> list[Fold]:
    """Test-year folds that have data, plus the "live" fold.

    A test year needs at least one day of data and at least one earlier
    calendar year to tune on.
    """
    out = []
    for year in range(max(FIRST_TEST_YEAR, first_date.year + 1), last_date.year + 1):
        out.append(
            Fold(
                name=str(year),
                tune_start=first_date,
                tune_end=date(year - 1, 12, 31),
                test_start=date(year, 1, 1),
                test_end=min(date(year, 12, 31), last_date),
            )
        )
    out.append(Fold("live", first_date, last_date, None, None))
    return out


def choose_params(stats: list[TuneStats]) -> tuple[TuneStats | None, int]:
    """Pick the best eligible set; return it (or None) and how many were eligible.

    Best = highest mean net return per trade. On a tie the set with more
    trades wins (it was tested more); a remaining tie keeps grid order.
    """
    eligible = [s for s in stats if s.trades >= MIN_TUNE_TRADES]
    if not eligible:
        return None, 0
    # max() returns the first maximal item, so grid order breaks a full tie.
    best = max(eligible, key=lambda s: (s.mean_net, s.trades))
    return best, len(eligible)


def _last_row_on_or_before(dates: list[date], day: date) -> int:
    """Index of the last row dated <= day; -1 if every row is later."""
    return bisect_right(dates, day) - 1


def tuning_trades(
    prices: pd.DataFrame,
    entries: np.ndarray,
    exits: np.ndarray,
    rules: Rules,
    fold: Fold,
    *,
    time_stop: int,
    data_end: date,
    ticker: str = "",
) -> list[Trade]:
    """Trades of one stock inside the fold's tune window, closed by its end.

    The simulation may not use any row after the tune end, so a position still
    open there is closed at the last close on or before it ("fold_end").
    """
    dates = list(prices["date"])
    end = _last_row_on_or_before(dates, fold.tune_end)
    if end < 0:
        return []  # the stock had not listed yet
    trades, _ = simulate(
        prices,
        entries,
        exits,
        rules,
        time_stop=time_stop,
        end_idx=end,
        end_reason="fold_end",
        data_end=data_end,
        ticker=ticker,
    )
    return [t for t in trades if fold.tune_start <= t.entry_date <= fold.tune_end]


def _minus(a: SkipCounts, b: SkipCounts) -> SkipCounts:
    return SkipCounts(*(getattr(a, f) - getattr(b, f) for f in _SKIP_FIELDS))


def skips_by_signal_year(
    prices: pd.DataFrame,
    entries: np.ndarray,
    exits: np.ndarray,
    rules: Rules,
    years: list[int],
    *,
    time_stop: int,
    data_end: date,
) -> dict[int, SkipCounts]:
    """Skipped entry signals of the full-history simulation, by signal year.

    Skips are bucketed by the year of the SIGNAL (the decision day), while
    trades are bucketed by the year of their ENTRY (fill) day. A signal on
    31 December whose buy would fill in January counts in December's year.

    The engine returns one total per simulation, not a date per skip, so we
    take the difference of two full-history runs: one with only the entry
    signals dated in year Y or earlier, one with only those dated Y-1 or
    earlier. This is exact because the engine handles entry signals strictly
    in date order and each decision depends only on what happened before it:
    removing later signals changes nothing about earlier ones.
    """
    signal_year = np.array([d.year for d in prices["date"]])
    entries = np.asarray(entries, dtype=bool)

    def skips_up_to(year: int) -> SkipCounts:
        _, skips = simulate(
            prices,
            entries & (signal_year <= year),
            exits,
            rules,
            time_stop=time_stop,
            data_end=data_end,
        )
        return skips

    return {y: _minus(skips_up_to(y), skips_up_to(y - 1)) for y in years}


def as_date(value) -> date:
    """A datetime.date from a date, datetime, pandas Timestamp or numpy datetime64."""
    if isinstance(value, date) and not isinstance(value, pd.Timestamp):
        return value.date() if hasattr(value, "hour") else value
    return pd.Timestamp(value).date()


def ensure_python_dates(prices: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Guard: make sure the date column holds datetime.date values.

    load_prices already returns datetime.date. A frame built another way
    (e.g. straight from DuckDB, which gives datetime64) would break the engine
    and the rules table, which compare with datetime.date; convert it here.
    """
    out = {}
    for ticker, frame in prices.items():
        if pd.api.types.is_datetime64_any_dtype(frame["date"]):
            frame = frame.assign(date=frame["date"].dt.date)
        out[ticker] = frame
    return out


def coverage(prices: dict[str, pd.DataFrame], companies: pd.DataFrame) -> dict:
    """Counts the report shows so readers know what the backtest covered."""
    tested = companies["ticker"].isin(list(prices))
    delisted = companies["is_delisted"].astype(bool)
    return {
        "stocks_tested": len(prices),
        "delisted_included": int((delisted & tested).sum()),
        "delisted_without_prices": int((delisted & ~tested).sum()),
        "board_history_unknown": int(
            (companies["board_history_unknown"].astype(bool) & tested).sum()
        ),
    }


def _tune(
    name: str,
    sets: list[Strategy],
    signals: dict,
    prices: dict[str, pd.DataFrame],
    rules: Rules,
    fold_list: list[Fold],
    data_end: date,
) -> tuple[list[dict], dict[str, int]]:
    """Tune every fold of one strategy.

    Returns the fold_params rows and, per fold that has an eligible set, the
    index of the chosen set in `sets`.
    """
    # Net return of every tuning trade, per (fold, set), pooled over stocks.
    nets = {(fold.name, i): [] for fold in fold_list for i in range(len(sets))}
    for (i, ticker), (entries, exits) in signals.items():
        for fold in fold_list:
            trades = tuning_trades(
                prices[ticker],
                entries,
                exits,
                rules,
                fold,
                time_stop=sets[i].time_stop(),
                data_end=data_end,
                ticker=ticker,
            )
            nets[(fold.name, i)].extend(t.net_return for t in trades)

    rows, chosen = [], {}
    for fold in fold_list:
        stats = []
        for i, s in enumerate(sets):
            values = nets[(fold.name, i)]
            mean = float(np.mean(values)) if values else 0.0
            stats.append(TuneStats(s.params_key(), len(values), mean))
        best, n_eligible = choose_params(stats)
        if best is not None:
            chosen[fold.name] = stats.index(best)
        rows.append(
            {
                "strategy": name,
                "fold": fold.name,
                # None when no set had enough tuning trades.
                "params_key": None if best is None else best.params_key,
                "sets_tried": len(sets),
                "sets_eligible": n_eligible,
                "tune_trades": None if best is None else best.trades,
                "tune_mean_net": None if best is None else best.mean_net,
            }
        )
    return rows, chosen


def _out_of_sample(
    name: str,
    sets: list[Strategy],
    signals: dict,
    prices: dict[str, pd.DataFrame],
    rules: Rules,
    test_folds: list[Fold],
    chosen: dict[str, int],
    data_end: date,
) -> tuple[list[dict], list[dict]]:
    """Out-of-sample trade rows and skip rows of one strategy, fold by fold.

    Trades belong to the fold of their entry (fill) year; skips to the fold of
    their signal year (see skips_by_signal_year).

    Folds run in date order, so a trade is kept only if it enters after the
    previous kept trade of the same stock has exited (one position per
    strategy x stock). A trade that does not is dropped and counted as
    "overlap" in its fold's skip row. This only happens when the chosen set
    changes between folds and a trade straddles the new year.
    """
    trade_rows, skip_rows = [], []
    last_exit: dict[str, date] = {}  # ticker -> exit date of its last kept trade
    full: dict[tuple[int, str], list[Trade]] = {}  # full-history runs, reused
    for fold in test_folds:
        if fold.name not in chosen:
            continue  # no eligible set: nothing traded this fold
        i = chosen[fold.name]
        strategy = sets[i]
        year = int(fold.name)
        for ticker, frame in prices.items():
            entries, exits = signals[(i, ticker)]
            if (i, ticker) not in full:
                full[(i, ticker)], _ = simulate(
                    frame,
                    entries,
                    exits,
                    rules,
                    time_stop=strategy.time_stop(),
                    data_end=data_end,
                    ticker=ticker,
                )
            overlap = 0
            for t in full[(i, ticker)]:
                if t.entry_date.year != year:
                    continue
                if ticker in last_exit and t.entry_date <= last_exit[ticker]:
                    overlap += 1  # the previous fold's trade is still open
                    continue
                last_exit[ticker] = t.exit_date
                trade_rows.append(
                    {
                        "strategy": name,
                        "fold": fold.name,
                        "params_key": strategy.params_key(),
                        **asdict(t),
                    }
                )
            skips = skips_by_signal_year(
                frame,
                entries,
                exits,
                rules,
                [year],
                time_stop=strategy.time_stop(),
                data_end=data_end,
            )[year]
            skip_rows.append(
                {
                    "strategy": name,
                    "ticker": ticker,
                    "fold": fold.name,
                    **asdict(skips),
                    "overlap": overlap,
                }
            )
    return trade_rows, skip_rows


def run_walkforward(
    prices: dict[str, pd.DataFrame],
    companies: pd.DataFrame,
    rules: Rules,
    strategies: dict[str, type[Strategy]] = STRATEGIES,
    *,
    data_end: date,
) -> BacktestResult:
    """Tune, choose and trade every strategy fold by fold.

    `data_end` is the global last trading date (IHSG's last date). It is passed
    to every simulation so a delisted stock's open position ends as
    "forced_exit" instead of hanging open.
    """
    data_end = as_date(data_end)
    # The index is a benchmark, never a tradable stock. load_prices already
    # leaves it out; this guards against a caller passing it in anyway.
    prices = {t: f for t, f in ensure_python_dates(prices).items() if t != IHSG_TICKER}
    first_date = min(
        (f["date"].iloc[0] for f in prices.values() if len(f)), default=data_end
    )
    fold_list = folds(first_date, data_end)
    test_folds = [f for f in fold_list if f.test_start is not None]

    trade_rows, fold_rows, skip_rows = [], [], []
    for name, cls in strategies.items():
        sets = [cls(**params) for params in cls.grid]
        # Signals once per (set, ticker): every simulation reuses them.
        signals = {
            (i, ticker): s.signals(frame)
            for i, s in enumerate(sets)
            for ticker, frame in prices.items()
        }
        rows, chosen = _tune(name, sets, signals, prices, rules, fold_list, data_end)
        fold_rows += rows
        trades, skips = _out_of_sample(
            name, sets, signals, prices, rules, test_folds, chosen, data_end
        )
        trade_rows += trades
        skip_rows += skips

    return BacktestResult(
        trades=pd.DataFrame(trade_rows, columns=TRADES_COLUMNS),
        fold_params=pd.DataFrame(fold_rows, columns=FOLD_PARAMS_COLUMNS),
        skips=pd.DataFrame(skip_rows, columns=SKIPS_COLUMNS),
        coverage=coverage(prices, companies),
    )


def first_test_year(fold_params: pd.DataFrame, default: int) -> int:
    """First numeric fold name in `fold_params` ("live" is not a test year).

    The out-of-sample window of a run starts on 1 January of this year. The
    mart derives it the same way (SQL: min(try_cast(fold as integer))).
    `default` is returned when there is no test fold (then there are no trades
    either, so it is never used for a date).
    """
    years = [int(f) for f in fold_params["fold"] if f != "live"]
    return min(years, default=default)


def qualify(trades: pd.DataFrame) -> pd.DataFrame:
    """Label strategy x stock pairs and strategies as qualified or not.

    Trades still open at the end of the data ("open_at_end") have no real
    exit yet, so they are left out. A pair qualifies with at least 15 trades
    and a mean net return above zero; a strategy qualifies when its mean net
    return pooled over all its trades is above zero.
    """
    closed = trades[trades["exit_reason"] != "open_at_end"]
    pairs = (
        closed.groupby(["strategy", "ticker"])["net_return"]
        .agg(trades="count", mean_net="mean")
        .reset_index()
    )
    pairs["pair_qualified"] = (pairs["trades"] >= MIN_PAIR_TRADES) & (
        pairs["mean_net"] > 0
    )
    pooled = closed.groupby("strategy")["net_return"].mean()
    pairs["strategy_qualified"] = pairs["strategy"].map(pooled > 0).astype(bool)
    return pairs[
        [
            "strategy",
            "ticker",
            "trades",
            "mean_net",
            "pair_qualified",
            "strategy_qualified",
        ]
    ]

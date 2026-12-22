"""The snapshot: which strategy x stock pairs may produce a signal.

Built once per backtest run, it freezes "what we knew on `data_end`": the
pairs that qualified, the live parameter set of their strategy, and the track
record behind them. Signal days after `data_end` read this, never the newer
backtest, so a later backtest cannot rewrite what an earlier digest said.

There is a second snapshot for rules on trial (build_trial_snapshot). It goes
into its own tables, and nothing that sends a digest reads it.
"""

import json
from datetime import date

import pandas as pd

from idx_signal.backtest.strategies import STRATEGIES
from idx_signal.backtest.walkforward import qualify

SNAPSHOT_COLUMNS = [
    "data_end",
    "strategy",
    "params_key",
    "params_json",
    "ticker",
    "oos_trades",
    "win_rate",
    "mean_net",
]

# Stocks under special monitoring are not tradable in the usual way, so they
# never get a signal.
SPECIAL_MONITORING = "Pemantauan Khusus"


def _params_json(strategy: str, params_key: str) -> str:
    """The parameter dict of the grid entry whose key matches (no string parsing)."""
    cls = STRATEGIES[strategy]
    for params in cls.grid:
        if cls(**params).params_key() == params_key:
            return json.dumps(params)
    raise ValueError(f"{strategy}: no grid entry with params_key {params_key!r}")


def _on_trial(strategy: str) -> bool:
    return STRATEGIES[strategy].on_trial


def build_snapshot(
    trades: pd.DataFrame,
    fold_params: pd.DataFrame,
    companies: pd.DataFrame,
    data_end: date,
) -> pd.DataFrame:
    """One row per pair that may signal, with its live parameters and track record."""
    pairs = qualify(trades)
    pairs = pairs[pairs["pair_qualified"] & pairs["strategy_qualified"]]
    # A rule on trial never sends a signal, however good its record.
    pairs = pairs[~pairs["strategy"].map(_on_trial).astype(bool)]

    # Win rate uses the same trades as qualify(): closed ones only.
    closed = trades[trades["exit_reason"] != "open_at_end"]
    win_rate = (
        closed.assign(win=closed["net_return"] > 0)
        .groupby(["strategy", "ticker"])["win"]
        .mean()
        .rename("win_rate")
        .reset_index()
    )
    pairs = pairs.merge(win_rate, on=["strategy", "ticker"])

    # The "live" fold is tuned on all data: its parameters are the ones a
    # signal would use today. NULL means no parameter set was eligible.
    pairs = pairs.merge(_live_params(fold_params), on="strategy")
    # Inner merge: a ticker unknown to dim_company is left out as well.
    pairs = pairs.merge(_tradable(companies)[["ticker"]], on="ticker")
    return _finish(pairs, data_end)


def build_trial_snapshot(
    gate: pd.DataFrame,
    fold_params: pd.DataFrame,
    companies: pd.DataFrame,
    data_end: date,
) -> pd.DataFrame:
    """The stocks to follow silently: every tradable one, for each passing rule.

    `gate` is backtest.gate.rule_gate's frame. The gate judged the whole rule, so
    no single stock has to qualify, and each row carries the whole rule's record:
    most stocks have only one or two trades of their own.
    """
    rules = gate.loc[
        gate["passes"].astype(bool), ["strategy", "trades", "win_rate", "mean_net"]
    ].merge(_live_params(fold_params), on="strategy")
    tradable = _tradable(companies)
    tradable = tradable[tradable["has_prices"].astype(bool)]
    return _finish(rules.merge(tradable[["ticker"]], how="cross"), data_end)


def _live_params(fold_params: pd.DataFrame) -> pd.DataFrame:
    return fold_params[
        (fold_params["fold"] == "live") & fold_params["params_key"].notna()
    ][["strategy", "params_key"]]


def _tradable(companies: pd.DataFrame) -> pd.DataFrame:
    return companies[
        ~companies["is_delisted"].astype(bool)
        & (companies["board"] != SPECIAL_MONITORING)
    ]


def _finish(pairs: pd.DataFrame, data_end: date) -> pd.DataFrame:
    """Add the parameters and data_end, and give the frame its final shape."""
    pairs["params_json"] = [
        _params_json(s, k) for s, k in zip(pairs["strategy"], pairs["params_key"])
    ]
    pairs["data_end"] = data_end
    pairs = pairs.rename(columns={"trades": "oos_trades"})
    return (
        pairs[SNAPSHOT_COLUMNS]
        .sort_values(["strategy", "ticker"])
        .reset_index(drop=True)
    )

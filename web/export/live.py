"""The Live page: did real signals do what the backtest promised?"""

import common
import queries
import rules

from .convert import day_text, days_left, number


def _due(held) -> dict:
    """When the first live trade will close, at the latest."""
    left = [days_left(row) for row in held.itertuples()]
    known = [days for days in left if days is not None]
    return {
        "waiting": int((held["status"] == "exit_signalled").sum()),
        "days": max(min(known), 1) if known else None,
    }


def _trial(con) -> dict | None:
    """The rules that are followed but never sent; None before the trial began."""
    start = queries.trial_start(con)
    if start is None:
        return None
    gate = queries.rule_gate(con)
    # Old rules that pass the gate are followed too, and still send their signals.
    old = set(gate.loc[~gate["on_trial"].fillna(True).astype(bool), "strategy"])
    results = queries.trial_results(con)

    def rows(kind: str) -> list[dict]:
        return [
            {
                "name": rules.name(row.strategy),
                "also_sent": row.strategy in old,
                "signals": int(row.signals),
                "held": int(row.held),
                "closed": int(row.closed),
                "win_rate": number(row.win_rate),
                "average": number(row.mean_net),
                "per_day": number(row.day_mean_net),
                "ihsg": number(row.ihsg_mean),
            }
            for row in results[results["kind"] == kind].itertuples()
        ]

    return {
        "since": day_text(start),
        "needed": queries.TRIAL_MIN_TRADES,
        "rules": rows("trial"),
        "sent": [row for row in rows("live") if row["closed"] > 0],
    }


def page(con) -> dict:
    held = queries.held_positions(con)
    closed = queries.closed_trades(con)
    return {
        "needed": queries.LIVE_MIN_TRADES,
        "counts": {name: int(n) for name, n in queries.signal_counts(con).items()},
        "due": _due(held),
        "rules": [
            {
                "name": rules.name(row.strategy),
                "closed": int(row.live_closed),
                "win_rate": number(row.live_win_rate),
                "average": number(row.live_mean_net),
                "quoted_win_rate": number(row.quoted_win_rate),
                "quoted_average": number(row.quoted_mean_net),
                "enough": common.is_true(row.enough),
                "returns": [
                    float(value)
                    for value in closed.loc[
                        closed["strategy"] == row.strategy, "net_return"
                    ].dropna()
                ],
            }
            for row in queries.live_vs_backtest(con).itertuples()
            if row.live_closed > 0
        ],
        "held": [float(value) for value in held["return_to_date"].dropna()],
        "closed": [
            {
                "ticker": row.ticker,
                "strategy": row.strategy,
                "rule": rules.name(row.strategy),
                "sold": day_text(row.exit_date),
                "result": number(row.net_return),
            }
            for row in closed.itertuples()
        ],
        "trial": _trial(con),
    }

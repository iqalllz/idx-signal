"""The Strategies page: do the rules beat luck?"""

import common
import queries
import records
import rules

from .convert import day_text, number


def _gate(gate, strategy: str) -> dict | None:
    """The test of the whole rule; None before the first backtest that has it."""
    row = next(gate[gate["strategy"] == strategy].itertuples(), None)
    if row is None:
        return None
    return {
        "passed": common.is_true(row.passes),
        "reason": None if common.is_missing(row.fail_reason) else row.fail_reason,
        "on_trial": common.is_true(row.on_trial),
    }


def _rule(row, yearly, carried, gate, settings) -> dict:
    strategy = row.strategy

    def of(frame):
        return frame[frame["strategy"] == strategy].itertuples()

    return {
        "strategy": strategy,
        "name": rules.name(strategy),
        "what": rules.WHAT.get(strategy, ""),
        "tested": int(row.pairs_tested),
        "enough_trades": int(row.pairs_enough_trades),
        "passed": int(row.pairs_qualified),
        "sends": int(row.pairs_may_signal),
        "makes_money": common.is_true(row.strategy_qualified),
        "luck": None
        if common.is_missing(row.luck_low)
        else {"low": int(row.luck_low), "high": int(row.luck_high)},
        "verdict": records.luck_verdict(
            row.pairs_qualified, row.luck_low, row.luck_high
        ),
        "gate": _gate(gate, strategy),
        "trades": int(row.trades),
        "win_rate": number(row.win_rate),
        "typical": number(row.median_net),
        "average": number(row.pooled_mean_net),
        "years": [
            {
                "year": int(y.year),
                "trades": int(y.trades),
                "average": number(y.mean_net),
            }
            for y in of(yearly)
        ],
        "carried": [
            {
                "year": int(y.year),
                "good": number(y.good_mean),
                "poor": number(y.poor_mean),
            }
            for y in of(carried)
        ],
        "settings": [{"year": s.fold, "key": s.params_key} for s in of(settings)],
        "combinations": number(row.grid_size),
    }


def page(con) -> dict:
    summary = queries.strategy_summary(con)
    carried = queries.record_check(con)
    # A year counts only when both groups made enough trades to compare.
    enough = queries.MIN_GROUP_TRADES
    carried = carried[
        (carried["good_trades"] >= enough) & (carried["poor_trades"] >= enough)
    ]
    parts = (
        queries.yearly_results(con),
        carried,
        queries.rule_gate(con),
        queries.fold_params(con),
    )
    # Rules that send signals first, then by name.
    rows = sorted(
        summary.itertuples(),
        key=lambda row: (-row.pairs_may_signal, rules.name(row.strategy)),
    )
    repeats = summary["luck_repeats"].max() if len(summary) else None
    run = next(queries.coverage(con).itertuples(), None)
    return {
        # False while the monthly job replaces one table after the other.
        "consistent": queries.runs_consistent(con),
        "min_trades": queries.MIN_PAIR_TRADES,
        "min_record": queries.MIN_RECORD_TRADES,
        "min_group": enough,
        "repeats": number(repeats),
        "rules": [_rule(row, *parts) for row in rows],
        "coverage": None
        if run is None
        else {
            "until": day_text(run.data_end),
            "stocks": int(run.stocks_tested),
            "delisted": int(run.delisted_included),
            "without_prices": int(run.delisted_without_prices),
            "board_unknown": int(run.board_history_unknown),
        },
    }

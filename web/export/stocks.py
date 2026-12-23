"""The stock pages: one file per stock, and the list that the search box uses."""

import common
import queries
import records
import rules

from .convert import (
    day_text,
    days_left,
    number,
    past_trades,
    short_name,
    text,
)


def new_rules(con) -> set[str]:
    """The rules that are only tried out: they send nothing, on any stock."""
    gate = queries.rule_gate(con)
    return set(gate.loc[gate["on_trial"].fillna(False).astype(bool), "strategy"])


# --- one rule on one stock ------------------------------------------------------


def _status(row, special: bool, on_trial: set[str]) -> str:
    """Whether this rule may send signals for this stock, with the reason."""
    if common.is_true(row.may_signal) and not special:
        return "May send signals"
    if common.is_true(row.may_signal):
        return "Sends nothing: special monitoring board"
    # A new rule sends nothing on any stock, so this stock's numbers are never
    # the reason.
    reason = row.qualification_reason
    if row.strategy in on_trial or reason == "new rule under test":
        return "Sends nothing: new rule under test"
    return f"Sends nothing: {reason}"


def _checks(row, record: records.Record) -> list[dict]:
    """Plain yes/no checks. `decides`: it is part of the test for sending."""
    checks = [
        {
            "passed": bool(row.trades >= queries.MIN_PAIR_TRADES),
            "words": f"{row.trades} past trades, at least"
            f" {queries.MIN_PAIR_TRADES} needed",
            "decides": True,
        },
        {
            "passed": not common.is_missing(row.mean_net) and bool(row.mean_net > 0),
            "words": "The average trade made money",
            "decides": True,
        },
        {
            "passed": common.is_true(row.strategy_qualified),
            "words": "The rule makes money over all stocks together",
            "decides": True,
        },
    ]
    if record.without_best is not None:
        checks.append(
            {
                "passed": record.without_best > 0,
                "words": "Still makes money without its best trade",
                "decides": False,
            }
        )
    total, hold = row.total_compounded, row.buy_and_hold_return

    def signed(value) -> str:
        # The site writes a real minus sign, not a hyphen.
        return common.pct(value, signed=True).replace("-", "\u2212")

    if not common.is_missing(total) and not common.is_missing(hold):
        checks.append(
            {
                "passed": bool(total > hold),
                "words": f"Did better than holding the stock:"
                f" {signed(total)} against {signed(hold)}",
                "decides": False,
            }
        )
    return checks


def _signal(row, prices) -> dict:
    """One live signal: where it stands, why it fired, and what comes next."""
    params = common.read_params(row.params_json)
    before = prices[prices["date"] <= row.signal_date]
    return {
        "status": row.status,
        "fired": day_text(row.signal_date),
        "why": rules.why(row.strategy, params, before) if len(before) else "",
        "exit_rule": rules.exit_rule(row.strategy, params),
        # Only the volume rule sells on time alone.
        "no_stop": row.strategy == "volume_spike",
        "bought": day_text(row.entry_date),
        "bought_at": number(row.entry_price),
        "sold": day_text(row.exit_date),
        "sold_at": number(row.exit_price),
        "result": number(
            row.net_return if row.status == "closed" else row.return_to_date
        ),
        "days_left": days_left(row),
        "max_days": rules.max_days(row.strategy, params),
        "sold_because": rules.EXIT_REASONS.get(text(row.exit_reason)),
        "not_bought": rules.NOT_FILLED.get(row.not_filled_reason, "not filled")
        if row.status == "not_filled"
        else None,
        "thin": row.liquidity_label == "thin",
        "share_of_day": number(row.est_adv_share),
        "quoted": None
        if common.is_missing(row.oos_trades)
        else {
            "trades": int(row.oos_trades),
            "win_rate": number(row.win_rate),
            "average": number(row.mean_net),
        },
    }


def _rule(strategy, stats, trades, signals, prices, special, on_trial) -> dict:
    """One rule on one stock: its past trades, its verdict and its live signals."""
    # A trade still open when the backtest ended was never sold: not a result.
    mine = trades[
        (trades["strategy"] == strategy) & (trades["exit_reason"] != "open_at_end")
    ]
    returns = [float(value) for value in mine["net_return"].dropna()]
    record = records.summarise(returns)
    row = next(stats[stats["strategy"] == strategy].itertuples(), None)
    return {
        "strategy": strategy,
        "name": rules.name(strategy),
        "what": rules.WHAT.get(strategy, ""),
        "status": None if row is None else _status(row, special, on_trial),
        "sends": row is not None and common.is_true(row.may_signal) and not special,
        "trades": [
            {
                "bought": day_text(trade.entry_date),
                "bought_at": number(trade.entry_price),
                "sold": day_text(trade.exit_date),
                "sold_at": number(trade.exit_price),
                "result": number(trade.net_return),
            }
            for trade in mine.itertuples()
        ],
        "record": past_trades(returns),
        "checks": [] if row is None or record is None else _checks(row, record),
        "numbers": None
        if row is None
        else {
            "worst_fall": number(row.max_drawdown),
            # Already in percent (0 to 100); the others are fractions.
            "days_in_market": number(row.exposure_pct),
            "ihsg": number(row.ihsg_return),
        },
        "signals": [
            _signal(signal, prices)
            for signal in signals[signals["strategy"] == strategy].itertuples()
        ],
    }


def _first(rule_list: list[dict]) -> str | None:
    """The rule to open with when the address names none.

    The one with the newest live signal, else one that may send signals, else
    the one with the most past trades.
    """
    if not rule_list:
        return None

    def rank(rule: dict) -> tuple:
        newest = rule["signals"][0]["fired"] if rule["signals"] else ""
        return (newest, rule["sends"], len(rule["trades"]))

    return max(rule_list, key=rank)["strategy"]


# --- the pages -------------------------------------------------------------------


def page(con, company, on_trial: set[str]) -> dict:
    """Everything the page of one stock shows. `company` is a row of the list."""
    ticker = company.ticker
    prices = queries.prices(con, ticker, None)
    trades = queries.backtest_trades(con, ticker)
    stats = queries.pair_stats(con, ticker)
    signals = queries.live_signals(con, ticker)
    special = common.is_true(company.is_special_monitoring)
    present = {*stats["strategy"], *trades["strategy"], *signals["strategy"]}
    rule_list = [
        _rule(name, stats, trades, signals, prices, special, on_trial)
        for name in sorted(present, key=rules.name)
    ]
    traded = prices[prices["close_traded"].notna()]
    return {
        "ticker": ticker,
        "name": short_name(company.name),
        "board": text(company.board),
        "special": special,
        "delisted": common.is_true(company.is_delisted),
        "board_unknown": any(map(common.is_true, stats["board_history_unknown"])),
        "change": number(traded["return_1d"].iloc[-1]) if len(traded) else None,
        # Rows of [date, open, high, low, close, volume]: names on each of 1,200
        # rows would double the file.
        "days": [
            [
                day_text(day.date),
                number(day.open_traded),
                number(day.high_traded),
                number(day.low_traded),
                number(day.close_traded),
                number(day.volume) or 0,
            ]
            for day in traded.itertuples()
        ],
        "first_rule": _first(rule_list),
        "rules": rule_list,
    }


LIVE = {"signalled": "new", "exit_signalled": "sell", "open": "held"}


def list_entry(stock: dict) -> dict:
    """What the list and the search box need to know of one stock page."""
    states = {
        LIVE[signal["status"]]
        for rule in stock["rules"]
        for signal in rule["signals"]
        if signal["status"] in LIVE
    }
    return {
        "ticker": stock["ticker"],
        "name": stock["name"],
        "close": stock["days"][-1][4] if stock["days"] else None,
        "change": stock["change"],
        "last_day": stock["days"][-1][0] if stock["days"] else None,
        "delisted": stock["delisted"],
        "rules": sum(rule["sends"] for rule in stock["rules"]),
        # The most urgent one, when two rules hold the same stock.
        "live": next((s for s in ("new", "sell", "held") if s in states), None),
    }

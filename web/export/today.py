"""The Today page: the newest digest's signals and every held position."""

import common
import queries
import records
import rules
from idx_signal.signals.calendar import load_holidays

from .convert import days_left, next_open, number, past_trades, short_name, text

# Days on the price chart of a new signal: about three months, and still a bar
# of a few pixels per day on a phone.
CHART_DAYS = 60


def _position(row, past) -> dict:
    """What a new signal and a held position have in common."""
    same = (past["ticker"] == row.ticker) & (past["strategy"] == row.strategy)
    returns = [float(value) for value in past.loc[same, "net_return"].dropna()]
    record = records.summarise(returns)
    quoted = None
    if record is not None and common.quoted_differs(row, record):
        quoted = {"trades": int(row.oos_trades), "average": number(row.mean_net)}
    return {
        "ticker": row.ticker,
        "strategy": row.strategy,
        "rule": rules.name(row.strategy),
        "name": short_name(row.company_name),
        "last_close": number(row.last_close),
        "thin": row.liquidity_label == "thin",
        "record": past_trades(returns),
        "quoted": quoted,
    }


def _signal(row, past, prices) -> dict:
    """A new signal: why it fired, and the days that led up to it."""
    seen = prices[prices["ticker"] == row.ticker]
    params = common.read_params(row.params_json)
    days = seen[seen["close_traded"].notna()].tail(CHART_DAYS)
    parent = rules.BUILT_ON.get(row.strategy, (row.strategy,))[0]
    ratio = rules.volume_ratio(seen) if parent == "volume_spike" and len(seen) else None
    return _position(row, past) | {
        "why": rules.why(row.strategy, params, seen) if len(seen) else "",
        "volume_ratio": ratio,
        "move": number(seen["return_1d"].iloc[-1]) if len(seen) else None,
        "days": [
            {
                "date": f"{day.date:%Y-%m-%d}",
                "close": number(day.close_traded),
                "volume": number(day.volume) or 0,
            }
            for day in days.itertuples()
        ],
    }


def _held(row, past) -> dict:
    """A held position: its result so far, and how long the rule may keep it."""
    return _position(row, past) | {
        "result": number(row.return_to_date),
        "max_days": rules.max_days(row.strategy, common.read_params(row.params_json)),
        "days_left": days_left(row),
        "sold_because": rules.EXIT_REASONS.get(text(row.exit_reason)),
    }


def _finished(row) -> dict:
    """A signal that ended: sold with a result, or never bought."""
    bought = row.status == "closed"
    reason = rules.NOT_FILLED.get(row.not_filled_reason, "not filled")
    return {
        "ticker": row.ticker,
        "strategy": row.strategy,
        "rule": rules.name(row.strategy),
        "ended": f"{row.ended:%Y-%m-%d}",
        "result": number(row.net_return) if bought else None,
        "not_bought": None if bought else reason,
    }


def page(con) -> dict:
    """Everything the page shows. `day` is None before the first digest."""
    day = queries.latest_digest_day(con)
    if day is None:
        return {"day": None}
    rows = queries.today_rows(con, day)
    past = queries.past_returns(con)
    prices = queries.signal_prices(con, day)
    index = queries.index_move(con)
    newest = queries.data_end(con)

    def section(name: str):
        return rows[rows["section"] == name].itertuples()

    return {
        "day": day.isoformat(),
        "next_open": next_open(day, load_holidays()).isoformat(),
        "late": queries.digest_is_late(con, day),
        "prices_until": newest.isoformat() if newest else None,
        "index": index and index | {"date": index["date"].isoformat()},
        "signals": [_signal(row, past, prices) for row in section("new")],
        "to_sell": [_held(row, past) for row in section("exit")],
        "held": [_held(row, past) for row in section("open")],
        "finished": [
            _finished(row) for row in queries.recent_results(con, day).itertuples()
        ],
    }

"""Tests for the evening signal run (`idx signals`) and `idx alert`.

The warehouse here is a small hand-written one: the two mart tables the
loaders read (fct_daily_price, dim_company) plus a snapshot. The dbt fixture
dataset has only eight days, too few for adv20, so every entry would be
rejected by the liquidity estimate and nothing would ever be announced; the
end-to-end test (test_signals_end_to_end.py) covers the real dbt seams.

AAAA is a flat Rp1,000 stock. The toy strategy enters when adj_close spikes
above 1,050 and exits when it dips below 950, so a test "draws" signals by
editing adj_close on chosen rows. dbt is replaced by a fake that records its
calls.
"""

import functools
import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import duckdb
import pandas as pd
import pytest
import responses
from typer.testing import CliRunner

from idx_signal import cli, config
from idx_signal.backtest.strategies import STRATEGIES, Strategy
from idx_signal.signals import run as run_module
from idx_signal.signals import store
from idx_signal.signals.digest import split_messages
from idx_signal.signals.run import (
    SignalsFailed,
    resend_digest,
    run_signals,
    summary_line,
)
from idx_signal.signals.snapshot import SNAPSHOT_COLUMNS
from idx_signal.signals.telegram import TelegramError

runner = CliRunner()

# 30 business days ending Fri 27 Nov 2026 (no IDX holiday in that span).
DAYS = list(pd.bdate_range(end="2026-11-27", periods=30).date)
SNAPSHOT_END = DAYS[22]
ENTRY_ROWS = (24, 28)  # adj_close spikes: entry signals
EXIT_ROWS = (27,)  # adj_close dip: exit signal
PARAMS = {"above": 1050, "below": 950, "hold": 100}


class Toy(Strategy):
    name = "toy"

    def signals(self, prices):
        close = prices["adj_close"]
        entries = (close > self.params["above"]).to_numpy(dtype=bool)
        exits = (close < self.params["below"]).to_numpy(dtype=bool)
        return entries, exits

    def time_stop(self):
        return self.params["hold"]

    def describe_exit(self):
        return f"Exit when the close falls below {self.params['below']}."


@pytest.fixture(autouse=True)
def toy_strategy(monkeypatch):
    # replay and digest share this registry, so both see the toy.
    monkeypatch.setitem(STRATEGIES, "toy", Toy)


class FakeSender:
    """Collects every call's messages; optionally fails on call number `fail_on`."""

    def __init__(self, fail_on: int | None = None):
        self.calls: list[list[str]] = []
        self.fail_on = fail_on

    def __call__(self, messages: list[str]) -> int:
        if self.fail_on is not None and len(self.calls) + 1 == self.fail_on:
            raise TelegramError("Telegram rejected message 1 of 1 (HTTP 500)")
        self.calls.append(list(messages))
        return len(messages)


class FakeDbt:
    def __init__(self, ok: bool = True):
        self.calls = []
        self.ok = ok

    def __call__(self, args, target):
        self.calls.append((args, target))
        return self.ok


def _prices() -> pd.DataFrame:
    rows = []
    for i, day in enumerate(DAYS):
        adj = 1000.0
        if i in ENTRY_ROWS:
            adj = 1100.0
        elif i in EXIT_ROWS:
            adj = 920.0
        for ticker, is_index in (("AAAA", False), ("IHSG", True)):
            rows.append(
                {
                    "ticker": ticker,
                    "date": day,
                    "trading_day_index": i,
                    "open_traded": 1000.0,
                    "close_traded": 1000.0,
                    "adj_open": 1000.0,
                    "adj_high": 1000.0,
                    "adj_low": 1000.0,
                    "adj_close": adj if ticker == "AAAA" else 7000.0,
                    "volume": 2_000_000,
                    "value_traded": 2e9,  # Rp10m position = 0.5% of adv20: deep
                    "has_trade": True,
                    "split_factor_after": 1.0,
                    "is_index": is_index,
                }
            )
    return pd.DataFrame(rows)


def _snapshot() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "data_end": SNAPSHOT_END,
                "strategy": "toy",
                "params_key": "above=1050,below=950,hold=100",
                "params_json": json.dumps(PARAMS),
                "ticker": "AAAA",
                "oos_trades": 20,
                "win_rate": 0.6,
                "mean_net": 0.01,
            }
        ],
        columns=SNAPSHOT_COLUMNS,
    )


def build_warehouse(path, *, snapshot: bool = True, signals_tables: bool = True):
    """Write the marts (and normally a snapshot) into a DuckDB file at `path`."""
    con = duckdb.connect(str(path))
    try:
        prices = _prices()  # noqa: F841 - read by DuckDB via the local name
        companies = pd.DataFrame(  # noqa: F841
            {
                "ticker": ["AAAA"],
                "board": ["Utama"],
                "is_delisted": [False],
                "has_prices": [True],
            }
        )
        con.execute("CREATE SCHEMA marts")
        con.execute("CREATE TABLE marts.fct_daily_price AS SELECT * FROM prices")
        con.execute("CREATE TABLE marts.dim_company AS SELECT * FROM companies")
        if snapshot and signals_tables:
            store.write_snapshot(con, _snapshot(), "run-1")
        elif snapshot:
            # Only the snapshots table: no digests/decisions/positions yet.
            frame = _snapshot()  # noqa: F841
            con.execute("CREATE SCHEMA signals")
            con.execute(
                "CREATE TABLE signals.snapshots AS SELECT data_end, 'run-1' AS "
                "run_id, now()::TIMESTAMP AS created_at, strategy, params_key, "
                "params_json, ticker, oos_trades, win_rate, mean_net FROM frame"
            )
    finally:
        con.close()


@pytest.fixture
def wh(tmp_path):
    """Path of a fresh warehouse file holding the marts and one snapshot."""
    path = tmp_path / "w.duckdb"
    build_warehouse(path)
    return path


def factory(path):
    return lambda: duckdb.connect(str(path))


def run(
    path, *, today=DAYS[-1], send=True, sender=None, dbt=None, target="dev", now=None
):
    return run_signals(
        factory(path),
        today=today,
        send=send,
        sender=sender,
        target=target,
        dbt=dbt or FakeDbt(),
        now=now,
    )


def read(path, sql):
    con = duckdb.connect(str(path))
    try:
        return con.execute(sql).df()
    finally:
        con.close()


def decisions(path):
    return read(
        path,
        "SELECT trading_date, strategy, ticker, kind, snapshot_data_end"
        " FROM signals.decisions ORDER BY trading_date, kind",
    )


def digests(path):
    return read(path, "SELECT * FROM signals.digests ORDER BY trading_date")


# --- run_signals ------------------------------------------------------------


def test_first_run_sends_one_digest_per_pending_day_and_logs_them(wh):
    sender, dbt = FakeSender(), FakeDbt()
    r = run(wh, sender=sender, dbt=dbt)
    pending = DAYS[23:]  # trading days after the snapshot's data_end
    assert r.status == "sent"
    assert r.digests_sent == len(pending) == len(sender.calls)
    logged = digests(wh)
    assert [d.date() for d in logged["trading_date"]] == pending
    # The stored text is exactly what was sent (parts joined back).
    assert logged["text"].tolist() == ["\n".join(c) for c in sender.calls]
    assert logged["message_count"].tolist() == [len(c) for c in sender.calls]
    got = decisions(wh)
    assert [(d.date(), k) for d, k in zip(got.trading_date, got.kind, strict=True)] == [
        (DAYS[24], "entry"),
        (DAYS[27], "exit"),
        (DAYS[28], "entry"),
    ]
    assert (r.new_entries, r.exits) == (2, 1)
    # Entry on day 28 fills on day 29's open and is still held.
    assert r.open_positions == 1
    assert r.vanished == 0
    positions = read(wh, "SELECT * FROM signals.positions ORDER BY signal_date")
    assert positions["status"].tolist() == ["closed", "open"]
    assert dbt.calls == [(["build", "--select", "tag:signals"], "dev")]


def test_rerun_same_evening_sends_nothing(wh):  # [RF 1]
    run(wh, sender=FakeSender())
    before = decisions(wh)
    s2 = FakeSender()
    r = run(wh, sender=s2)
    assert s2.calls == []
    assert r.status == "already_sent"
    assert r.digests_sent == 0
    pd.testing.assert_frame_equal(decisions(wh), before)
    assert len(digests(wh)) == len(DAYS[23:])


def test_two_missed_days_send_two_digests_oldest_first_marked_late(wh):
    run(wh, today=DAYS[27], sender=FakeSender())  # evenings up to day 27 went out
    sender = FakeSender()
    r = run(wh, today=DAYS[29], sender=sender)
    assert r.digests_sent == 2
    first, second = ("\n".join(c) for c in sender.calls)
    assert first.startswith("LATE (for Thu 26 Nov 2026)")  # day 28
    assert "entry open already passed" in first  # the day-28 entry
    assert not second.startswith("LATE")
    assert "Fri 27 Nov 2026" in second
    logged = digests(wh)
    assert [d.date() for d in logged["trading_date"]][-2:] == [DAYS[28], DAYS[29]]
    assert logged["late"].tolist()[-2:] == [True, False]


def test_catch_up_keeps_earlier_days_decisions_frozen(wh):
    """Day 24's sent entry must survive a later change of past prices."""
    run(wh, today=DAYS[25], sender=FakeSender())
    con = duckdb.connect(str(wh))
    # A dividend rewrites past adjusted prices: day 24's spike disappears.
    con.execute(
        "UPDATE marts.fct_daily_price SET adj_close = 1000 WHERE date = ?", [DAYS[24]]
    )
    con.close()
    r = run(wh, today=DAYS[29], sender=FakeSender())
    positions = read(wh, "SELECT * FROM signals.positions ORDER BY signal_date")
    assert positions["signal_date"].dt.date.tolist()[0] == DAYS[24]
    assert r.vanished == 0


def test_telegram_failure_logs_nothing_and_raises(wh):  # [RF 3]
    dbt = FakeDbt()
    with pytest.raises(TelegramError):
        run(wh, sender=FakeSender(fail_on=1), dbt=dbt)
    assert digests(wh).empty
    assert decisions(wh).empty
    assert dbt.calls == []


def test_telegram_failure_midway_keeps_earlier_days_and_leaves_rest_pending(wh):
    with pytest.raises(TelegramError):
        run(wh, sender=FakeSender(fail_on=2))
    assert [d.date() for d in digests(wh)["trading_date"]] == [DAYS[23]]
    sender = FakeSender()
    r = run(wh, sender=sender)  # the next run picks up where it stopped
    assert r.digests_sent == len(DAYS[24:])
    assert "LATE (for" in sender.calls[0][0]


SATURDAY = date(2026, 11, 28)  # the day after DAYS[-1], a Friday


def test_closed_day_is_quiet_once_everything_was_sent(wh, monkeypatch):  # [RF 5]
    run(wh, sender=FakeSender())  # Friday's digest (and the earlier ones) went out
    sender, dbt = FakeSender(), FakeDbt()
    r = run(wh, today=SATURDAY, sender=sender, dbt=dbt)
    assert r.status == "quiet" and "weekend" in r.note
    monkeypatch.setattr(
        run_module, "load_holidays", lambda: {date(2026, 11, 30): "Libur"}
    )
    r = run(wh, today=date(2026, 11, 30), sender=sender, dbt=dbt)  # a Monday
    assert r.status == "quiet" and "holiday" in r.note.lower()
    assert sender.calls == [] and dbt.calls == []


def test_weekend_run_sends_fridays_digest_when_it_was_never_sent(wh):
    run(wh, today=DAYS[28], sender=FakeSender())  # up to Thursday went out
    sender = FakeSender()
    r = run(wh, today=SATURDAY, sender=sender)
    assert r.status == "sent" and r.digests_sent == 1
    # Friday is the newest trading day, so its digest is not late.
    assert not sender.calls[0][0].startswith("LATE")
    assert "Fri 27 Nov 2026" in sender.calls[0][0]
    assert digests(wh)["late"].tolist()[-1] is False


def test_missing_prices_raise_on_weekdays_and_weekends(wh):  # [RF 5]
    sender, dbt = FakeSender(), FakeDbt()
    with pytest.raises(SignalsFailed, match="no prices for 2026-11-30"):
        run(wh, today=date(2026, 11, 30), sender=sender, dbt=dbt)  # a Monday
    with pytest.raises(SignalsFailed, match="no prices for 2026-12-04"):
        run(wh, today=date(2026, 12, 5), sender=sender, dbt=dbt)  # next Saturday
    assert sender.calls == [] and dbt.calls == []
    assert digests(wh).empty


def test_missing_prices_before_seven_next_morning_wait_quietly(wh):
    # Monday 30 Nov has no prices yet at 03:13 on Tuesday: Yahoo is still
    # finishing the day. A later run sends the digest; no alert now.
    sender, dbt = FakeSender(), FakeDbt()
    now = datetime(2026, 12, 1, 3, 13, tzinfo=JAKARTA)
    r = run(wh, today=date(2026, 11, 30), sender=sender, dbt=dbt, now=now)
    assert r.status == "waiting"
    assert "2026-11-30" in r.note and "not in yet" in r.note
    assert sender.calls == [] and dbt.calls == []
    assert digests(wh).empty
    assert summary_line(r).startswith("Signals: no digest yet (")


def test_missing_prices_from_seven_next_morning_still_fail(wh):
    now = datetime(2026, 12, 1, 7, 0, tzinfo=JAKARTA)
    with pytest.raises(SignalsFailed, match="no prices for 2026-11-30"):
        run(wh, today=date(2026, 11, 30), sender=FakeSender(), now=now)


def test_waiting_counts_from_the_oldest_missing_day(wh):
    # Friday 27 Nov is in; Monday and Tuesday are not. At 03:00 on Wednesday
    # Tuesday may still come, but Monday was due on Tuesday at 07:00.
    now = datetime(2026, 12, 2, 3, 0, tzinfo=JAKARTA)
    with pytest.raises(SignalsFailed, match="no prices for 2026-12-01"):
        run(wh, today=date(2026, 12, 1), sender=FakeSender(), now=now)


def test_latest_digest_sent_after_the_next_open_says_so(wh):
    # The entry of Thursday (day 28), in a run so late that Friday's market
    # is already open: not LATE (no newer day has closed), but too late to buy.
    run(wh, today=DAYS[27], sender=FakeSender())
    sender = FakeSender()
    run(wh, today=DAYS[28], sender=sender, now=datetime(2026, 11, 27, 9, 30))
    text = "\n".join(sender.calls[0])
    assert not text.startswith("LATE")
    assert "entry open already passed" in text


def test_latest_digest_sent_before_the_next_open_has_no_such_note(wh):
    run(wh, today=DAYS[27], sender=FakeSender())
    sender = FakeSender()
    run(wh, today=DAYS[28], sender=sender, now=datetime(2026, 11, 27, 7, 19))
    assert "entry open already passed" not in "\n".join(sender.calls[0])


def test_no_snapshot_raises(tmp_path):
    path = tmp_path / "w.duckdb"
    build_warehouse(path, snapshot=False)
    with pytest.raises(SignalsFailed, match="no snapshot"):
        run(path, sender=FakeSender())


def test_no_send_prints_and_records_nothing(wh, capsys):
    dbt = FakeDbt()
    r = run(wh, send=False, sender=None, dbt=dbt)
    out = capsys.readouterr().out
    assert r.status == "printed"
    assert out.count("IDX signals for") == len(DAYS[23:])
    assert "AAAA" in out  # the dev preview shows the digest itself
    assert digests(wh).empty and decisions(wh).empty
    # Positions are derived data: refreshed so dev can inspect fct_signal.
    assert len(read(wh, "SELECT * FROM signals.positions")) == 2
    assert dbt.calls == [(["build", "--select", "tag:signals"], "dev")]


def test_summary_has_counts_not_tickers(wh, capsys):
    r = run(wh, sender=FakeSender())
    line = summary_line(r)
    out = capsys.readouterr().out
    assert "AAAA" not in out  # send mode prints nothing per stock
    assert line == (
        f"Signals: {len(DAYS[23:])} digests sent, 2 new entries, 1 exits, "
        "1 open positions."
    )
    assert "AAAA" not in line


def test_summary_warns_when_announced_entries_vanish(wh):
    run(wh, today=DAYS[25], sender=FakeSender())
    con = duckdb.connect(str(wh))
    # Pretend a digest announced an entry the replay can no longer produce.
    con.execute(
        "INSERT INTO signals.decisions VALUES (?, 'toy', 'ZZZZ', 'entry', ?, now())",
        [DAYS[25], SNAPSHOT_END],
    )
    con.close()
    r = run(wh, sender=FakeSender())
    assert r.vanished == 1
    assert summary_line(r).endswith(
        " WARNING: 1 announced entries missing from the replay (data changed?)."
    )
    assert "ZZZZ" not in summary_line(r)


def test_dbt_failure_raises(wh):
    with pytest.raises(SignalsFailed, match="dbt"):
        run(wh, sender=FakeSender(), dbt=FakeDbt(ok=False))


def test_first_run_on_empty_signals_schema_works(tmp_path):  # [RF 4]
    path = tmp_path / "w.duckdb"
    build_warehouse(path, signals_tables=False)  # no digests/decisions/positions
    r = run(path, sender=FakeSender())
    assert r.status == "sent"
    assert len(digests(path)) == len(DAYS[23:])


def test_resend_uses_stored_text(wh):
    first = FakeSender()
    run(wh, sender=first)
    before_dec, before_dig = decisions(wh), digests(wh)
    again = FakeSender()
    count = resend_digest(factory(wh), DAYS[24], sender=again)
    assert again.calls == [first.calls[1]]  # day 24 was the second digest
    assert count == len(first.calls[1])
    pd.testing.assert_frame_equal(decisions(wh), before_dec)
    pd.testing.assert_frame_equal(digests(wh), before_dig)
    with pytest.raises(SignalsFailed, match="no digest"):
        resend_digest(factory(wh), date(2026, 1, 2), sender=again)


def test_resend_splits_long_stored_text_like_the_original(wh):
    text = "\n".join(f"line {i} " + "x" * 90 for i in range(100))  # > 4,096
    con = duckdb.connect(str(wh))
    store.record_digest(
        con, DAYS[23], pd.DataFrame(columns=store.DECISIONS), text, 3, False
    )
    con.close()
    sender = FakeSender()
    resend_digest(factory(wh), DAYS[23], sender=sender)
    assert sender.calls == [split_messages(text)]
    assert len(sender.calls[0]) > 1


# --- CLI --------------------------------------------------------------------


JAKARTA = ZoneInfo(config.TZ)


def _set_clock(monkeypatch, now):
    monkeypatch.setattr(cli.config, "now_jakarta", lambda: now)


@pytest.fixture
def dev_wh(tmp_path, monkeypatch):
    """The fixture warehouse at the dev path, and dbt faked out."""
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    config.warehouse_path().parent.mkdir(parents=True, exist_ok=True)
    build_warehouse(config.warehouse_path())
    dbt = FakeDbt()
    monkeypatch.setattr(cli, "run_signals", functools.partial(run_signals, dbt=dbt))
    # The evening of the last fixture day, 18:17 in Jakarta.
    _set_clock(monkeypatch, datetime(2026, 11, 27, 18, 17, tzinfo=JAKARTA))
    return config.warehouse_path()


def _fake_telegram(monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET-abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")

    def fake_send(token, chat_id, messages, **kw):
        sent.append(list(messages))
        return len(messages)

    monkeypatch.setattr(cli, "send_messages", fake_send)
    return sent


def test_cli_signals_dev_defaults_to_no_send(dev_wh, monkeypatch):
    sent = _fake_telegram(monkeypatch)
    result = runner.invoke(cli.app, ["signals"])
    assert result.exit_code == 0, result.output
    assert sent == []
    assert "IDX signals for" in result.output
    assert "digests printed" in result.output


def test_cli_signals_prod_defaults_to_send_and_writes_summary(
    dev_wh, monkeypatch, tmp_path
):
    sent = _fake_telegram(monkeypatch)
    monkeypatch.setattr(cli, "_connect_target", lambda t: duckdb.connect(str(dev_wh)))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = runner.invoke(cli.app, ["signals", "--target", "prod"])
    assert result.exit_code == 0, result.output
    assert len(sent) == len(DAYS[23:])
    assert "AAAA" not in result.output and "SECRET" not in result.output
    line = result.output.strip().splitlines()[-1]
    assert re.fullmatch(
        r"Signals: \d+ digests sent, \d+ new entries, \d+ exits, \d+ open positions\.",
        line,
    )
    assert summary.read_text() == line + "\n"


def test_cli_signals_send_without_credentials_fails_before_sending(dev_wh):
    result = runner.invoke(cli.app, ["signals", "--send"])
    assert result.exit_code == 1
    assert "TELEGRAM_BOT_TOKEN" in result.output
    assert digests(dev_wh).empty


def test_cli_signals_telegram_failure_exits_1_without_token(dev_wh, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET-abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")

    def failing(token, chat_id, messages, **kw):
        raise TelegramError("Telegram rejected message 1 of 1 (HTTP 500)")

    monkeypatch.setattr(cli, "send_messages", failing)
    result = runner.invoke(cli.app, ["signals", "--send"])
    assert result.exit_code == 1
    assert "HTTP 500" in result.output
    assert "SECRET" not in result.output and "AAAA" not in result.output
    assert digests(dev_wh).empty


def test_cli_signals_stale_exits_1_with_note(dev_wh):
    result = runner.invoke(cli.app, ["signals", "--date", "2026-11-30"])
    assert result.exit_code == 1
    assert "no prices for 2026-11-30" in result.output
    assert "Traceback" not in result.output


def test_cli_signals_waits_quietly_for_late_prices(dev_wh, monkeypatch):
    sent = _fake_telegram(monkeypatch)
    _set_clock(monkeypatch, datetime(2026, 12, 1, 3, 13, tzinfo=JAKARTA))
    result = runner.invoke(cli.app, ["signals", "--send"])
    assert result.exit_code == 0, result.output
    assert "no digest yet" in result.output and "2026-11-30" in result.output
    assert sent == []


def test_cli_late_run_after_midnight_covers_the_previous_evening(dev_wh, monkeypatch):
    # The bug: at 05:11 "today" was the new date, which has no prices yet.
    sent = _fake_telegram(monkeypatch)
    _set_clock(monkeypatch, datetime(2026, 11, 28, 5, 11, tzinfo=JAKARTA))
    result = runner.invoke(cli.app, ["signals", "--send"])
    assert result.exit_code == 0, result.output
    assert "Fri 27 Nov 2026" in sent[-1][0]
    assert not sent[-1][0].startswith("LATE")
    assert sent[-2][0].startswith("LATE (for Thu 26 Nov 2026)")


def test_cli_passes_the_clock_unless_a_date_is_given(dev_wh, monkeypatch):
    seen = []

    def fake_run(connect, **kwargs):
        seen.append((kwargs["today"], kwargs["now"]))
        return run_module.RunSummary(status="quiet", note="x")

    monkeypatch.setattr(cli, "run_signals", fake_run)
    now = datetime(2026, 11, 28, 5, 11, tzinfo=JAKARTA)
    _set_clock(monkeypatch, now)
    runner.invoke(cli.app, ["signals"])
    runner.invoke(cli.app, ["signals", "--date", "2026-11-26"])
    assert seen == [(DAYS[-1], now), (DAYS[28], None)]


def test_cli_signals_holiday_is_quiet(dev_wh, monkeypatch, tmp_path):
    _fake_telegram(monkeypatch)
    assert runner.invoke(cli.app, ["signals", "--send"]).exit_code == 0
    monkeypatch.setattr(
        run_module, "load_holidays", lambda: {date(2026, 11, 30): "Libur"}
    )
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = runner.invoke(cli.app, ["signals", "--date", "2026-11-30"])
    assert result.exit_code == 0, result.output
    assert "IDX holiday" in result.output
    assert "IDX holiday" in summary.read_text()


def test_cli_resend_sends_stored_text(dev_wh, monkeypatch):
    sent = _fake_telegram(monkeypatch)
    assert runner.invoke(cli.app, ["signals", "--send"]).exit_code == 0
    first = list(sent)
    sent.clear()
    result = runner.invoke(
        cli.app, ["signals", "--resend", "--send", "--date", DAYS[24].isoformat()]
    )
    assert result.exit_code == 0, result.output
    assert sent == [first[1]]
    assert "AAAA" not in result.output


def test_cli_resend_needs_a_date(dev_wh):
    result = runner.invoke(cli.app, ["signals", "--resend"])
    assert result.exit_code != 0
    # On GitHub Actions Typer colours its error box, and the colour codes can
    # split "--date"; strip them (ESC [ ... m) before looking for the text.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--date" in plain


TOKEN = "123:SECRET-abc"
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


@responses.activate
def test_alert_never_exits_nonzero_and_hides_token(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")
    responses.add(responses.POST, URL, json={"ok": False}, status=500)
    result = runner.invoke(cli.app, ["alert", "--reason", "fetch failed"])
    assert result.exit_code == 0
    assert "HTTP 500" in result.output
    assert "SECRET" not in result.output

    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    result = runner.invoke(cli.app, ["alert", "--reason", "fetch failed"])
    assert result.exit_code == 0
    assert "TELEGRAM_BOT_TOKEN" in result.output


@responses.activate
def test_alert_sends_escaped_reason(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    result = runner.invoke(cli.app, ["alert", "--reason", "dbt <test> failed"])
    assert result.exit_code == 0, result.output
    body = json.loads(responses.calls[0].request.body)
    assert body["text"] == (
        "⚠️ Daily job failed: dbt &lt;test&gt; failed. Today's digest may be "
        "missing or incomplete. See the GitHub run."
    )


@responses.activate
def test_alert_can_say_the_digest_is_not_affected(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100")
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    result = runner.invoke(
        cli.app, ["alert", "--reason", "trial tracking", "--digest-ok"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(responses.calls[0].request.body)["text"] == (
        "⚠️ Daily job failed: trial tracking. The signal digest is not affected. "
        "See the GitHub run."
    )


def test_run_module_default_dbt_builds_the_signals_tag(monkeypatch):
    calls = []
    monkeypatch.setattr(run_module, "ensure_packages", lambda: calls.append("deps"))
    monkeypatch.setattr(
        run_module, "run_dbt", lambda args, target: calls.append((args, target)) or True
    )
    assert run_module.build_with_packages(["build"], "prod")
    assert calls == ["deps", (["build"], "prod")]


def test_first_evening_before_any_pending_day_says_so(wh):
    # Today is the snapshot's own day: no trading day after it yet.
    r = run(wh, today=SNAPSHOT_END, sender=FakeSender())
    assert r.status == "already_sent"
    assert r.note == "first digest comes after the next trading day"
    assert "None" not in summary_line(r)


def test_rerun_note_names_the_last_sent_day(wh):
    run(wh, sender=FakeSender())
    r = run(wh, sender=FakeSender())
    assert r.note == f"the digest for {DAYS[-1]} was already sent"


def test_catch_up_logs_no_pandas_warnings(wh, recwarn):
    run(wh, sender=FakeSender())
    assert [str(w.message) for w in recwarn] == []


def test_cli_resend_without_send_prints_and_says_printed(dev_wh, monkeypatch):
    _fake_telegram(monkeypatch)
    assert runner.invoke(cli.app, ["signals", "--send"]).exit_code == 0
    result = runner.invoke(
        cli.app, ["signals", "--resend", "--date", DAYS[24].isoformat()]
    )
    assert result.exit_code == 0, result.output
    assert f"Printed the stored digest for {DAYS[24]} (1 messages)" in result.output
    assert "Resent" not in result.output


def test_cli_unexpected_error_hides_its_text(dev_wh, monkeypatch):
    def boom(*args, **kwargs):
        raise ValueError("bad value for AAAA on 2026-11-27")

    monkeypatch.setattr(cli, "run_signals", boom)
    result = runner.invoke(cli.app, ["signals"])
    assert result.exit_code == 1
    assert result.output.strip() == (
        "idx signals failed (ValueError); details hidden (they may contain data)."
    )
    assert "AAAA" not in result.output


def test_empty_newer_snapshot_stops_new_entries_but_not_exits(wh):
    # A backtest on day 25's data qualified no pair: an empty snapshot. The
    # day-28 spike is no longer any snapshot's entry, while the day-24
    # position (opened under the first snapshot) still exits on day 27.
    con = duckdb.connect(str(wh))
    empty = _snapshot().iloc[0:0]
    store.write_snapshot(con, empty, "run-2", data_end=DAYS[25])
    con.close()
    sender = FakeSender()
    r = run(wh, sender=sender)
    got = decisions(wh)
    assert [(d.date(), k) for d, k in zip(got.trading_date, got.kind, strict=True)] == [
        (DAYS[24], "entry"),
        (DAYS[27], "exit"),
    ]
    assert (r.new_entries, r.exits, r.open_positions) == (1, 1, 0)
    # From day 26 on, the digest names the empty snapshot as the one in force.
    assert "Snapshot: Mon 23 Nov 2026" in "\n".join(sender.calls[-1])


def test_catch_up_day_does_not_force_close_a_stock_still_trading_then(wh):
    # dim_company says AAAA is delisted today, yet it traded on every day
    # being caught up. As of each of those days it was not delisted, so the
    # day-24 position must not be force-closed at the first replay's last
    # close; it exits on its day-27 rule exit as normal.
    con = duckdb.connect(str(wh))
    con.execute("UPDATE marts.dim_company SET is_delisted = true")
    con.close()
    sender = FakeSender()
    run(wh, sender=sender)
    got = decisions(wh)
    assert [(d.date(), k) for d, k in zip(got.trading_date, got.kind, strict=True)] == [
        (DAYS[24], "entry"),
        (DAYS[27], "exit"),
        (DAYS[28], "entry"),
    ]
    assert "forced exit" not in "\n".join(m for c in sender.calls for m in c)


def test_delisted_as_of_keeps_only_stocks_that_had_stopped_trading():
    frames = {
        "GONE": pd.DataFrame({"date": DAYS[:10]}),  # last traded on day 9
        "LIVE": pd.DataFrame({"date": DAYS[:21]}),  # trades on day 20
        "FINE": pd.DataFrame({"date": DAYS[:21]}),  # not delisted at all
    }
    delisted = {"GONE", "LIVE", "ABSENT"}
    assert run_module.delisted_as_of(frames, delisted, DAYS[20]) == {"GONE"}
    assert run_module.delisted_as_of(frames, delisted, DAYS[25]) == {"GONE", "LIVE"}


def test_cli_quiet_day_needs_no_telegram_secrets(dev_wh, monkeypatch):
    # A Saturday with every digest already sent: nothing to send, so missing
    # secrets do not fail the run (they are read only when one goes out).
    _fake_telegram(monkeypatch)
    assert runner.invoke(cli.app, ["signals", "--send"]).exit_code == 0
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    result = runner.invoke(cli.app, ["signals", "--send", "--date", "2026-11-28"])
    assert result.exit_code == 0, result.output
    assert "no digest tonight" in result.output


def test_summary_line_says_digest_or_digests():
    one = run_module.RunSummary(status="sent", digests_sent=1)
    assert summary_line(one).startswith("Signals: 1 digest sent, ")
    two = run_module.RunSummary(status="sent", digests_sent=2)
    assert summary_line(two).startswith("Signals: 2 digests sent, ")
    printed = run_module.RunSummary(status="printed", digests_printed=1)
    assert summary_line(printed).startswith("Signals: 1 digest printed (not sent), ")


# --- dashboard deep links ---------------------------------------------------


def test_run_signals_passes_dashboard_url_into_the_digest(wh):
    sender = FakeSender()
    run_signals(
        factory(wh),
        today=DAYS[-1],
        send=True,
        sender=sender,
        target="dev",
        dbt=FakeDbt(),
        dashboard_url="https://dash.example.app",
    )
    text = "\n".join("\n".join(c) for c in sender.calls)  # every day's digest
    assert 'href="https://dash.example.app/stock?ticker=AAAA&amp;strategy=' in text
    # The stored text is what was sent, links included (--resend reuses it).
    stored = digests(wh)["text"].tolist()
    assert stored == ["\n".join(c) for c in sender.calls]


def test_run_signals_without_dashboard_url_has_no_links(wh):
    sender = FakeSender()
    run(wh, sender=sender)
    assert all("<a href" not in "\n".join(c) for c in sender.calls)


def test_cli_dashboard_url_env_adds_links(dev_wh, monkeypatch):
    monkeypatch.setenv("DASHBOARD_URL", "https://dash.example.app/")
    result = runner.invoke(cli.app, ["signals"])
    assert result.exit_code == 0, result.output
    assert 'href="https://dash.example.app/stock?ticker=AAAA' in result.output
    assert "DASHBOARD_URL ignored" not in result.output


@pytest.mark.parametrize("value", ["", "   "])
def test_cli_blank_dashboard_url_is_unset_without_warning(dev_wh, monkeypatch, value):
    monkeypatch.setenv("DASHBOARD_URL", value)
    result = runner.invoke(cli.app, ["signals"])
    assert result.exit_code == 0, result.output
    assert "<a href" not in result.output
    assert "DASHBOARD_URL ignored" not in result.output


@pytest.mark.parametrize(
    "value", ["dash.example.app", "javascript:alert(1)", "http://x.app", "ftp://x"]
)
def test_cli_bad_dashboard_url_is_ignored_with_one_warning(dev_wh, monkeypatch, value):
    monkeypatch.setenv("DASHBOARD_URL", value)
    result = runner.invoke(cli.app, ["signals"])
    assert result.exit_code == 0, result.output
    assert "<a href" not in result.output
    assert result.output.count("DASHBOARD_URL ignored: must start with https://") == 1


def test_only_an_empty_snapshot_sends_a_quiet_digest(tmp_path):
    # The first backtest qualified no pair at all.
    path = tmp_path / "w.duckdb"
    build_warehouse(path, snapshot=False)
    with duckdb.connect(str(path)) as con:
        empty = _snapshot().iloc[0:0]
        store.write_snapshot(con, empty, "run-1", data_end=DAYS[-2])
    sender = FakeSender()
    assert run(path, sender=sender).new_entries == 0
    assert "No new signals." in "\n".join(sender.calls[0])

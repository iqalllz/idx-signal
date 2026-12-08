"""Tests for the Telegram client. No real network: `responses` fakes it.

TOKEN contains the word SECRET so every test can check it never leaks.
"""

import json

import pytest
import requests
import responses

from idx_signal.signals import telegram
from idx_signal.signals.telegram import TelegramError

TOKEN = "123:SECRET-abc"
CHAT = "-100999"
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


def no_sleep(_seconds):
    """Stand-in for time.sleep so tests never wait."""


def chain(err):
    """Every exception reachable from `err` through cause/context links."""
    seen = []
    while err is not None:
        seen.append(err)
        err = err.__cause__ or err.__context__
    return seen


@responses.activate
def test_sends_in_order_with_html():
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    sent = telegram.send_messages(TOKEN, CHAT, ["<b>one</b>", "two"], sleep=no_sleep)
    assert sent == 2
    bodies = [json.loads(c.request.body) for c in responses.calls]
    assert [b["text"] for b in bodies] == ["<b>one</b>", "two"]
    assert bodies[0]["chat_id"] == CHAT
    assert bodies[0]["parse_mode"] == "HTML"
    assert bodies[0]["disable_web_page_preview"] is True


@responses.activate
def test_http_error_has_no_token():
    responses.add(responses.POST, URL, json={"ok": False}, status=400)
    with pytest.raises(TelegramError) as e:
        telegram.send_messages(TOKEN, CHAT, ["a"], sleep=no_sleep)
    assert str(e.value) == "Telegram rejected message 1 of 1 (HTTP 400)"
    assert "SECRET" not in repr(e.value)
    assert e.value.__cause__ is None
    assert e.value.__context__ is None


@responses.activate
def test_ok_false_with_200_is_rejected():
    responses.add(responses.POST, URL, json={"ok": False}, status=200)
    with pytest.raises(TelegramError, match="rejected message 1 of 1 .HTTP 200"):
        telegram.send_messages(TOKEN, CHAT, ["a"], sleep=no_sleep)


@responses.activate
def test_network_error_has_no_token():
    # The ConnectionError text includes the URL, so it includes the token.
    responses.add(responses.POST, URL, body=requests.ConnectionError(f"boom {URL}"))
    with pytest.raises(TelegramError) as e:
        telegram.send_messages(TOKEN, CHAT, ["a"], sleep=no_sleep)
    assert str(e.value) == "Telegram unreachable (ConnectionError)"
    for err in chain(e.value):
        assert "SECRET" not in str(err) and "SECRET" not in repr(err)
    assert e.value.__cause__ is None
    assert e.value.__context__ is None


@responses.activate
def test_429_retried_once():
    responses.add(
        responses.POST,
        URL,
        json={"ok": False, "parameters": {"retry_after": 3}},
        status=429,
    )
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    waits = []
    sent = telegram.send_messages(TOKEN, CHAT, ["a"], sleep=waits.append)
    assert sent == 1
    assert waits == [3]
    assert len(responses.calls) == 2


@responses.activate
def test_429_wait_is_capped_at_30_seconds():
    responses.add(
        responses.POST,
        URL,
        json={"ok": False, "parameters": {"retry_after": 500}},
        status=429,
    )
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    waits = []
    telegram.send_messages(TOKEN, CHAT, ["a"], sleep=waits.append)
    assert waits == [30]


@responses.activate
def test_second_429_raises():
    body = {"ok": False, "parameters": {"retry_after": 1}}
    responses.add(responses.POST, URL, json=body, status=429)
    responses.add(responses.POST, URL, json=body, status=429)
    with pytest.raises(TelegramError, match="HTTP 429") as e:
        telegram.send_messages(TOKEN, CHAT, ["a"], sleep=no_sleep)
    assert len(responses.calls) == 2  # one retry only
    assert "SECRET" not in str(e.value)


def test_missing_env_raises_clear_error(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    with pytest.raises(TelegramError, match="Telegram is not configured"):
        telegram.credentials_from_env()


def test_credentials_read_from_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    assert telegram.credentials_from_env() == (TOKEN, CHAT)


@responses.activate
@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [("5", 5.0), ("soon", 1), (None, 1), (float("nan"), 1), (-3, 1)],
)
def test_429_odd_retry_after_falls_back_to_default(retry_after, expected):
    body = {"ok": False, "parameters": {"retry_after": retry_after}}
    responses.add(responses.POST, URL, body=json.dumps(body), status=429)
    responses.add(responses.POST, URL, json={"ok": True}, status=200)
    waits = []
    telegram.send_messages(TOKEN, CHAT, ["a"], sleep=waits.append)
    assert waits == [expected]

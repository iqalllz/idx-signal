"""Send the evening digest to one private Telegram group (Bot API).

Security is the point of this module: the bot token is part of the request
URL, and `requests` puts the URL into its exception messages. So no error
raised here may carry the original exception. We keep only its class name,
and we raise *outside* the `except` block so Python does not attach it as
`__context__` either.
"""

import math
import os
import time
from collections.abc import Callable

import requests

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
REQUEST_TIMEOUT_S = 20
MAX_RETRY_WAIT_S = 30
DEFAULT_RETRY_WAIT_S = 1  # used if a 429 body has no retry_after


class TelegramError(RuntimeError):
    """A Telegram problem. The message never contains the token or the URL."""


def credentials_from_env() -> tuple[str, str]:
    """Return (bot token, chat id) from the environment."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise TelegramError(
            "Telegram is not configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID"
        )
    return token, chat_id


def _post(
    session: requests.Session, url: str, payload: dict
) -> tuple[requests.Response | None, str | None]:
    """POST once. Return (response, None) or (None, exception class name).

    The exception is swallowed here on purpose: only its class name leaves
    this function, so the caller can raise a clean error.
    """
    try:
        return session.post(url, json=payload, timeout=REQUEST_TIMEOUT_S), None
    except requests.RequestException as exc:
        return None, type(exc).__name__


def _retry_after(response: requests.Response) -> float:
    """Seconds Telegram asks us to wait, capped so a run cannot hang."""
    # float() inside the try: a string, null or other odd value in the body
    # must fall back to the default, not crash the run with a TypeError.
    try:
        wait = float(response.json()["parameters"]["retry_after"])
    except (ValueError, KeyError, TypeError):
        wait = DEFAULT_RETRY_WAIT_S
    if not math.isfinite(wait) or wait < 0:  # NaN or negative: sleep() would fail
        wait = DEFAULT_RETRY_WAIT_S
    return min(wait, MAX_RETRY_WAIT_S)


def _accepted(response: requests.Response) -> bool:
    """True for a 2xx answer whose JSON body says ok."""
    if not response.ok:
        return False
    try:
        return response.json().get("ok") is True
    except (ValueError, AttributeError):
        return False


def send_messages(
    token: str,
    chat_id: str,
    messages: list[str],
    *,
    session: requests.Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Send each message in order; return how many were sent.

    On HTTP 429 we wait what Telegram asks (at most 30 s) and retry once.
    Anything else that goes wrong raises TelegramError.
    """
    session = session or requests.Session()
    url = API_URL.format(token=token)
    total = len(messages)

    for number, text in enumerate(messages, start=1):
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        response, error_name = _post(session, url, payload)

        if response is not None and response.status_code == 429:
            sleep(_retry_after(response))
            response, error_name = _post(session, url, payload)

        # Raised out here, not inside `except`, so there is no __context__.
        if response is None:
            raise TelegramError(f"Telegram unreachable ({error_name})")
        if not _accepted(response):
            raise TelegramError(
                f"Telegram rejected message {number} of {total} "
                f"(HTTP {response.status_code})"
            )
    return total

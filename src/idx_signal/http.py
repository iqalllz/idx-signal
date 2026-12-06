"""A polite HTTP client for IDX endpoints.

Rules, in plain words:
- Say who we are (honest User-Agent); never pretend to be a browser.
- Wait at least IDX_MIN_INTERVAL_S between requests.
- Retry connection errors and 5xx a few times, backing off 2, 4, 8 seconds.
- If the site says 403, or answers 200 with a non-JSON page (a bot
  challenge), stop. That means "blocked"; we do not work around it.
"""

import time
from collections.abc import Callable
from typing import Any

import requests

from idx_signal import config

REQUEST_TIMEOUT_S = 30

# Monotonic time of the most recent request; None until the first one.
_last_call: float | None = None


class SourceBlocked(RuntimeError):
    """The source refused us or served a challenge page instead of data."""


def _reset_rate_limit() -> None:
    """Forget the last call time. Tests use this to start from a clean slate."""
    global _last_call
    _last_call = None


def _wait_for_interval(sleep: Callable[[float], None]) -> None:
    """Pause so that requests are at least IDX_MIN_INTERVAL_S apart."""
    if _last_call is None:
        return
    remaining = config.IDX_MIN_INTERVAL_S - (time.monotonic() - _last_call)
    if remaining > 0:
        sleep(remaining)


def _blocked(url: str, reason: str) -> SourceBlocked:
    return SourceBlocked(
        f"{url} looks blocked ({reason}); "
        "use the manual seed in seeds/ — see docs/sources.md"
    )


def _is_retryable(error: requests.RequestException) -> bool:
    """Retry connection problems and 5xx; a 4xx (e.g. 404) will not fix itself."""
    if isinstance(error, requests.HTTPError):
        return error.response is not None and error.response.status_code >= 500
    return isinstance(error, (requests.ConnectionError, requests.Timeout))


def _fetch_once(url: str, params: dict | None) -> Any:
    """Make one request and return parsed JSON, or raise.

    Raises SourceBlocked for 403 / non-JSON 200, and requests exceptions
    (HTTPError for 5xx, ConnectionError, ...) which the caller may retry.
    """
    response = requests.get(
        url,
        params=params,
        headers={"User-Agent": config.USER_AGENT},
        timeout=REQUEST_TIMEOUT_S,
    )
    if response.status_code == 403:
        raise _blocked(url, "HTTP 403")
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "")
    if "application/json" not in content_type.lower():
        raise _blocked(url, f"expected JSON but got Content-Type '{content_type}'")
    return response.json()


def polite_get(
    url: str,
    params: dict | None = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET `url` and return parsed JSON, politely.

    `sleep` is injectable so tests can run instantly and record the delays.
    """
    global _last_call
    attempt = 0
    while True:
        _wait_for_interval(sleep)
        try:
            return _fetch_once(url, params)
        except requests.RequestException as error:
            # SourceBlocked is not a RequestException, so it passes straight up.
            if not _is_retryable(error) or attempt >= config.MAX_RETRIES:
                raise
            attempt += 1
            sleep(2**attempt)  # 2, 4, 8 seconds
        finally:
            _last_call = time.monotonic()

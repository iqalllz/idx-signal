"""Tests for the polite HTTP client. No real network: `responses` fakes it."""

import pytest
import requests
import responses

from idx_signal import http

URL = "https://example.test/api"


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    """Each test starts as if no request has been made yet."""
    http._reset_rate_limit()


@pytest.fixture
def sleeps():
    """A fake sleep that records delays instead of waiting."""
    recorded = []
    return recorded


def make_sleep(recorded):
    return recorded.append


@responses.activate
def test_returns_json(sleeps):
    responses.add(responses.GET, URL, json={"ok": 1}, status=200)
    assert http.polite_get(URL, sleep=make_sleep(sleeps)) == {"ok": 1}
    assert responses.calls[0].request.headers["User-Agent"].startswith("idx-signal/")


@responses.activate
def test_403_raises_source_blocked(sleeps):
    responses.add(responses.GET, URL, status=403)
    with pytest.raises(http.SourceBlocked, match="seeds/"):
        http.polite_get(URL, sleep=make_sleep(sleeps))


@responses.activate
def test_html_200_raises_source_blocked(sleeps):
    responses.add(
        responses.GET,
        URL,
        body="<html>challenge</html>",
        status=200,
        content_type="text/html",
    )
    with pytest.raises(http.SourceBlocked, match=URL):
        http.polite_get(URL, sleep=make_sleep(sleeps))


@responses.activate
def test_retries_5xx_then_succeeds(sleeps):
    responses.add(responses.GET, URL, status=500)
    responses.add(responses.GET, URL, status=500)
    responses.add(responses.GET, URL, json={"ok": 1}, status=200)
    assert http.polite_get(URL, sleep=make_sleep(sleeps)) == {"ok": 1}
    assert 2 in sleeps and 4 in sleeps


@responses.activate
def test_gives_up_after_max_retries(sleeps):
    for _ in range(4):
        responses.add(responses.GET, URL, status=500)
    with pytest.raises(requests.HTTPError):
        http.polite_get(URL, sleep=make_sleep(sleeps))
    assert len(responses.calls) == 4
    assert [s for s in sleeps if s >= 2] == [2, 4, 8]

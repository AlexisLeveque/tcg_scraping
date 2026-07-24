"""HttpClient header tests: we present a coherent, current browser header set."""

from __future__ import annotations

import requests

from scraper.http import DEFAULT_HEADERS, HttpClient


def test_session_sends_browser_headers():
    """The shared session must send a coherent Firefox-style navigation header
    set — a modern UA plus Accept / Accept-Language / Sec-Fetch-* — not the bare
    default that made us look like an obvious script."""
    client = HttpClient()
    headers = client.session.headers

    assert "Firefox/143.0" in headers["User-Agent"]
    # French-first, because every target retailer is French.
    assert headers["Accept-Language"].startswith("fr-FR")
    assert "text/html" in headers["Accept"]
    assert headers["Sec-Fetch-Mode"] == "navigate"


def test_accept_encoding_left_to_requests():
    """We must NOT pin Accept-Encoding: requests advertises only the codecs it
    can actually decode, so forcing e.g. brotli here would corrupt response.text
    when the brotli library is absent. Assert we leave requests' own value alone."""
    assert "Accept-Encoding" not in DEFAULT_HEADERS
    assert (
        HttpClient().session.headers["Accept-Encoding"]
        == requests.Session().headers["Accept-Encoding"]
    )


def test_user_agent_override_still_applies():
    """The user_agent kwarg still wins, and the rest of the header set stays."""
    client = HttpClient(user_agent="custom/1.0")
    assert client.session.headers["User-Agent"] == "custom/1.0"
    assert client.session.headers["Sec-Fetch-Mode"] == "navigate"

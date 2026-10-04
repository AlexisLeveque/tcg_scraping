"""The hashcash proof-of-work solver, and its round trip inside HttpClient.get.

The cookie below is a real one, captured from uchotaku.com on 2026-10-04 — the
first site behind this challenge (see scraper/hashcash.py).
"""

from __future__ import annotations

import base64
import hashlib

import pytest

from scraper import hashcash
from scraper.http import HttpClient

REAL_COOKIE = (
    "ZmE4YmU5NDE5NTljMGZmYjYyNDRlZjUwMjFhYzliMWQ0NTYxMWI4M2ZhOGQyOTQ4N2U1YmJh"
    "NTdiOWIxM2NiNw==:YTo1NDEwfDE3OTExMzg0OTh8THp3R0JISGdkYHdGS2VHdE5gQWxoV0t2"
    "X3ZuXURnQnl8MQ=="
)


def _cookie(payload: str) -> str:
    return "c2ln:" + base64.b64encode(payload.encode()).decode()


def test_parse_real_cookie():
    challenge = hashcash.parse_cookie(REAL_COOKIE)
    assert challenge.prefix == "a:5410|1791138498|LzwGBHHgd`wFKeGtN`AlhWKv_vn]DgBy|1"
    assert challenge.level == 1
    assert not challenge.interactive


def test_parse_url_encoded_or_quoted_cookie():
    from urllib.parse import quote
    expected = hashcash.parse_cookie(REAL_COOKIE).prefix
    assert hashcash.parse_cookie(quote(REAL_COOKIE, safe="")).prefix == expected
    assert hashcash.parse_cookie(f'"{REAL_COOKIE}"').prefix == expected


def test_parse_rejects_garbage():
    with pytest.raises(hashcash.HashcashError):
        hashcash.parse_cookie("no-colon-here")


def test_solve_finds_the_first_valid_counter():
    prefix = hashcash.parse_cookie(REAL_COOKIE).prefix
    solution = hashcash.solve(prefix)

    assert solution.startswith(prefix)
    n = int(solution[len(prefix):])
    assert hashlib.sha256(solution.encode()).hexdigest().startswith("0000")
    # The first one, as the page's own loop would post.
    assert not any(
        hashlib.sha256((prefix + str(k)).encode()).hexdigest().startswith("0000")
        for k in range(n)
    )


def test_solve_gives_up():
    with pytest.raises(hashcash.HashcashError):
        hashcash.solve("x", difficulty="0000000000", max_attempts=10)


def test_headers_non_interactive():
    challenge = hashcash.parse_cookie(REAL_COOKIE)
    headers = hashcash.submit_headers(
        challenge, challenge.prefix + "7", url="https://shop.example/a?b=1", solve_ms=0
    )
    assert base64.b64decode(headers["X-Hashcash-Solution"]).decode() == challenge.prefix + "7"
    assert headers["X-Hashcash-Solve-Ms"] == "1"
    assert headers["X-Interactive"] == ""
    assert headers["X-Hashcash-Host"] == "shop.example"
    assert "wd=0" in headers["X-Hashcash-Env"]
    # A same-origin fetch, not a page navigation.
    assert headers["Origin"] == "https://shop.example"
    assert headers["Sec-Fetch-Mode"] == "cors"


def test_headers_interactive_level_posts_the_payload_answer():
    """At level >= 2 the page shows a checkbox whose posted value is field 4."""
    challenge = hashcash.parse_cookie(_cookie("a:1|2|rnd|2|k9Zq"))
    assert challenge.interactive
    headers = hashcash.submit_headers(challenge, "s", url="https://h/", solve_ms=5)
    assert headers["X-Interactive"] == "k9Zq"


def test_submit_url_is_on_the_challenged_host():
    assert hashcash.submit_url("https://shop.example/wp-json/x?y=1") == (
        "https://shop.example/__challenge"
    )


# --- the round trip in HttpClient.get -------------------------------------


class _Resp:
    def __init__(self, status: int, cookies: dict | None = None, text: str = ""):
        self.status_code = status
        self.cookies = cookies or {}
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Session:
    """Scripted GET answers; records every call."""

    def __init__(self, gets: list[_Resp], post_status: int = 200):
        self.headers = {"User-Agent": "UA/1"}
        self._gets = list(gets)
        self._post_status = post_status
        self.calls: list[tuple] = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url))
        return self._gets.pop(0)

    def post(self, url, headers=None, **kwargs):
        self.calls.append(("POST", url, headers))
        return _Resp(self._post_status)


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.waits: list[float] = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


def _client(monkeypatch, session) -> tuple[HttpClient, _Clock]:
    clock = _Clock()
    monkeypatch.setattr("scraper.http.time", clock)
    client = HttpClient(rate_limit_delay=0)
    client._local.session = session
    return client, clock


CHALLENGE = _Resp(403, {"_hcc": REAL_COOKIE}, "Checking your browser...")


def test_get_solves_then_retries(monkeypatch):
    session = _Session([CHALLENGE, _Resp(200, text="[]")])
    client, clock = _client(monkeypatch, session)

    resp = client.get("https://shop.example/wp-json/p?x=1")

    assert resp.text == "[]"
    assert [c[:2] for c in session.calls] == [
        ("GET", "https://shop.example/wp-json/p?x=1"),
        ("POST", "https://shop.example/__challenge"),
        ("GET", "https://shop.example/wp-json/p?x=1"),
    ]
    posted = base64.b64decode(session.calls[1][2]["X-Hashcash-Solution"]).decode()
    assert hashlib.sha256(posted.encode()).hexdigest().startswith("0000")
    assert "ua=UA%2F1" in session.calls[1][2]["X-Hashcash-Env"]
    # Never faster than the page itself submits.
    assert sum(clock.waits) >= hashcash.MIN_DELAY


def test_unchallenged_get_is_untouched(monkeypatch):
    session = _Session([_Resp(200, text="ok")])
    client, clock = _client(monkeypatch, session)

    assert client.get("https://shop.example/").text == "ok"
    assert [c[0] for c in session.calls] == ["GET"]
    assert clock.waits == []


def test_plain_403_is_not_a_challenge(monkeypatch):
    session = _Session([_Resp(403)])
    client, _ = _client(monkeypatch, session)

    with pytest.raises(RuntimeError, match="403"):
        client.get("https://shop.example/")
    assert [c[0] for c in session.calls] == ["GET"]


def test_refused_answer_fails_loudly(monkeypatch):
    session = _Session([CHALLENGE], post_status=403)
    client, _ = _client(monkeypatch, session)

    with pytest.raises(hashcash.HashcashError, match="refused"):
        client.get("https://shop.example/")


def test_still_challenged_after_solving_fails_loudly(monkeypatch):
    """Solved once per call, never looped: a second wall is an alarm, not a retry."""
    session = _Session([CHALLENGE, CHALLENGE])
    client, _ = _client(monkeypatch, session)

    with pytest.raises(hashcash.HashcashError, match="still challenged"):
        client.get("https://shop.example/")
    assert [c[0] for c in session.calls] == ["GET", "POST", "GET"]

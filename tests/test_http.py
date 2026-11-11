"""HttpClient tests: the browser header set, and the per-host rate limit.

The throttling tests matter because the runner scrapes several sites at once
(see :mod:`scraper.runner`): the limit has to stay strict *per retailer* while
no longer making unrelated retailers queue behind each other.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from unittest import mock
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
from urllib3.util.retry import Retry

from scraper.base import BaseScraper
from scraper.http import DEFAULT_HEADERS, HttpClient, ImpersonateUnavailable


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


# --- per-host rate limiting ------------------------------------------------


class _FakeClock:
    """A stand-in for the ``time`` module, recording the waits asked of it.

    Patched in as ``scraper.http.time`` — i.e. rebinding that *name in that
    module*, never `time.sleep` itself. Patching the real function would be
    process-wide: every thread in the interpreter would get a no-op sleep for
    the duration of the test, and any unrelated sleep (a background thread,
    urllib3's retry backoff) would land in ``waits`` and read as a throttle bug.

    Sleeping advances the clock instead of blocking, so the throttle's own
    arithmetic stays consistent and the tests are deterministic rather than
    timing-dependent. Locked because some tests drive it from several threads.
    """

    def __init__(self) -> None:
        self.waits: list[float] = []
        self._now = 0.0
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self._now

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.waits.append(seconds)
            self._now += seconds


def _fake_clock(monkeypatch) -> _FakeClock:
    clock = _FakeClock()
    monkeypatch.setattr("scraper.http.time", clock)
    return clock


def test_no_wait_between_different_hosts(monkeypatch):
    """Two retailers are two servers: hitting one must not delay the other.

    This is what makes the runner's site-level parallelism worth anything — a
    single shared clock would serialize every worker back into one queue.
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/collections/all")
    client._throttle("https://shop-b.example/collections/all")
    client._throttle("https://shop-c.example/collections/all")

    assert clock.waits == []


def test_first_request_to_a_host_never_waits(monkeypatch):
    """A host we've never hit has no gap to honour — the delay is *between*
    requests. Asserted explicitly because it relies on the "never hit" marker
    rather than on monotonic() happening to start at a large value."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/page/1")

    assert clock.waits == []


def test_same_host_still_waits(monkeypatch):
    """The politeness gap itself is unchanged: one request per delay per host."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/page/1")
    client._throttle("https://shop-a.example/page/2")

    assert clock.waits == [5.0]


def test_host_matching_ignores_path_and_scheme_case(monkeypatch):
    """Same host, different paths/casing = same budget; a subdomain is its own.

    Keying on the netloc means a retailer can't accidentally get a second
    budget by, say, being linked as HTTPS://Shop-A.example — while a genuinely
    different machine (a CDN, an API subdomain) rightly gets its own.
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/page/1")
    client._throttle("https://SHOP-A.example/page/2?x=1")
    assert len(clock.waits) == 1

    client._throttle("https://api.shop-a.example/products.json")
    assert len(clock.waits) == 1


def test_zero_delay_disables_throttling(monkeypatch):
    """RATE_LIMIT_DELAY = 0 stays the documented off switch."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=0)

    for _ in range(5):
        client._throttle("https://shop-a.example/page")

    assert clock.waits == []


def test_concurrent_hits_on_one_host_are_serialized():
    """Under real threads, one host must still see one request per delay.

    The lock is held across the sleep precisely so workers can't all read the
    same stale timestamp and fire together; without it this burst would take
    ~0s instead of ~3 gaps.
    """
    delay = 0.05
    client = HttpClient(rate_limit_delay=delay)

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(
            pool.map(
                lambda i: client._throttle(f"https://shop-a.example/page/{i}"),
                range(4),
            )
        )
    elapsed = time.monotonic() - start

    # 4 requests, 3 gaps between them.
    assert elapsed >= 3 * delay


def test_concurrent_hits_on_different_hosts_never_wait(monkeypatch):
    """The flip side: four different hosts must not block each other at all.

    Asserted on the waits the throttle *asked for*, not on wall time — an upper
    bound like "finishes in under 500ms" is a CI flake waiting to happen, since
    a loaded runner can miss any deadline. (Its sibling above is safe the other
    way round: a sleep never returns early, so a lower bound always holds.)
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=0.5)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(
            pool.map(
                lambda i: client._throttle(f"https://shop-{i}.example/page"),
                range(4),
            )
        )

    assert clock.waits == []


# --- shared-provider throttle groups ---------------------------------------


def test_throttle_group_shares_one_clock_across_hosts(monkeypatch):
    """Sites on one provider share that provider's *per-IP* limit.

    This is the Shopify case: 19 different retailers, one shared edge that
    answers 429 for *every* store once the client bursts. Per-host budgets let
    8 workers do exactly that, so a group collapses them onto one clock.
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/products.json", "shopify")
    client._throttle("https://shop-b.example/products.json", "shopify")
    client._throttle("https://shop-c.example/products.json", "shopify")

    # Three different hosts, so only the group clock ever makes anyone wait.
    assert clock.waits == [5.0, 5.0]


def test_grouped_site_still_honours_its_own_host_gap(monkeypatch):
    """The group gates *in addition to* the host, never instead of it.

    A group bounds what a shared provider sees; the per-host gap is a separate
    promise to one retailer. If the group replaced it, lowering the group delay
    would silently let a single store be hammered.
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0, group_delays={"shopify": 0.0})

    client._throttle("https://shop-a.example/products.json?page=1", "shopify")
    client._throttle("https://shop-a.example/products.json?page=2", "shopify")

    assert clock.waits == [5.0]


def test_zero_group_delay_disables_only_the_group_gate(monkeypatch):
    """`0` means "no group pacing" — it must not unthrottle the hosts too."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0, group_delays={"shopify": 0.0})

    client._throttle("https://shop-a.example/x", "shopify")
    client._throttle("https://shop-b.example/x", "shopify")

    assert clock.waits == []


def test_ungrouped_hosts_keep_full_parallelism(monkeypatch):
    """A grouped site must not slow down a retailer on its own infrastructure."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/products.json", "shopify")
    client._throttle("https://independent.example/page/1")

    assert clock.waits == []


def test_throttle_group_cannot_collide_with_a_hostname(monkeypatch):
    """A group named after a real host must not share that host's budget."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    # Different hosts, so the per-host clock can't be what answers here: if the
    # group key collided with the netloc "shopify", the second call would wait.
    client._throttle("https://shopify/page/1", "shopify")
    client._throttle("https://elsewhere.example/page/2")

    assert clock.waits == []


def test_group_delay_override(monkeypatch):
    """A group can be paced differently from the per-host default."""
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0, group_delays={"shopify": 2.0})

    client._throttle("https://shop-a.example/products.json", "shopify")
    client._throttle("https://shop-b.example/products.json", "shopify")

    assert clock.waits == [2.0]


def test_group_without_a_configured_delay_uses_the_host_default(monkeypatch):
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0, group_delays={"shopify": 2.0})

    client._throttle("https://a.example/x", "other")
    client._throttle("https://b.example/x", "other")

    assert clock.waits == [5.0]


def test_scraper_get_applies_its_throttle_group():
    """The group travels from the scraper class down to the throttle key.

    Every site fetches via ``BaseScraper.get``, so tagging the class is all a
    Shopify site should have to do.
    """
    seen: list[tuple[str, str | None]] = []

    class _RecordingClient(HttpClient):
        def get_text(self, url, **kwargs):
            seen.append((url, kwargs.get("throttle_group")))
            return ""

    class _Grouped(BaseScraper):
        name = "grouped"
        base_url = "https://shop-a.example"
        throttle_group = "shopify"

        def fetch(self):
            return []

    class _Ungrouped(BaseScraper):
        name = "ungrouped"
        base_url = "https://independent.example"

        def fetch(self):
            return []

    http = _RecordingClient()
    _Grouped(http).get("https://shop-a.example/products.json")
    _Ungrouped(http).get("https://independent.example/page/1")

    assert seen == [
        ("https://shop-a.example/products.json", "shopify"),
        ("https://independent.example/page/1", None),
    ]


def test_429_is_not_retried():
    """A 429 must fail fast, not burn 3 × ``Retry-After`` of a worker thread.

    Retrying inside the run is the wrong unit of retry anyway: cron comes back
    in 5 minutes. 5xx keeps its retries — that is the transient blip.
    """
    retry = HttpClient()._new_session().get_adapter("https://x/").max_retries

    assert 429 not in retry.status_forcelist
    assert {500, 502, 503, 504} <= set(retry.status_forcelist)


def test_retry_after_header_is_ignored():
    """Dropping 429 from the forcelist is not enough on its own.

    urllib3 retries ``Retry-After`` for {413, 429, 503} and takes that sleep
    *before* — and unbounded by — the backoff factor, so a ``503
    Retry-After: 60`` would still block a worker ~180s while 503 stays in the
    forcelist. That is the very burn this change exists to remove.
    """
    retry = HttpClient()._new_session().get_adapter("https://x/").max_retries

    class _Resp:
        status = 503
        headers = {"Retry-After": "60"}

        def get_redirect_location(self):
            return False

    slept: list[float] = []
    with mock.patch("urllib3.util.retry.time.sleep", slept.append):
        # Exhaust the retries the way a real 503 storm would, sleeping between.
        state = retry
        for _ in range(retry.total):
            state.sleep(_Resp())
            state = state.increment(method="GET", url="/x", response=_Resp())

    assert 503 in Retry.RETRY_AFTER_STATUS_CODES  # the header *would* apply
    assert retry.respect_retry_after_header is False
    assert max(slept, default=0) < 60  # ...but we never take its 60s
    assert sum(slept) < 10  # plain exponential backoff, not ~180s


def test_throttle_wait_is_tallied_per_thread(monkeypatch):
    """The runner subtracts queue time, so it has to be measured per worker."""
    _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0, group_delays={"shopify": 5.0})

    client._throttle("https://shop-a.example/x", "shopify")
    assert client.throttle_wait() == 0.0  # first request never waits

    client._throttle("https://shop-b.example/x", "shopify")
    assert client.throttle_wait() == 5.0  # waited on the group clock only

    seen: list[float] = []
    thread = threading.Thread(target=lambda: seen.append(client.throttle_wait()))
    thread.start()
    thread.join()

    assert seen == [0.0]  # another worker's tally is its own


def test_own_host_pacing_is_not_tallied_as_queue_time(monkeypatch):
    """Only *group* queueing is excluded from a site's recorded duration.

    The per-host gap is the site's own pacing — a paginated site really does
    take its page count in RATE_LIMIT_DELAY — so subtracting it made every
    paginated site record less than its wall time and the slowest-first
    scheduler under-rank exactly the slow ones.
    """
    clock = _fake_clock(monkeypatch)
    client = HttpClient(rate_limit_delay=5.0)

    client._throttle("https://shop-a.example/page/1")
    client._throttle("https://shop-a.example/page/2")

    assert clock.waits == [5.0]  # the gap was really slept...
    assert client.throttle_wait() == 0.0  # ...and stays in the site's duration


def test_session_is_per_thread():
    """Each thread gets its own Session, configured identically.

    Sessions aren't documented as thread-safe and the cookie jar is shared
    mutable state, so workers must not hand the same one around.
    """
    client = HttpClient()
    main_session = client.session
    seen: list[requests.Session] = []

    def grab() -> None:
        seen.append(client.session)
        seen.append(client.session)  # stable within a thread

    thread = threading.Thread(target=grab)
    thread.start()
    thread.join()

    assert seen[0] is seen[1]
    assert seen[0] is not main_session
    assert seen[0].headers["User-Agent"] == main_session.headers["User-Agent"]
    assert client.session is main_session


# --- browser-TLS impersonation ---------------------------------------------


def test_scraper_get_applies_its_impersonate_profile():
    """The profile travels from the scraper class down to the client.

    Same contract as ``throttle_group``: tagging the class is all a
    TLS-fingerprinted site should have to do.
    """
    seen: list[tuple[str, str | None]] = []

    class _RecordingClient(HttpClient):
        def get_text(self, url, **kwargs):
            seen.append((url, kwargs.get("impersonate")))
            return ""

    class _Impersonating(BaseScraper):
        name = "impersonating"
        base_url = "https://fingerprinted.example"
        impersonate = "chrome"

        def fetch(self):
            return []

    class _Plain(BaseScraper):
        name = "plain"
        base_url = "https://ordinary.example"

        def fetch(self):
            return []

    client = _RecordingClient()
    _Impersonating(http=client).get("https://fingerprinted.example/a")
    _Plain(http=client).get("https://ordinary.example/b")

    assert seen == [
        ("https://fingerprinted.example/a", "chrome"),
        ("https://ordinary.example/b", None),
    ]


def test_impersonated_get_uses_the_curl_session_not_requests():
    """An impersonating site must not fall back to the urllib3 session.

    That fallback is the whole bug: the 403 is decided from the TLS handshake,
    so a silent downgrade to `requests` would look like a working config and
    fail every run.
    """
    calls: list[str] = []

    class _FakeResponse:
        status_code = 200
        text = "ok"

        def raise_for_status(self):
            return None

    class _FakeSession:
        def get(self, url, **kwargs):
            calls.append(url)
            return _FakeResponse()

    client = HttpClient(rate_limit_delay=0)
    client._new_impersonate_session = lambda profile: _FakeSession()

    def _boom(*a, **k):  # the requests session must never be touched
        raise AssertionError("fell back to the requests session")

    client._new_session = _boom

    assert client.get("https://fingerprinted.example/x", impersonate="chrome").text == "ok"
    assert calls == ["https://fingerprinted.example/x"]


def test_impersonate_sessions_are_per_thread_and_per_profile():
    """Same reasoning as the requests session: no sharing across threads."""
    client = HttpClient(rate_limit_delay=0)
    client._new_impersonate_session = lambda profile: object()

    seen: list[object] = []

    def grab() -> None:
        seen.append(client._impersonate_session("chrome"))
        seen.append(client._impersonate_session("chrome"))  # stable in-thread

    main = client._impersonate_session("chrome")
    thread = threading.Thread(target=grab)
    thread.start()
    thread.join()

    assert seen[0] is seen[1]
    assert seen[0] is not main
    assert client._impersonate_session("safari") is not main  # per profile


def test_missing_curl_cffi_raises_rather_than_yielding_nothing():
    """A missing dep must fail loudly, not look like an empty store."""
    client = HttpClient(rate_limit_delay=0)
    with mock.patch.dict(sys.modules, {"curl_cffi": None, "curl_cffi.requests": None}):
        with pytest.raises(ImpersonateUnavailable, match="requirements.txt"):
            client._new_impersonate_session("chrome")


def test_impersonated_get_is_still_throttled():
    """The TLS transport must not bypass the rate limit."""
    client = HttpClient(rate_limit_delay=0)
    client._new_impersonate_session = lambda profile: mock.Mock(
        get=mock.Mock(return_value=mock.Mock(raise_for_status=lambda: None))
    )
    throttled: list[tuple[str, str | None]] = []
    client._throttle = lambda url, group=None: throttled.append((url, group))

    client.get("https://fingerprinted.example/y", impersonate="chrome")

    assert throttled == [("https://fingerprinted.example/y", None)]


# --- byte order mark ---------------------------------------------------------


def _response(body: bytes, content_type: str) -> requests.Response:
    resp = requests.Response()
    resp.status_code = 200
    resp._content = body
    resp.headers["Content-Type"] = content_type
    resp.encoding = requests.utils.get_encoding_from_headers(resp.headers)
    return resp


@pytest.mark.parametrize(
    "content_type",
    [
        # 2nains' live header (2026-11-10): the charset is declared, so
        # requests' BOM-aware JSON sniffing never runs and .json() raises.
        "application/json; charset=UTF-8",
        # A text/* type with no charset makes requests guess ISO-8859-1, which
        # turns the BOM into "ï»¿" — out of reach of any str-level strip.
        "text/html",
    ],
)
def test_a_leading_bom_is_stripped_before_json_decoding(content_type):
    body = "﻿".encode() + '[{"id": 1, "name": "Pokémon"}]'.encode()
    client = HttpClient(rate_limit_delay=0)
    client.get = lambda url, **kw: _response(body, content_type)

    assert client.get_json("https://shop.example/x") == [{"id": 1, "name": "Pokémon"}]
    assert client.get_text("https://shop.example/x").startswith("[")


def test_get_json_raises_json_decode_error_on_a_non_json_body():
    """One error type whatever the transport, so a site can guard exactly it."""
    client = HttpClient(rate_limit_delay=0)
    client.get = lambda url, **kw: _response(b"<html>Just a moment</html>", "text/html")
    with pytest.raises(json.JSONDecodeError):
        client.get_json("https://shop.example/x")

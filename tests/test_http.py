"""HttpClient tests: the browser header set, and the per-host rate limit.

The throttling tests matter because the runner scrapes several sites at once
(see :mod:`scraper.runner`): the limit has to stay strict *per retailer* while
no longer making unrelated retailers queue behind each other.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from scraper.base import BaseScraper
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

    assert clock.waits == [5.0, 5.0]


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

    client._throttle("https://shopify/page/1", "shopify")
    client._throttle("https://shopify/page/2")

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

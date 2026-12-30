"""Shared HTTP client: retries, timeout, polite **per-host** rate limiting.

Every scraper fetches through the same :class:`HttpClient` so connection reuse,
retry policy, and the inter-request delay are consistent across sites.

The client is **thread-safe**, because the runner scrapes several sites at once
(see :mod:`scraper.runner`). Two consequences shape the design:

* The rate limit is kept **per host**, not globally. A global gap would make the
  thread pool pointless — every worker would queue behind the same clock — and
  it was never what politeness required: waiting a second before touching
  *another* retailer slows us down without sparing anyone. Each host still sees
  at most one request per ``rate_limit_delay``, exactly as before.
* The :class:`requests.Session` is **per thread**. Sessions are not documented as
  thread-safe, and the shared cookie jar is the concrete hazard: a site that sets
  a cookie would mutate a structure another site's worker is reading. Each thread
  gets its own session built from the same configuration, so connection reuse is
  kept *within* a site's sequential page fetches — which is where it matters.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from scraper import hashcash, shopify_challenge

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:143.0) Gecko/20100101 Firefox/143.0"
)

# A coherent, current browser-navigation header set — not a disguise (Akamai and
# friends also fingerprint the TLS handshake, which no requests-based client can
# fake, so pretending harder would only read as *more* incongruent). The point is
# the opposite: send what a real French visitor's browser actually sends, so we
# look like an honest, unremarkable client instead of an obviously default one.
# UA + Accept + Sec-Fetch-* are internally consistent for Firefox (which sends no
# `sec-ch-ua` client hints, so their absence here is correct). `Accept-Language`
# prefers French because every target retailer is French.
#
# Deliberately NO `Accept-Encoding`: requests sets it from the codecs actually
# installed (gzip/deflate, plus br/zstd only if their libraries are present).
# Hard-coding `br` here would make a server send brotli that requests then can't
# decode, corrupting `response.text` — so we leave that header to requests.
DEFAULT_HEADERS = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "fr-FR,fr;q=0.8,en-US;q=0.5,en;q=0.3",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


class ImpersonateUnavailable(RuntimeError):
    """A site asked for a browser-TLS fetch but ``curl_cffi`` is not installed."""


class _HostThrottle:
    """The rate-limit clock for one host: a lock plus its last-request time.

    ``last`` is ``None`` until the host is first hit, rather than 0.0 standing in
    for "long ago" — which would only be true because ``monotonic()`` usually
    returns something large, and would make the very first request wait a full
    delay for nothing on a platform whose clock starts near zero.
    """

    __slots__ = ("lock", "last")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last: float | None = None


class HttpClient:
    def __init__(
        self,
        *,
        timeout: int = 15,
        retries: int = 3,
        rate_limit_delay: float = 1.0,
        group_delays: dict[str, float] | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        clearance_path: Path | None = None,
    ):
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        # Per-provider overrides for grouped sites; a group with no entry just
        # uses the normal per-host delay.
        self.group_delays = dict(group_delays or {})
        self.user_agent = user_agent
        self.retries = retries

        self._clearances = shopify_challenge.ClearanceStore(clearance_path)
        # Solved Shopify challenges refused in a row this run. A few of them
        # mean the challenge changed: answering on every other shop would only
        # add load to a provider already pushing back.
        self._refusals = 0
        self._refusals_lock = threading.Lock()

        self._local = threading.local()
        self._hosts_lock = threading.Lock()
        self._hosts: dict[str, _HostThrottle] = {}

    def _new_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": self.user_agent, **DEFAULT_HEADERS})
        # 429 is deliberately NOT retried. A server answering "too many requests"
        # sends `Retry-After: 60`, which urllib3 honours — so retrying burned
        # 3 × 60s of a worker thread per throttled site (a run's whole 5-minute
        # cron window, times however many sites were affected) only to give up
        # anyway. Backing off *within* the run is also the wrong unit: cron comes
        # back in 5 minutes, which is the retry. So a 429 now fails the site
        # immediately and cheaply, and we stop hammering a host that asked us to.
        # 5xx keeps its retries — that is the transient blip retrying is for.
        #
        # `respect_retry_after_header=False` is what makes that true in practice.
        # Dropping 429 from the forcelist alone does not: urllib3's
        # `RETRY_AFTER_STATUS_CODES` is {413, 429, 503}, and the `Retry-After`
        # sleep is taken *before* — and is not bounded by — `backoff_factor` /
        # `backoff_max`. So a `503 Retry-After: 60` (Cloudflare and Shopify's
        # other overload answer) would still block a worker ~180s, which is the
        # exact failure this change exists to remove. Ignoring the header leaves
        # 5xx on plain exponential backoff (~0s, 1s, 2s), and costs us nothing:
        # the header only ever asks us to wait longer than the next cron run.
        retry = Retry(
            total=self.retries,
            backoff_factor=0.5,
            status_forcelist=(500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
            respect_retry_after_header=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    @property
    def session(self) -> requests.Session:
        """This thread's session, created on first use (see the module docstring)."""
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._new_session()
            self._local.session = session
        return session

    def _clock(self, key: str) -> _HostThrottle:
        with self._hosts_lock:
            throttle = self._hosts.get(key)
            if throttle is None:
                throttle = self._hosts[key] = _HostThrottle()
        return throttle

    def _host_throttle(self, url: str, group: str | None = None) -> _HostThrottle:
        # Keyed on the netloc as written, so a retailer and, say, its CDN get
        # their own budgets — they are separate servers. The ``group:`` prefix
        # cannot collide with a netloc, since a netloc's only colon is a port.
        key = f"group:{group}" if group else urlsplit(url).netloc.lower()
        return self._clock(key)

    def _wait(self, throttle: _HostThrottle, delay: float) -> float:
        """Space one clock's request starts by ``delay``; return the time slept.

        The lock is held *across* the sleep on purpose: that is what makes two
        threads on the same clock queue up rather than both read the same stale
        timestamp and fire together. Only request *starts* are spaced — a slow
        response doesn't extend the next gap.
        """
        slept = 0.0
        with throttle.lock:
            if throttle.last is not None:
                wait = delay - (time.monotonic() - throttle.last)
                if wait > 0:
                    time.sleep(wait)
                    slept = wait
            throttle.last = time.monotonic()
        return slept

    def _throttle(self, url: str, group: str | None = None) -> None:
        """Block until this URL may be requested.

        A grouped site is gated by **both** clocks, not just the group's. The
        group bounds what a shared *provider* sees across all its stores; the
        per-host gap is a separate promise — one request per second to any one
        retailer — and a group must never be able to weaken it. Keeping only the
        group clock would mean that lowering ``THROTTLE_GROUP_DELAY["shopify"]``
        to, say, 0.3s silently let one store be fetched at 3.3 req/s.

        The two clocks are taken in sequence, never nested, so no ordering
        between them can deadlock. A group delay of ``0`` therefore disables the
        group gate alone — the host gap still applies.
        """
        group_delay = self.group_delays.get(group, self.rate_limit_delay) if group else 0.0
        if group and group_delay > 0:
            self._note_wait(self._wait(self._clock(f"group:{group}"), group_delay))
        if self.rate_limit_delay > 0:
            # Not tallied: the per-host gap is this site's *own* pacing (a
            # 30-page site really does take ~30s longer), so it belongs in its
            # recorded duration — see the accounting note below.
            self._wait(self._clock(urlsplit(url).netloc.lower()), self.rate_limit_delay)

    # --- throttle-wait accounting -----------------------------------------
    # The runner records how long each site took and feeds it to the
    # slowest-first scheduler. Time spent *queued behind other sites* on a
    # shared group clock is not a property of the site, so counting it would
    # make a site's recorded cost depend on how many peers ran alongside it —
    # e.g. `vcollect` (~0.2s of real fetching) recording tens of seconds and
    # then being dispatched ahead of `play-in`, the exact inversion the
    # slowest-first heuristic exists to prevent. So each worker thread tallies
    # its sleeping on a **group** clock and the runner subtracts it.
    #
    # Only the group clock. The per-host gap is the opposite case: one site per
    # host, so nothing queues there but the site's own previous request, and
    # that sleep is a real property of the site (ultrajeux's pagination costs
    # its page count in RATE_LIMIT_DELAY every run). Until 2026-10-03 both were
    # tallied, so every paginated site recorded less than its wall time and
    # the scheduler under-ranked exactly the slow ones.

    def _note_wait(self, seconds: float) -> None:
        if seconds:
            self._local.waited = getattr(self._local, "waited", 0.0) + seconds

    def throttle_wait(self) -> float:
        """Seconds this thread has spent queued on a throttle-group clock."""
        return getattr(self._local, "waited", 0.0)

    # --- browser-TLS transport (optional) ----------------------------------
    # Some CDNs fingerprint the TLS handshake and refuse urllib3 outright,
    # whatever headers it sends: lesgentlemendujeu.com answers 403 to `requests`
    # and 200 to curl/Chromium for the *same* URL, same IP, seconds apart. No
    # header or User-Agent change can fix that, because the block is decided
    # before a single header is read.
    #
    # `curl_cffi` speaks a real browser's TLS/HTTP2 fingerprint, so a site that
    # sets `impersonate` is fetched through it instead of `requests`. It stays
    # OPTIONAL (own requirements file, lazy-imported) exactly like `render.py`:
    # CI and every ordinary site are unaffected, and nothing here is imported
    # unless a scraper actually asks for it.
    #
    # Unlike `render.py`'s missing-browser case, an absent library raises rather
    # than degrading to "yield nothing": a silent empty catalogue looks
    # identical to a site with no stock, whereas a failing site alarms and shows
    # red on the status board — which is what a misconfigured box should do.
    #
    # No urllib3 `Retry` here: curl_cffi has its own stack, and per the 429
    # reasoning above, cron returning in 5 minutes is the retry that matters.

    def _new_impersonate_session(self, profile: str):
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise ImpersonateUnavailable(
                f"curl_cffi is required to fetch this site (impersonate={profile!r}) "
                "but is not installed: pip install -r requirements.txt"
            ) from exc
        # Deliberately NO custom headers: the whole point is to look exactly like
        # `profile`, and curl_cffi already sends that browser's own header set.
        # Layering DEFAULT_HEADERS (a Firefox set) over a Chrome fingerprint
        # would recreate the incongruence this exists to avoid.
        session = curl_requests.Session(impersonate=profile)
        self._clearances.load_into(session)
        return session

    def _impersonate_session(self, profile: str):
        """This thread's curl_cffi session for ``profile`` (see `session`)."""
        sessions = getattr(self._local, "imp_sessions", None)
        if sessions is None:
            sessions = self._local.imp_sessions = {}
        session = sessions.get(profile)
        if session is None:
            session = sessions[profile] = self._new_impersonate_session(profile)
        return session

    def get(
        self,
        url: str,
        *,
        throttle_group: str | None = None,
        impersonate: str | None = None,
        **kwargs,
    ) -> requests.Response:
        """GET with throttling, default timeout, and raise_for_status.

        A hashcash proof-of-work interstitial (:mod:`scraper.hashcash`) is
        solved transparently, once per call: the pass cookie then lives in this
        thread's session, so a site's later pages go straight through. Shopify's
        challenge (:mod:`scraper.shopify_challenge`) gets the same treatment, and
        its pass is also kept for the next runs.
        """
        self._throttle(url, throttle_group)
        kwargs.setdefault("timeout", self.timeout)
        session = self._impersonate_session(impersonate) if impersonate else self.session
        resp = session.get(url, **kwargs)
        if hashcash.is_challenge(resp):
            self._pass_hashcash(session, url, resp, throttle_group, kwargs["timeout"])
            self._throttle(url, throttle_group)
            resp = session.get(url, **kwargs)
            if hashcash.is_challenge(resp):
                raise hashcash.HashcashError(f"still challenged after solving: {url}")
        elif shopify_challenge.is_challenge(resp):
            self._pass_shopify(session, url, resp, throttle_group, kwargs["timeout"])
            self._throttle(url, throttle_group)
            resp = session.get(url, **kwargs)
            if shopify_challenge.is_challenge(resp):
                self._refused(f"still challenged after solving: {url}")
            with self._refusals_lock:
                self._refusals = 0
        resp.raise_for_status()
        return resp

    def _pass_hashcash(self, session, url: str, resp, throttle_group, timeout) -> None:
        """Solve the challenge ``resp`` carries and post the answer.

        Costs one extra request (the POST) plus the retried GET, both on the
        host's normal throttle. The wait mirrors the page's own 1.5 s delay.

        The POST takes the *host* clock only, never the throttle group's: the
        challenge cookie lives 30 s, and queueing behind a busy group could
        outlast it. It is one request to one host, already paced by the sleep.
        """
        challenge = hashcash.parse_cookie(resp.cookies.get(hashcash.COOKIE))
        started = time.monotonic()
        solution = hashcash.solve(challenge.prefix)
        solve_ms = round((time.monotonic() - started) * 1000)
        remaining = hashcash.MIN_DELAY - (time.monotonic() - started)
        if remaining > 0:
            time.sleep(remaining)
        self._throttle(url)
        headers = hashcash.submit_headers(
            challenge, solution, url=url, solve_ms=solve_ms,
            user_agent=str(session.headers.get("User-Agent") or ""),
        )
        answer = session.post(hashcash.submit_url(url), headers=headers, timeout=timeout)
        if not 200 <= answer.status_code < 300:
            raise hashcash.HashcashError(
                f"challenge answer refused ({answer.status_code}) for {url}"
            )

    def _pass_shopify(self, session, url: str, resp, throttle_group, timeout) -> None:
        """Answer Shopify's challenge and keep the pass cookie it sets.

        One extra request (the POST) plus the retried GET. Unlike hashcash, the
        POST queues on the group clock too: the passes lapse together, so many
        shops may answer in one run, all at the same provider.
        """
        with self._refusals_lock:
            if self._refusals >= shopify_challenge.MAX_REFUSALS:
                raise shopify_challenge.ShopifyChallengeError(
                    f"Shopify challenge not answered ({self._refusals} refusals "
                    f"in a row): {url}"
                )
        # The shop may have redirected (www or not): answer where it asked.
        page_url = str(getattr(resp, "url", "") or url)
        challenge = shopify_challenge.parse(resp.text)
        target = shopify_challenge.submit_url(page_url, challenge.target)
        started = time.monotonic()
        solution = shopify_challenge.solve(challenge)
        elapsed = time.monotonic() - started
        if elapsed < shopify_challenge.MIN_DELAY:
            time.sleep(shopify_challenge.MIN_DELAY - elapsed)
        self._throttle(page_url, throttle_group)
        shopify_challenge.drop_passes(session, page_url)
        parts = urlsplit(page_url)
        answer = session.post(
            target,
            data=shopify_challenge.submit_data(
                challenge, solution, round(elapsed * 1000)
            ),
            headers={"Origin": f"{parts.scheme}://{parts.netloc}", "Referer": page_url},
            # The redirect is the page itself, which the caller fetches at the
            # normal pace.
            allow_redirects=False,
            timeout=timeout,
        )
        if answer.status_code >= 400 or not self._clearances.save_from(session, page_url):
            self._refused(f"challenge answer refused ({answer.status_code}) for {url}")

    def _refused(self, message: str) -> NoReturn:
        with self._refusals_lock:
            self._refusals += 1
        raise shopify_challenge.ShopifyChallengeError(message)

    def get_text(self, url: str, **kwargs) -> str:
        return response_text(self.get(url, **kwargs))

    def get_json(self, url: str, **kwargs):
        # Decoded from ``get_text`` rather than ``resp.json()`` so the BOM rule
        # applies here too, and so a bad body always raises
        # ``json.JSONDecodeError`` (a ``ValueError``) whatever the transport.
        return json.loads(self.get_text(url, **kwargs))


_UTF8_BOM = b"\xef\xbb\xbf"


def response_text(resp) -> str:
    """A response's text, minus a leading UTF-8 byte order mark.

    A BOM is never content, and ``json.loads`` refuses it ("Unexpected UTF-8
    BOM"). It is what a WordPress theme or plugin file saved with one puts in
    front of every response: 2nains (2026-11-10) went red for a day on a Store
    API body that was otherwise valid JSON. Stripped at the byte level and
    decoded as UTF-8 — the BOM itself proves the encoding — because a transport
    that guessed Latin-1 from the headers would turn it into ``ï»¿``, which no
    ``str``-level strip catches.
    """
    content = resp.content
    if content[:3] == _UTF8_BOM:
        return content[3:].decode("utf-8", errors="replace")
    return resp.text

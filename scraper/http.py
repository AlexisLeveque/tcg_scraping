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

import threading
import time
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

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
        user_agent: str = DEFAULT_USER_AGENT,
    ):
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        self.user_agent = user_agent
        self.retries = retries

        self._local = threading.local()
        self._hosts_lock = threading.Lock()
        self._hosts: dict[str, _HostThrottle] = {}

    def _new_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": self.user_agent, **DEFAULT_HEADERS})
        retry = Retry(
            total=self.retries,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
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

    def _host_throttle(self, url: str) -> _HostThrottle:
        # Keyed on the netloc as written, so a retailer and, say, its CDN get
        # their own budgets — they are separate servers.
        host = urlsplit(url).netloc.lower()
        with self._hosts_lock:
            throttle = self._hosts.get(host)
            if throttle is None:
                throttle = self._hosts[host] = _HostThrottle()
        return throttle

    def _throttle(self, url: str) -> None:
        """Block until this URL's host may be hit again.

        The host lock is held *across* the sleep on purpose: that is what makes
        two threads targeting the same host queue up rather than both read the
        same stale timestamp and fire together. Only request *starts* are spaced,
        as before — a slow response doesn't extend the next gap.
        """
        if self.rate_limit_delay <= 0:
            return
        throttle = self._host_throttle(url)
        with throttle.lock:
            if throttle.last is not None:
                wait = self.rate_limit_delay - (time.monotonic() - throttle.last)
                if wait > 0:
                    time.sleep(wait)
            throttle.last = time.monotonic()

    def get(self, url: str, **kwargs) -> requests.Response:
        """GET with throttling, default timeout, and raise_for_status."""
        self._throttle(url)
        kwargs.setdefault("timeout", self.timeout)
        resp = self.session.get(url, **kwargs)
        resp.raise_for_status()
        return resp

    def get_text(self, url: str, **kwargs) -> str:
        return self.get(url, **kwargs).text

    def get_json(self, url: str, **kwargs):
        return self.get(url, **kwargs).json()

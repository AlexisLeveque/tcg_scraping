"""Shared HTTP client: one session, retries, timeout, polite rate limiting.

Every scraper fetches through the same :class:`HttpClient` so connection reuse,
retry policy, and the inter-request delay are consistent across sites.
"""

from __future__ import annotations

import time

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
        self._last_request = 0.0

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, **DEFAULT_HEADERS})
        retry = Retry(
            total=retries,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def _throttle(self) -> None:
        if self.rate_limit_delay <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        wait = self.rate_limit_delay - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def get(self, url: str, **kwargs) -> requests.Response:
        """GET with throttling, default timeout, and raise_for_status."""
        self._throttle()
        kwargs.setdefault("timeout", self.timeout)
        resp = self.session.get(url, **kwargs)
        resp.raise_for_status()
        return resp

    def get_text(self, url: str, **kwargs) -> str:
        return self.get(url, **kwargs).text

    def get_json(self, url: str, **kwargs):
        return self.get(url, **kwargs).json()

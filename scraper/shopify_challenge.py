"""Shopify's "Verify your browser" challenge: solve it, and keep its pass cookie.

Since 2026-12-30 Shopify answers our ``products.json`` requests with a **403**
HTML page. Its script finds the first 64-bit ``n`` such that
``sha256("shopify-challenge-v1" + id + n)`` starts with ``difficulty`` zero bits
(18 so far: ~0.25 s in ``hashlib``), then posts the answer to the challenged URL
with ``__shopify_challenge=submit`` added. The shop replies 303 and sets
``_shopify_clearance``, which opens the whole host for 15 minutes.

The page also offers optional ``human_signals`` (pointer behaviour), and posts
without them when it has none. We have none, so we send none: never make them up.
If Shopify starts requiring them, this rung is over.

Parsing and solving are pure. The round trip is in
:meth:`scraper.http.HttpClient.get`. :class:`ClearanceStore` carries the passes
from one cron run to the next; without it every shop would cost two extra
requests on every run instead of about one run in three.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

logger = logging.getLogger(__name__)

COOKIE = "_shopify_clearance"
#: Side-file in the state directory.
CACHE_FILENAME = ".shopify_clearance.json"
FIELD = "__shopify_challenge_data"
PREFIX = b"shopify-challenge-v1"
#: ~4M hashes, a few seconds. Harder than that is a changed challenge, and
#: 37 shops solving it would eat the run: fail instead.
MAX_DIFFICULTY = 22
#: The page's own flow needs a click, so nobody answers instantly.
MIN_DELAY = 1.6
#: Refused answers in a row after which a run stops answering (see ``HttpClient``).
MAX_REFUSALS = 3
#: Do not reuse a pass about to lapse in the middle of a site.
EXPIRY_MARGIN = 60

_DATA_RE = re.compile(r'<script id="challenge-data"[^>]*>(.*?)</script>', re.S)


class ShopifyChallengeError(RuntimeError):
    """The challenge could not be parsed, solved, or was not accepted."""


@dataclass(frozen=True)
class Challenge:
    token: str
    id: bytes
    difficulty: int
    target: str


def is_challenge(response) -> bool:
    if getattr(response, "status_code", None) != 403:
        return False
    text = getattr(response, "text", "") or ""
    return 'id="challenge-data"' in text and PREFIX.decode() in text


def parse(html: str) -> Challenge:
    match = _DATA_RE.search(html)
    try:
        data = json.loads(match[1])
        return Challenge(
            token=data["token"],
            id=bytes(data["id"]),
            difficulty=int(data["difficulty"]),
            target=data["target"],
        )
    except (TypeError, KeyError, ValueError) as exc:
        raise ShopifyChallengeError("unreadable Shopify challenge page") from exc


def solve(challenge: Challenge) -> int:
    """The first counter whose digest starts with ``difficulty`` zero bits."""
    if not 0 <= challenge.difficulty <= MAX_DIFFICULTY:
        raise ShopifyChallengeError(
            f"Shopify challenge difficulty {challenge.difficulty} is out of range"
        )
    base = hashlib.sha256(PREFIX + challenge.id)
    limit = 1 << (256 - challenge.difficulty)
    n = 0
    while True:
        digest = base.copy()
        digest.update(n.to_bytes(8, "big"))
        if int.from_bytes(digest.digest(), "big") < limit:
            return n
        n += 1


def submit_url(url: str, target: str) -> str:
    """Where the page's form posts: the target, on the challenged host only."""
    parts = urlsplit(url)
    joined = urljoin(url, target)
    if urlsplit(joined).netloc != parts.netloc:
        raise ShopifyChallengeError(f"challenge target leaves the shop: {target!r}")
    return f"{joined}{'&' if '?' in joined else '?'}__shopify_challenge=submit"


def submit_data(challenge: Challenge, solution: int, solve_ms: int) -> dict[str, str]:
    return {
        FIELD: json.dumps(
            {
                "token": challenge.token,
                "solution": str(solution),
                "solve_ms": max(int(solve_ms), 1),
            }
        )
    }


def _jar(session):
    # curl_cffi wraps the standard cookie jar; requests' own object is one.
    return getattr(session.cookies, "jar", session.cookies)


def drop_passes(session, url: str) -> None:
    """Forget the passes held for ``url``'s host, before asking for a new one.

    A restored pass is a domain cookie while the shop may set a host-only one:
    the two would coexist, and the lapsed one be sent first.
    """
    jar = _jar(session)
    for cookie in _passes_for(jar, url):
        jar.clear(cookie.domain, cookie.path, cookie.name)


def _passes_for(jar, url: str) -> list:
    host = urlsplit(url).hostname or ""
    return [
        c for c in jar
        if c.name == COOKIE
        and (host == c.domain.lstrip(".") or host.endswith("." + c.domain.lstrip(".")))
    ]


class ClearanceStore:
    """The pass cookies by cookie domain, shared by the worker threads.

    ``path=None`` (a dry run) keeps them in memory. Losing the file costs a few
    extra requests, never correctness, so no I/O error leaves this class.
    """

    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.Lock()
        self._passes: dict[str, dict] = {}
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self._passes = {
                str(domain): {"value": str(e["value"]), "expires": float(e["expires"])}
                for domain, e in data.items()
            }
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.warning("ignoring unreadable %s: %s", path, exc)

    def load_into(self, session) -> None:
        """Give a new session every pass that is still valid."""
        with self._lock:
            passes = dict(self._passes)
        for domain, entry in passes.items():
            if entry["expires"] > time.time() + EXPIRY_MARGIN:
                session.cookies.set(COOKIE, entry["value"], domain=domain, path="/")

    def save_from(self, session, url: str) -> bool:
        """Record the pass ``session`` holds for ``url``'s host; False if none."""
        for cookie in _passes_for(_jar(session), url):
            if cookie.expires:
                with self._lock:
                    self._passes[cookie.domain] = {
                        "value": cookie.value,
                        "expires": float(cookie.expires),
                    }
                    self._write()
            return True
        return False

    def _write(self) -> None:
        if self._path is None:
            return
        now = time.time()
        self._passes = {d: e for d, e in self._passes.items() if e["expires"] > now}
        tmp = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._passes, indent=2), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            logger.warning("could not write %s: %s", self._path, exc)

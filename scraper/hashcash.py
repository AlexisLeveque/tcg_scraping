"""Solver for the "hashcash" proof-of-work interstitial ("Checking your browser...").

Some WordPress.com-hosted shops (uchotaku.com is the first) sit behind a small
custom challenge rather than Cloudflare: any request without a pass cookie is
answered **403** with an HTML page and a short-lived ``_hcc`` cookie, and the
page's JavaScript

1. reads the challenge out of the cookie — ``<b64 sig>:<b64 payload>``, the
   payload being ``a:<n>|<timestamp>|<random>|<level>[|<answer>]``;
2. finds the first integer ``n`` such that ``sha256(payload + str(n))`` starts
   with ``0000`` (~65k hashes — a tenth of a second in ``hashlib``);
3. waits at least 1.5 s, then ``POST /__challenge`` with the solution in
   ``X-Hashcash-*`` headers; the server answers 200 and sets the pass cookie
   (``_hcp``, one hour), after which the site answers normally.

It is pure computation, so per CLAUDE.md → "Scraping philosophy" it is solved
here rather than by driving a browser. A ``level`` of 2 or more makes the page
show an "I am human" checkbox as well; the value that checkbox posts is the
payload's fifth field, so that case is computable too (``X-Interactive``).

This module is pure — parse, solve, build headers — and does no I/O. The
round trip (the wait, the POST, the retried GET) lives in
:meth:`scraper.http.HttpClient.get`, which detects the challenge on *any*
site: a shop that never serves ``_hcc`` never reaches this code.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

#: The challenge cookie the 403 sets (``Max-Age=30``).
COOKIE = "_hcc"
#: Where the solution is posted, on the challenged host.
SUBMIT_PATH = "/__challenge"
#: The page waits this long before posting (its ``setTimeout(…, 1500)``); a
#: faster submit is the one timing a server can cheaply check, so match it.
MIN_DELAY = 1.6
#: Hex prefix the digest must start with — hard-coded in the page (``_("0000")``).
DIFFICULTY = "0000"
#: The page gives up after this many attempts; so do we.
MAX_ATTEMPTS = 200_000_000
#: Payload level from which the checkbox is shown (the page's ``const e=2``).
INTERACTIVE_LEVEL = 2


class HashcashError(RuntimeError):
    """The challenge could not be parsed, solved, or was not accepted."""


@dataclass(frozen=True)
class Challenge:
    prefix: str        # the decoded payload, hashed with the counter appended
    level: int
    answer: str        # what the real checkbox posts at level >= 2, else ""

    @property
    def interactive(self) -> bool:
        return self.level >= INTERACTIVE_LEVEL


def is_challenge(response) -> bool:
    """True if ``response`` is the 403 interstitial (it sets :data:`COOKIE`).

    Works for both ``requests`` and ``curl_cffi`` responses (both expose a
    ``cookies`` mapping with ``.get``).
    """
    if getattr(response, "status_code", None) != 403:
        return False
    try:
        return bool(response.cookies.get(COOKIE))
    except Exception:
        return False


def parse_cookie(value: str) -> Challenge:
    """Decode an ``_hcc`` value into a :class:`Challenge`."""
    # PHP's setcookie() URL-encodes, and a server may quote: neither changes
    # the value the page's own `decodeURIComponent(document.cookie)` reads.
    value = unquote(value).strip('"')
    try:
        prefix = base64.b64decode(value.split(":")[1]).decode()
    except (IndexError, ValueError) as exc:
        raise HashcashError(f"unreadable {COOKIE} cookie: {value[:40]!r}") from exc
    fields = prefix.split("|")
    try:
        level = int(fields[3]) if len(fields) > 3 and fields[3] else 0
    except ValueError as exc:
        raise HashcashError(f"unexpected challenge payload {prefix!r}") from exc
    answer = fields[4] if len(fields) > 4 else ""
    return Challenge(prefix=prefix, level=level, answer=answer)


def solve(prefix: str, *, difficulty: str = DIFFICULTY,
          max_attempts: int = MAX_ATTEMPTS) -> str:
    """Return ``prefix + str(n)`` for the first ``n`` whose SHA-256 hex digest
    starts with ``difficulty`` — exactly the string the page posts."""
    base = hashlib.sha256(prefix.encode())
    for n in range(max_attempts):
        digest = base.copy()
        digest.update(str(n).encode())
        if digest.hexdigest().startswith(difficulty):
            return prefix + str(n)
    raise HashcashError(f"no solution within {max_attempts} attempts")


def submit_url(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{SUBMIT_PATH}"


def submit_headers(challenge: Challenge, solution: str, *, url: str,
                   solve_ms: int, user_agent: str = "") -> dict[str, str]:
    """The headers the page's ``fetch("/__challenge")`` sends.

    ``X-Hashcash-Env`` is the page's small environment report; we describe a
    French desktop browser, with ``wd=0`` (``navigator.webdriver``). The
    ``Origin`` / ``Sec-Fetch-*`` set is what a same-origin ``fetch`` carries,
    overriding the session's page-navigation defaults for this one request.
    """
    parts = urlsplit(url)
    env = ";".join(
        f"{k}={quote(str(v), safe='')}"
        for k, v in (
            ("ua", user_agent),
            ("lang", "fr-FR,fr,en-US,en"),
            ("wd", 0),
            ("tz", "Europe/Paris"),
            ("dpr", 1),
            ("hc", 8),
        )
    )
    return {
        "X-Hashcash-Solution": base64.b64encode(solution.encode()).decode(),
        "X-Hashcash-Solve-Ms": str(max(int(solve_ms), 1)),
        "X-Interactive": challenge.answer if challenge.interactive else "",
        "X-Hashcash-Host": parts.hostname or "",
        "X-Hashcash-Env": env,
        "Referer": url,
        "Origin": f"{parts.scheme}://{parts.netloc}",
        "Accept": "*/*",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Dest": "empty",
    }

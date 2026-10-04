"""Headless-browser rendering support (optional capability).

Almost every site is a plain ``requests``-only scraper and must stay that way —
see the request-efficiency rules in CLAUDE.md. A few sites, though, serve their
catalogue *only* via client-side JavaScript with no server-rendered listing and
no stable JSON endpoint a ``requests`` GET can reach. play-in.com is the first:
its grid is a React Query infinite-scroll that calls a Next.js **Server Action**
(a POST to the page URL whose bound arguments are freshly *encrypted* on every
render), so the product data never appears in the raw HTML and cannot be replayed
without executing the page's JavaScript. For sites like that, a scraper can drive
a headless Chromium through this module to obtain what the browser would.

**Playwright is an optional dependency.** It is imported lazily *inside* the
functions here, never at module import time, so the core engine, the test suite,
CI, and every requests-only site keep working with Playwright absent. A scraper
that needs rendering should catch :class:`RenderUnavailable` and degrade
gracefully (yield nothing + a one-line warning) rather than crash the run — see
``sites/play-in.py``. (Since 2026-10-03 the runner fails a site whose fetch
comes back empty while its state still holds products, so on a box that has
scraped the site before, a browser that went missing alarms rather than going
quiet; on a box that never had it, nothing changes.)

A page that never delivers its data because the CDN served an **anti-bot
challenge** instead (Cloudflare's "Un instant…" / Turnstile interstitial) is a
different failure: :meth:`Session.capture` raises :class:`RenderBlocked` for
it, so the scraper can stop retrying and fail loudly instead of reading as an
empty shop. Nothing here *solves* a challenge yet; doing so (stealth patches, a
headed browser, a reused clearance cookie) is in scope under the project's
scraping policy — CLAUDE.md → "Scraping philosophy" — and would be the next
capability to add here.

Install on a machine that will actually run a JS-rendered site (e.g. the cron
box)::

    .venv/bin/pip install playwright
    .venv/bin/python -m playwright install --with-deps chromium

``--with-deps`` pulls the system shared libraries Chromium needs and requires
root; drop it if the libraries are already present.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Heavy, inert resource types skipped to make the render faster and lighter —
# which matters on the ~5-minute cadence. Deliberately ONLY image/media: blocking
# stylesheet/font was measured to intermittently break the client-side data fetch
# on play-in (its catalogue React-Query call fired only ~40% of loads with CSS
# blocked, ~100% without), so those are left to load. CSS/fonts are small anyway.
_BLOCKED_RESOURCE_TYPES = frozenset({"image", "media"})


class RenderUnavailable(RuntimeError):
    """Headless rendering could not be used on this machine.

    Raised when Playwright is not installed or the browser fails to launch
    (e.g. missing system libraries). Callers should catch this and skip
    gracefully so a box without a browser never turns a run red.
    """


class RenderBlocked(RuntimeError):
    """The page answered with an anti-bot challenge instead of the site.

    Raised by :meth:`Session.capture` when an ``until``-gated wait times out
    and the final page is a Cloudflare challenge interstitial. Unlike
    :class:`RenderUnavailable` this is **not** to be skipped quietly: the box
    is fine, the site is refusing us, and that must reach the alarm channel.
    Retrying the navigation straight away does not help (play-in, 2026-09-30:
    every attempt on every game hit the same Turnstile for days), so callers
    should stop rather than spend more navigations on it.
    """


# Markers only Cloudflare's challenge interstitial carries. `_cf_chl_opt` is
# the challenge page's own bootstrap object and `/cdn-cgi/challenge-platform/`
# the script it loads; a normal Cloudflare-fronted page has neither (its
# analytics beacon is `cloudflareinsights.com`, and it is not matched here).
_CHALLENGE_MARKERS = ("_cf_chl_opt", "/cdn-cgi/challenge-platform/")


def is_challenge_page(html: str | None) -> bool:
    """True if ``html`` is a Cloudflare challenge interstitial (see above)."""
    return bool(html) and any(m in html for m in _CHALLENGE_MARKERS)


@dataclass
class Captured:
    """A single captured request/response pair."""

    method: str
    url: str
    status: int
    request_headers: dict[str, str] = field(default_factory=dict)
    request_post_data: str | None = None
    body: bytes = b""

    @property
    def text(self) -> str:
        """UTF-8 decode of the response body (lossy — never raises)."""
        return self.body.decode("utf-8", "replace")


class Session:
    """Thin wrapper over a live Playwright browser context.

    Obtained from :func:`browser_session`. Exposes just what a JS-rendered
    scraper needs: navigate a page while capturing selected requests, and
    replay a POST reusing the context's cookies/session. Each :meth:`capture`
    runs on a **fresh page** (the shared context keeps cookies), so scraping
    several entry URLs in one session doesn't carry navigation state between
    them.
    """

    def __init__(self, context, user_agent: str):
        self._context = context
        self._user_agent = user_agent

    def capture(
        self,
        url: str,
        *,
        keep: Callable[[str, str, dict], bool],
        until: Callable[[Sequence[Captured]], bool] | None = None,
        settle_ms: int = 2000,
        poll_ms: int = 250,
        timeout_ms: int = 60000,
        diagnostic_path: str | None = None,
    ) -> list[Captured]:
        """Navigate to ``url`` and return the requests matching ``keep``.

        ``keep(method, url, request_headers)`` is evaluated cheaply on every
        finished request (no body access) to select the exact XHR/action the
        page fires after hydration; matching responses' bodies are read into
        :class:`Captured`.

        ``until(captured)`` makes the wait deterministic: after the DOM loads,
        poll until it returns ``True`` (the data has arrived) or ``timeout_ms``
        elapses — far more reliable than a fixed delay for a client-side fetch.
        Without ``until``, fall back to a fixed ``settle_ms`` wait.

        If ``diagnostic_path`` is set and an ``until``-gated wait times out
        without its data, the final page HTML (``<path>.html``) and a
        best-effort screenshot (``<path>.png``) are dumped there before the page
        closes — so an operator can tell a real block (e.g. a Cloudflare
        challenge) from slow hydration. Never raises on the diagnostic path.

        Raises :class:`RenderBlocked` when such a timed-out wait ended on a
        Cloudflare challenge page (whether or not a diagnostic was asked for).
        """
        captured: list[Captured] = []

        def on_finished(request) -> None:
            try:
                headers = request.headers
                if not keep(request.method, request.url, headers):
                    return
                response = request.response()
                if response is None:
                    return
                captured.append(
                    Captured(
                        method=request.method,
                        url=request.url,
                        status=response.status,
                        request_headers=dict(headers),
                        request_post_data=request.post_data,
                        body=response.body(),
                    )
                )
            except Exception:  # a single request's capture must not abort navigation
                logger.debug("capture handler failed for %s", request.url, exc_info=True)

        page = self._context.new_page()
        page.on("requestfinished", on_finished)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            if until is None:
                page.wait_for_timeout(settle_ms)
            else:
                waited = 0
                while waited < timeout_ms and not until(captured):
                    page.wait_for_timeout(poll_ms)
                    waited += poll_ms
                if not until(captured):
                    if diagnostic_path:
                        self._save_diagnostic(page, diagnostic_path)
                    if is_challenge_page(self._content(page)):
                        raise RenderBlocked(
                            f"Cloudflare challenge served instead of {url} "
                            f"(title={self._title(page)!r})"
                        )
        finally:
            page.close()
        return captured

    @staticmethod
    def _content(page) -> str | None:
        try:
            return page.content()
        except Exception:  # a page torn down mid-read is "unknown", not a block
            logger.debug("page content read failed", exc_info=True)
            return None

    @staticmethod
    def _title(page) -> str:
        try:
            return page.title()
        except Exception:
            return "?"

    @staticmethod
    def _save_diagnostic(page, path_base: str) -> None:
        """Dump the final page (HTML + best-effort screenshot) on a failed wait.

        Best-effort only — a diagnostic dump must never break a run, so every
        step is guarded. Files are overwritten each time, so at most one
        snapshot per path lingers on disk.
        """
        try:
            Path(f"{path_base}.html").write_text(page.content(), encoding="utf-8")
            logger.warning(
                "capture failed; saved diagnostic %s.html (final url=%s, title=%r)",
                path_base, page.url, page.title(),
            )
        except Exception:
            logger.debug("diagnostic HTML dump failed", exc_info=True)
        try:
            page.screenshot(path=f"{path_base}.png", timeout=5000)
        except Exception:
            logger.debug("diagnostic screenshot failed", exc_info=True)

    def post(self, url: str, *, headers: dict[str, str], data: str | bytes) -> Captured:
        """Replay a POST through the context's request API (shares cookies)."""
        headers = {"user-agent": self._user_agent, **headers}
        response = self._context.request.post(url, headers=headers, data=data)
        return Captured(
            method="POST",
            url=url,
            status=response.status,
            body=response.body(),
        )


class Browser:
    """A launched Chromium; hands out one isolated :class:`Session` at a time.

    Each :meth:`session` runs in a **fresh browser context** (its own cookies,
    cache and storage), so scraping several entry points in one run can't leak
    state between them — replaying a POST in one context never disturbs the next.
    Reusing a single context across unrelated navigations proved unreliable.
    """

    def __init__(self, browser, *, user_agent: str, locale: str, block_assets: bool):
        self._browser = browser
        self._user_agent = user_agent
        self._locale = locale
        self._block_assets = block_assets

    @contextmanager
    def session(self) -> Iterator[Session]:
        context = self._browser.new_context(
            user_agent=self._user_agent, locale=self._locale
        )
        if self._block_assets:
            context.route(
                "**/*",
                lambda route: (
                    route.abort()
                    if route.request.resource_type in _BLOCKED_RESOURCE_TYPES
                    else route.continue_()
                ),
            )
        try:
            yield Session(context, self._user_agent)
        finally:
            try:
                context.close()
            except Exception:
                logger.debug("context close failed", exc_info=True)


@contextmanager
def browser_session(
    *,
    user_agent: str,
    locale: str = "fr-FR",
    block_assets: bool = True,
    headless: bool = True,
) -> Iterator[Browser]:
    """Launch a headless Chromium and yield a :class:`Browser`.

    Raises :class:`RenderUnavailable` if Playwright is not installed or the
    browser cannot launch (missing system libraries, etc.) — callers catch that
    and skip. The browser is always closed on exit.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # optional dependency not installed
        raise RenderUnavailable(
            "Playwright is not installed; install it to scrape JS-rendered sites "
            "(.venv/bin/pip install playwright && "
            ".venv/bin/python -m playwright install --with-deps chromium)"
        ) from exc

    playwright = browser = None
    try:
        playwright = sync_playwright().start()
        try:
            browser = playwright.chromium.launch(headless=headless)
        except Exception as exc:  # browser missing / system libs missing
            raise RenderUnavailable(
                f"Chromium failed to launch ({exc}); run "
                "'.venv/bin/python -m playwright install --with-deps chromium'"
            ) from exc
        yield Browser(
            browser,
            user_agent=user_agent,
            locale=locale,
            block_assets=block_assets,
        )
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                logger.debug("browser close failed", exc_info=True)
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.debug("playwright stop failed", exc_info=True)

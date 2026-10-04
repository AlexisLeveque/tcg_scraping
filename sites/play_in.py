"""Play-in scraper — the first JS-rendered site (headless Chromium).

Play-in (play-in.com) is a Next.js storefront whose per-game catalogue grid is
**not** in the server HTML: it loads client-side via a React Query infinite
scroll that calls a Next.js **Server Action** (a POST to the catalogue URL whose
family-context argument is freshly *encrypted* on every render). There is no
server-rendered listing and no replayable JSON endpoint, so — unlike every other
site here — this one drives a headless browser via ``scraper.render`` to obtain
the data. See ``specs/play-in.md`` for the full reverse-engineering.

How ``fetch()`` works, per game:

1. Navigate the game's ``/catalogue`` page (assets blocked for speed). Hydration
   fires the page-1 Server Action; we capture its request (action id + the
   encrypted bound-arg blob + cookies) and its response (page 1 of products).
2. Replay pages 2..N cheaply by re-POSTing the *same* captured blob with only the
   plaintext ``page`` number changed — no extra browser navigation needed. This
   keeps the per-run cost to one navigation + a handful of POSTs per game.

The Server Action response is a Next.js *flight* stream (``text/x-component``);
the useful payload is a single line ``N:{"totalCount":…,"catalog":{"items":[…]}}``.
Its text is **double-encoded UTF-8** (the server's UTF-8 was decoded as cp1252
then re-encoded), so every string field is repaired with :func:`_fix`.

If Playwright / Chromium is not available on the host, ``fetch()`` logs one
warning and yields nothing (the run continues) — the cron box must have the
browser installed (see ``scraper/render.py`` and ``specs/play-in.md``).

If **no** game's catalogue could be captured, ``fetch()`` raises instead of
yielding nothing, so the run is a failure and the debounced alarm fires. A game
whose page is a Cloudflare challenge (``render.RenderBlocked``) is not retried:
since 2026-09-30 play-in has served an interactive Turnstile to the box on every
navigation, and before this the site retried it 3× per game every 5 minutes and
reported a green "fetched 0" for days. The challenge is reported rather than
retried blindly; getting past it (a hardened browser — see CLAUDE.md →
"Scraping philosophy") is the open follow-up. One game captured and the other
not still yields the first.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.render import RenderBlocked, RenderUnavailable, browser_session

logger = logging.getLogger(__name__)

# A recent desktop Chrome UA — the framework's default (Firefox 115) is fine too,
# but Play-in is Cloudflare-fronted so we present a mainstream browser identity.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

# How long to wait for the client-side catalogue action to land before giving up
# on one attempt. When it fires it does so within ~5s (measured); when it doesn't,
# it never will on that load — so a short budget fails fast. With images/media
# the only blocked resources a single load succeeds ~95% of the time, so a few
# cheap attempts make a missed game very unlikely while keeping the run bounded.
_CAPTURE_TIMEOUT_MS = 15000
# Fresh-context attempts per game (each ~95% on its own → ~5 nines over 3).
_MAX_ATTEMPTS = 3

# On a failed capture, the final page is dumped here (HTML + screenshot) so we
# can tell a hard block (Cloudflare challenge) from slow hydration. Overwritten
# each failure, so at most two files linger (one per game). logs/ is gitignored.
_DIAG_DIR = Path(__file__).resolve().parent.parent / "logs"

# Pull the encrypted bound-arg (form field name="1") out of the captured
# multipart Server Action body so we can replay it for later pages verbatim.
_BLOB_RE = re.compile(r'name="1"\r?\n\r?\n("(?:[^"\\]|\\.)*")')
_BOUNDARY_RE = re.compile(r"boundary=([^\s;]+)")


def _fix(text: str | None) -> str:
    """Repair Play-in's double-encoded UTF-8 (``"PokÃ©mon"`` → ``"Pokémon"``).

    The flight-stream bytes are the site's real UTF-8 that was decoded as
    Windows-1252 and re-encoded as UTF-8, so reversing that (``cp1252`` →
    ``utf-8``) restores the original. Pure-ASCII strings round-trip unchanged;
    on the rare byte that isn't valid cp1252, fall back to the input untouched.
    """
    if not text:
        return text or ""
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _slug(name: str) -> str:
    """Build a URL slug from a product name.

    Play-in serves a product for *any* slug in ``/fr/produit/<id>/<slug>`` (the
    id is what resolves it — a wrong slug still returns 200), so this only needs
    to be readable, not byte-exact to the site's canonical slug.
    """
    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    )
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", ascii_name.lower())).strip("-")


def _parse_catalog(body_text: str) -> dict | None:
    """Extract the ``{totalCount, itemsPerPage, catalog:{items:[…]}}`` payload.

    ``body_text`` is one Server Action flight response. The payload sits on a
    single ``N:{…}`` line; find it, strip the numeric prefix, and JSON-parse it.
    Returns ``None`` if no catalogue payload is present.
    """
    for line in body_text.splitlines():
        mo = re.match(r"^[0-9a-f]+:(\{.*\})\s*$", line)
        if not mo:
            continue
        try:
            obj = json.loads(mo.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "catalog" in obj:
            return obj
    return None


def _game(sp: dict) -> Game:
    """Map the product's ``family.transName`` to a Game (else OTHER)."""
    fam = _fix((sp.get("family") or {}).get("transName")).lower()
    if "one piece" in fam or "one-piece" in fam:
        return Game.ONE_PIECE
    if "pok" in fam:  # "Pokémon" (accents already repaired)
        return Game.POKEMON
    return Game.OTHER


def _price(sp: dict) -> str | None:
    """Displayed (after-discount) price as ``"6,90 €"``; ``None`` if no price."""
    amount = sp.get("sellPrice") or sp.get("priceWithoutDiscount")
    if not amount:  # None or 0 → no price yet (announced but unpriced)
        return None
    return f"{float(amount):.2f} €".replace(".", ",")


def _release(sp: dict) -> str | None:
    """Release date as ``"DD/MM/YYYY"``, or the site's approximate text."""
    iso = sp.get("releasedAt")
    if iso:
        try:
            return datetime.fromisoformat(iso).strftime("%d/%m/%Y")
        except ValueError:
            pass
    approx = _fix(sp.get("approximateReleaseDate"))
    return approx or None


def _availability(sp: dict) -> Availability:
    """Map ``schemaAvailability`` (+ ``sellable``) to an Availability.

    Play-in exposes a schema.org availability string directly. The pre-order
    split matters: ``PreOrder`` that is orderable now (``sellable``) is a real
    ``PREORDER``, while ``PreOrder`` not yet orderable is ``COMING_SOON`` — that
    transition is what fires the engine's ``PREORDER_OPEN`` event. Unknown
    strings fall back to the ``sellable``/``inWarehouse`` flags.
    """
    schema = (sp.get("schemaAvailability") or "").lower()
    sellable = bool(sp.get("sellable"))
    if "preorder" in schema or "presale" in schema:
        return Availability.PREORDER if sellable else Availability.COMING_SOON
    if "outofstock" in schema or "soldout" in schema:
        return Availability.OUT_OF_STOCK
    if "instock" in schema or "limitedavailability" in schema or "backorder" in schema:
        return Availability.IN_STOCK
    if sellable and sp.get("inWarehouse"):
        return Availability.IN_STOCK
    return Availability.UNKNOWN


def _to_product(sp: dict, base_url: str) -> Product | None:
    """Build a Product from one ``SealedProduct`` dict, or ``None`` if unusable."""
    pid = sp.get("_id")
    if not pid:
        return None
    name = _fix(sp.get("transName") or sp.get("name")).strip()
    if not name:
        return None
    return Product(
        id=str(pid),
        name=name,
        url=f"{base_url}/fr/produit/{pid}/{_slug(name)}",
        game=_game(sp),
        category=_fix((sp.get("category") or {}).get("transName")),
        price=_price(sp),
        release=_release(sp),
        availability=_availability(sp),
        image_url=sp.get("imageUrl") or None,
    )


@register
class PlayIn(BaseScraper):
    name = "play-in"
    base_url = "https://www.play-in.com"

    # One catalogue page per game (the game's whole sealed-product section).
    # gamme ids: 3 = Pokémon, 24 = One Piece (from the site nav).
    _catalogue_urls = [
        "https://www.play-in.com/fr/gamme/3/pokemon/catalogue",
        "https://www.play-in.com/fr/gamme/24/one-piece/catalogue",
    ]

    def fetch(self) -> Iterable[Product]:
        try:
            with browser_session(user_agent=_USER_AGENT) as browser:
                yield from self._fetch_all(browser)
        except RenderUnavailable as exc:
            logger.warning("[play-in] headless rendering unavailable, skipping: %s", exc)

    def _fetch_all(self, browser) -> Iterable[Product]:
        """Every game in turn; raise if not one of them produced a product.

        A warning and an empty yield is what a missing catalogue used to cost,
        and the runner read it as a successful run of a shop with no stock — so
        the Turnstile of 2026-09-30 went three days without an alarm. Raising
        here names the cause on the status board and in the alarm; the runner's
        own empty-catalogue guard would catch it too, but only as "0 produit".
        """
        any_product = False
        blocked: list[str] = []
        for url in self._catalogue_urls:
            try:
                for product in self._fetch_game_with_retry(browser, url):
                    any_product = True
                    yield product
            except RenderBlocked:
                blocked.append(url)
        if any_product:
            if blocked:
                logger.warning(
                    "[play-in] Cloudflare challenge on %s; other games captured",
                    ", ".join(blocked),
                )
            return
        if blocked:
            raise RuntimeError(
                f"challenge Cloudflare (Turnstile) sur {len(blocked)} catalogue(s) "
                f"sur {len(self._catalogue_urls)} — site inaccessible au navigateur "
                "headless (diagnostic : logs/play-in-fail-*.html)"
            )
        raise RuntimeError(
            "aucun catalogue capturé (0 produit sur "
            f"{len(self._catalogue_urls)} jeux) — voir logs/play-in-fail-*.html"
        )

    def _fetch_game_with_retry(self, browser, url: str) -> Iterable[Product]:
        """Fetch one game in an isolated context, retrying on any failure.

        A fresh context per game keeps them fully isolated. A single load lands
        the catalogue ~95% of the time, and the headless browser can also raise a
        transient error mid-navigation; both are treated the same — warn and
        retry (up to ``_MAX_ATTEMPTS``), then move on. One flaky game must never
        abort the other (or the run).

        A Cloudflare challenge (``RenderBlocked``) is the exception: it is
        re-raised at once, because it is not the flaky ~5% — reloading lands on
        the same interstitial, and every retry is one more navigation spent
        against a site that is refusing us.
        """
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                with browser.session() as session:
                    products = list(self._fetch_game(session, url))
            except RenderBlocked as exc:
                logger.warning("[play-in] %s", exc)
                raise
            except Exception as exc:  # transient browser/navigation failure
                logger.warning("[play-in] fetch error for %s: %s", url, exc)
                products = []
            if products:
                yield from products
                return
            if attempt < _MAX_ATTEMPTS:
                logger.info("[play-in] retrying %s (attempt %d)", url, attempt + 1)

    def _fetch_game(self, session, url: str) -> Iterable[Product]:
        """Navigate one catalogue, then replay its remaining pages."""
        game = "pokemon" if "pokemon" in url else "one-piece"
        captured = session.capture(
            url,
            keep=self._is_catalog_action,
            # Wait until the catalogue action response has actually arrived,
            # rather than a fixed delay — the fetch is client-side and its
            # timing varies (and differs between the two games). Match on raw
            # bytes so the poll never re-decodes bodies while waiting.
            until=lambda caps: any(b"SealedProduct" in c.body for c in caps),
            timeout_ms=_CAPTURE_TIMEOUT_MS,
            # On failure, dump the page so we can see why (Cloudflare vs. slow).
            diagnostic_path=str(_DIAG_DIR / f"play-in-fail-{game}"),
        )
        action = next((c for c in captured if b"SealedProduct" in c.body), None)
        if action is None:
            logger.warning(
                "[play-in] no catalogue data captured for %s "
                "(diagnostic: logs/play-in-fail-%s.html)",
                url, game,
            )
            return

        env = _parse_catalog(action.text)
        if env is None:
            logger.warning("[play-in] could not parse catalogue payload for %s", url)
            return

        seen: set[str] = set()
        yield from self._emit(env, seen)

        total = env.get("totalCount") or 0
        per_page = env.get("itemsPerPage") or 50
        last_page = math.ceil(total / per_page) if per_page else 1
        if last_page <= 1:
            return

        params = self._action_params(action)
        if params is None:
            logger.warning("[play-in] missing Server Action params for %s; page 1 only", url)
            return
        action_id, blob, content_type, boundary = params
        for page in range(2, last_page + 1):
            body = self._replay(session, url, action_id, blob, content_type, boundary, page)
            env = _parse_catalog(body)
            if env is None:
                logger.warning("[play-in] page %d parse failed for %s", page, url)
                continue
            yield from self._emit(env, seen)

    def _emit(self, env: dict, seen: set[str]) -> Iterable[Product]:
        for item in env.get("catalog", {}).get("items", []):
            sp = item.get("sealedProduct")
            if not sp:
                continue
            product = _to_product(sp, self.base_url)
            if product is not None and product.id not in seen:
                seen.add(product.id)
                yield product

    @staticmethod
    def _is_catalog_action(method: str, url: str, headers: dict) -> bool:
        """Match the catalogue Server Action POST (cheap — no body access)."""
        return (
            method == "POST"
            and url.split("?", 1)[0].endswith("/catalogue")
            and any(h.lower() == "next-action" for h in headers)
        )

    @staticmethod
    def _action_params(action) -> tuple[str, str, str, str] | None:
        """Pull (action id, encrypted blob, content-type, boundary) for replay."""
        action_id = action.request_headers.get("next-action")
        content_type = action.request_headers.get("content-type", "")
        blob_match = _BLOB_RE.search(action.request_post_data or "")
        boundary_match = _BOUNDARY_RE.search(content_type)
        if not (action_id and blob_match and boundary_match):
            return None
        return action_id, blob_match.group(1), content_type, boundary_match.group(1)

    @staticmethod
    def _replay(session, url, action_id, blob, content_type, boundary, page) -> str:
        """Re-POST the Server Action for ``page``, reusing the encrypted blob."""
        arg0 = json.dumps(
            ["$@1", {"page": page, "filters": {}, "orderBy": []}],
            separators=(",", ":"),
        )
        body = "\r\n".join(
            [
                f"--{boundary}",
                'Content-Disposition: form-data; name="1"',
                "",
                blob,
                f"--{boundary}",
                'Content-Disposition: form-data; name="0"',
                "",
                arg0,
                f"--{boundary}--",
                "",
            ]
        )
        captured = session.post(
            url,
            headers={"Next-Action": action_id, "content-type": content_type},
            data=body,
        )
        return captured.text

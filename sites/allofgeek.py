"""allofgeek.store scraper — catalogue inlined in the homepage.

All of Geek is a Belgian shop (Pokémon, One Piece, Magic, Yu-Gi-Oh, Lorcana,
Kayou…). On 2026-12-22 it left WooCommerce for a custom PHP storefront:
``/wp-json/`` is gone and the homepage carries the whole catalogue as a
``const data=[...]`` array, from which the browser builds every grid and filter.
See ``specs/allofgeek.md``.

One request per run (``GET /``), no pagination. Plain browser headers would get
the page; no ``throttle_group``. The cart endpoints (``/?pulse22``,
``/?test=panier``) are writes and are never called.

The new shop kept the WooCommerce post ids, so the ids stay bare integers and
dedup / price history carry over. There are no product pages: the URL is the
homepage with a ``#produit-<id>`` fragment, only there to keep URLs distinct.

Sold-out items can stay listed but also get removed, hence
``absence_means_unavailable`` — which is only safe because a bad payload
**raises** rather than yielding a partial catalogue.

Availability is the ``pre`` flag (or a ``Précommande`` name prefix — the flag is
the main tell, most pre-orders carry no prefix) crossed with ``stock``.

**Shop on pause**: the owner can take the store offline, answering 503 with a
« Boutique en pause » notice (seen on the old platform, 2026-12-19); that one
answer is ``SiteClosed`` (🔒 on the board, no alarm). How the new platform
pauses is not yet seen, so a 200 page with that notice and no catalogue is
``SiteClosed`` too; a page with neither still raises. The page is fetched with
``impersonate="chrome"`` because that transport does not retry: on ``requests``,
urllib3 retries a 503 three times and then raises ``RetryError`` without the
body we need to read.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper, SiteClosed
from scraper.classify import extract_language
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

_DATA_MARKER = "const data="
# Without any of these an item cannot be identified or graded.
_REQUIRED_KEYS = ("i", "name", "stock", "pre")

# Not sealed cards, yet some are filed under "Pokémon" (the Switch games), so
# the core cannot tell them apart.
_SKIP_CATEGORY = "accessoires"
_SKIP_NAME_RE = re.compile(
    r"\b(?:nintendo|switch|console|cartouche|yahtzee|monopoly|dobble|boxbreak|"
    r"assurance|pca|psa)\b"
)
_PREORDER_PREFIX_RE = re.compile(r"^\W*pre-?commande\b")
_RELEASE_RE = re.compile(r"Date de sortie\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})(?!\d)", re.I)
_PAUSE_RE = re.compile(r"boutique\s+en\s+pause", re.I)


@register
class Allofgeek(BaseScraper):
    name = "allofgeek"
    base_url = "https://www.allofgeek.store"
    # For the pause page, not for any anti-bot reason (see module docstring).
    impersonate = "chrome"
    absence_means_unavailable = True
    # Multi-game shop: no game_hint.

    def fetch(self) -> Iterable[Product]:
        for item in _catalogue(self._homepage()):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _homepage(self) -> str:
        # Local import, so a box without curl_cffi fails this site only (see
        # sites/hakucards.py).
        from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

        try:
            return self.get(self.base_url + "/")
        except CurlHTTPError as exc:
            resp = exc.response
            if getattr(resp, "status_code", None) == 503 and _PAUSE_RE.search(
                resp.text or ""
            ):
                raise SiteClosed(
                    f"{self.name}: boutique en pause (HTTP 503 « Boutique en pause »)"
                ) from exc
            raise

    def _parse_item(self, item: dict) -> Product | None:
        pid = str(item["i"])
        name = " ".join(item["name"].split())
        category = item.get("cat") or ""
        text = normalize(name)
        if normalize(category) == _SKIP_CATEGORY or _SKIP_NAME_RE.search(text):
            return None
        pre = bool(item["pre"]) or bool(_PREORDER_PREFIX_RE.search(text))
        release = _RELEASE_RE.search(item.get("desc") or "")
        image = item.get("img")
        return Product(
            id=pid,
            name=name,
            url=f"{self.base_url}/#produit-{pid}",
            price=_price(item.get("price")),
            release=release.group(1) if release else None,
            availability=_availability(bool(item["stock"]), pre),
            image_url=self.absolute(image) if image else None,
            category=category,
            language=extract_language(name),
        )


def _catalogue(page: str) -> list[dict]:
    """The inlined catalogue array. Raises ``ValueError`` on anything unexpected
    (``SiteClosed`` for a pause notice served in place of the catalogue).

    All or nothing: with ``absence_means_unavailable``, a partial list would
    rewrite every missing product as sold out. An empty list is returned as is,
    for the runner's empty-catalogue guard to judge.
    """
    start = page.find(_DATA_MARKER)
    if start < 0:
        # The owner's pause notice may come with a 200 rather than the old
        # platform's 503: no catalogue *and* the notice is a closure, not a break.
        if _PAUSE_RE.search(page):
            raise SiteClosed("allofgeek: boutique en pause (« Boutique en pause »)")
        raise ValueError(f"allofgeek: no '{_DATA_MARKER}' on the homepage")
    # raw_decode, not a regex: names and descriptions are free text.
    data, _ = json.JSONDecoder().raw_decode(page, start + len(_DATA_MARKER))
    if not isinstance(data, list):
        raise ValueError("allofgeek: the catalogue is not a list")
    for item in data:
        if not isinstance(item, dict) or any(
            item.get(key) in (None, "") for key in _REQUIRED_KEYS
        ):
            raise ValueError(f"allofgeek: unexpected catalogue item: {item!r:.200}")
    return data


def _price(cents: object) -> str | None:
    """``price`` is the unit price in cents (``lotUnit`` is a quantity discount)."""
    if not isinstance(cents, int) or cents <= 0:
        return None
    return f"{cents / 100:.2f}".replace(".", ",") + " €"


def _availability(in_stock: bool, pre: bool) -> Availability:
    if pre:
        return Availability.PREORDER if in_stock else Availability.COMING_SOON
    return Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK

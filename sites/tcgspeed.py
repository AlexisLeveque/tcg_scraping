"""TCGSpeed scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's single built-in ``all`` collection
(a strict superset of every other collection, including the empty ``pokemon``
hub and the partial ``one-piece`` collection); see ``specs/tcgspeed.md``
"Request budget" for why this one listing is the minimal covering set. The
central ``config.KEYWORDS`` filter narrows the 385-product catalogue down to
Pokémon/One Piece by title.

Availability is a plain ``IN_STOCK``/``OUT_OF_STOCK`` map on
``variants[0]["available"]`` — this site exposes no pre-order-specific signal
at all (no tag, no title prefix, no reliable release-date field; see spec's
Availability mapping). ``PREORDER_OPEN`` will never fire for this site, and
that is intentional, not a gap.

``category`` is deliberately left unset (spec gotcha #1): ``tags`` carry real
set/game info but the same generic tags (``"Pokémon"``, ``"One Piece Card
Game"``) also appear on multi-TCG accessories tagged for SEO, so a tag-based
category would misroute those into the per-game Discord channels.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"(?:Date de sortie|sortie le|disponible le)[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})",
    re.I,
)


@register
class TcgSpeed(BaseScraper):
    name = "tcgspeed"
    base_url = "https://tcgspeed.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's built-in "all products" collection is a strict superset of
    # every other collection (including the empty `pokemon` hub and the
    # partial `one-piece` collection) — see spec's "Request budget" for why
    # this single listing is the minimal covering set. The central
    # config.KEYWORDS filter narrows this down to Pokémon/One Piece.
    _collection_handle = "all"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self, self._collection_handle):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived or when the
        product has no variants (malformed API response).
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        name = (p.get("title") or "").strip()

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=Availability.IN_STOCK if available else Availability.OUT_OF_STOCK,
            image_url=image_url,
            category="",  # deliberately unset — see spec gotcha #1
        )

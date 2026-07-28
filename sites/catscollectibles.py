"""Cat's Collectibles pre-sale scraper.

Shopify storefront; the whole-catalog root ``products.json`` API (not a
``/collections/<handle>/products.json``) gives full Pokémon + One Piece
coverage in 2 requests/run — see specs/catscollectibles.md "Request budget"
for why the per-game/per-language collections (8+ requests) were rejected.

The catalogue is genuinely multi-TCG (Yu-Gi-Oh, Magic, Lorcana, Dragon Ball,
figures, accessories…) and product titles frequently carry no "Pokemon"/
"One Piece" wording at all — the game only shows up in Shopify ``tags``. So
``category`` here folds in ``tags`` (not just ``product_type``), which is
what lets the central ``KEYWORDS`` filter in ``scraper/filters.py`` find them
at all — see specs/catscollectibles.md gotcha #1, the single most important
detail in this spec. This scraper does not pre-filter by game/type itself;
it yields everything with a valid id + variant and lets the core engine
narrow it down.

The root ``products.json`` endpoint has no collection handle, so this site
calls ``scraper.shopify.iter_collection_products()`` with no handle — the
shared helper's store-wide mode, which keeps the pagination guards in the one
place the rest of the Shopify sites get them from.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

PREORDER_RE = re.compile(r"pre-?order", re.I)
RELEASE_RE = re.compile(r"Release\s*(?:s|d)?\s*(?:date)?\s*:\s*([^<\n]{3,60})", re.I)


@register
class CatsCollectibles(BaseScraper):
    name = "catscollectibles"
    base_url = "https://www.catscollectiblestcg.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # US/English store; untagged names would otherwise default to "French" via
    # scraper.filters.is_french and wrongly qualify for the French-only deal
    # channels — see specs/catscollectibles.md gotcha #2.
    language_hint = "en"

    def fetch(self) -> Iterable[Product]:
        """Paginate the root ``products.json`` and yield every product.

        Accumulates by id across pages before yielding (cheap insurance
        against a live catalogue reordering an item across the page-1/page-2
        boundary mid-run — see specs/catscollectibles.md "Dedup note").
        """
        by_id: dict[str, Product] = {}
        for p in iter_collection_products(self):
            product = self._parse_product(p)
            if product is not None:
                by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived or when the
        product has no variants (malformed API response).
        """
        product_id = str(p.get("id", ""))
        if not product_id:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} USD" if raw_price else None
        available = bool(v.get("available"))
        name = p.get("title", "").strip()

        # See spec gotcha #1: tags, not just product_type, carry the game —
        # the central keyword filter only looks at name + category.
        tags = p.get("tags") or []
        category = ", ".join(filter(None, [p.get("product_type", ""), *tags]))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1).strip() if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(name, available),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(name: str, available: bool) -> Availability:
        """Map the title's pre-order marker + ``available`` to Availability.

        There is no ``Preorder`` tag on this store — the *only* pre-order
        signal is the literal ``*Pre-order*``/``*PREORDER*`` marker in the
        product title, combined with ``available`` for the pending vs. open
        split (see specs/catscollectibles.md "Availability mapping"):

        - marker + ``available == False`` → ``COMING_SOON`` (pre-order pending)
        - marker + ``available == True``  → ``PREORDER`` (pre-order open)
        - no marker, ``available == True``  → ``IN_STOCK``
        - no marker, ``available == False`` → ``OUT_OF_STOCK``
        """
        is_preorder = bool(PREORDER_RE.search(name))
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

"""Outpost Brussels pre-sale scraper.

Outpost Brussels (outpostbrussels.be) is a Shopify storefront; the
``/collections/<handle>/products.json`` JSON API is used instead of HTML
parsing, matching the approach in ``sites/ludisphere.py``.

The whole catalogue is read from the store-wide root ``/products.json``
(~1,850 products, 8 requests/run) and the central filter keeps what is
Pokémon/One Piece.

Until 2026-10-03 this read three collections (``precommande-pokemon``,
``pokemon``, ``one-piece-1``; 4 requests), and they stopped covering the shop:
the ``pokemon`` collection does not hold every Pokémon product. The coverage
audit found the in-stock ME3 ETBs (FR and EN) never tracked, and 19 "30e
Anniversaire" products that left ``precommande-pokemon`` on release and never
entered ``pokemon`` — still published, but silently dropped from tracking, so a
restock could not alert. Whatever rule the shop's smart collections follow, the
root endpoint lists every published product, at one request more per run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"(?:Release date|Date de sortie)\s*:?\s*([0-9]{4}-[0-9]{2}-[0-9]{2})"
)

# `product_type` values naming a non-sealed class (see `_parse_product`).
_ACCESSORY_TYPES = {"accessories"}


@register
class Outpost(BaseScraper):
    name = "outpost"
    base_url = "https://outpostbrussels.be"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        """Read the store-wide root ``/products.json`` (~1,850 products, 8 pages).

        Every game the shop sells comes back; the central keyword gate keeps
        the Pokémon/One Piece ones, fed by ``category = product_type`` ("Pokemon",
        "One Piece") for the titles that do not name their game. The guarded,
        page-capped pagination loop lives in ``scraper.shopify``.

        A page boundary can shift while the shop edits a product mid-read, so
        the same id may come back twice; keep one per id, last wins.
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
        # The root catalogue also serves the shop's accessory shelf, and an
        # acrylic case named "Pokémon - Arkane Shield - Protection Acrylique
        # ETB" passes the central keyword gate. The shop types that shelf
        # "Accessories" outright, so the class is dropped on the whole type.
        if (p.get("product_type") or "").strip().lower() in _ACCESSORY_TYPES:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))
        tags = p.get("tags", [])

        m = RELEASE_RE.search(p.get("body_html", ""))
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(tags, available),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(tags: list[str], available: bool) -> Availability:
        """Map Shopify ``tags``/``available`` to an Availability value.

        For pre-order items, ``available`` is the "can I order it *now*" signal:
        a ``Preorder``-tagged product sits at ``available: false`` while it is
        merely *announced* (the site shows it as out of stock), then flips to
        ``available: true`` when the pre-order actually opens. We split those
        two states so a notification fires on the transition (``COMING_SOON`` →
        ``PREORDER`` yields a ``PREORDER_OPEN`` event in ``scraper.diff``):

        - ``Preorder``/``Preorders`` in tags, ``available == True``  → ``PREORDER``
          (pre-order open — orderable now, has a real price)
        - ``Preorder``/``Preorders`` in tags, ``available == False`` → ``COMING_SOON``
          (announced but not yet orderable; shown "out of stock" on the site)
        - no pre-order tag, ``available == True``  → ``IN_STOCK``
        - no pre-order tag, ``available == False`` → ``OUT_OF_STOCK``
        """
        norm_tags = {t.lower() for t in tags}
        is_preorder = "preorder" in norm_tags or "preorders" in norm_tags
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

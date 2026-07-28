"""Ludisphere pre-sale scraper.

Ludisphere is a French TCG shop that sells One Piece, Magic: The Gathering,
Star Wars Unlimited, Dragon Ball Super, Final Fantasy TCG, and Riftbound.
Pokémon TCG is **not sold here** — the only Pokémon-labelled items are Ultra Pro
accessories in a clearance collection, which the engine's keyword filter will
correctly exclude.

Two Shopify collections are scraped for full coverage:

- ``precommandes-1`` — all active pre-orders across every TCG game.
- ``one-piece-card-game-precommande`` — the One Piece catalogue, including
  released products, so that PREORDER → IN_STOCK transitions are detected when
  a product graduates.

The Shopify JSON API (``/collections/<handle>/products.json``) is used instead
of HTML parsing: it is a stable, documented endpoint that returns clean
structured data and avoids CSS-selector fragility.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class Ludisphere(BaseScraper):
    name = "ludisphere"
    base_url = "https://ludisphere.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # All active pre-orders (all games) + the One Piece catalogue so that
    # availability transitions (PREORDER → IN_STOCK) are detected.
    _collections = [
        "precommandes-1",
        "one-piece-card-game-precommande",
    ]

    def fetch(self) -> Iterable[Product]:
        for handle in self._collections:
            yield from self._scrape_collection(handle)

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        """Paginate through a Shopify collection JSON API and yield Products.

        The stop condition is an empty ``products`` array in the response —
        the server returns HTTP 200 with ``{"products": []}`` once past the
        last page, so only the absence of items is reliable.
        """
        page = 1
        while True:
            url = (
                f"{self.base_url}/collections/{handle}"
                f"/products.json?limit=250&page={page}"
            )
            data = json.loads(self.get(url))
            products = data.get("products", [])
            if not products:
                break
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            page += 1

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived or when the
        product has no variants (malformed API response).
        """
        product_id = str(p.get("id", ""))
        if not product_id:
            return None

        title = p.get("title", "").strip()
        handle = p.get("handle", "")
        url = f"{self.base_url}/products/{handle}"

        variants = p.get("variants", [])
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        tags = p.get("tags", [])
        availability = self._availability(tags, available)

        images = p.get("images", [])
        image_url = images[0]["src"] if images else None

        # Use "One Piece" as the category when the product is tagged as such.
        # This ensures the engine's keyword filter matches via category in
        # addition to the product name, making One Piece detection robust even
        # for products whose title is unexpectedly phrased.  Fall back to the
        # Shopify product_type ("JCC/JCE") for all other products.
        if "One Piece" in tags:
            category = "One Piece"
        else:
            category = p.get("product_type", "")

        return Product(
            id=product_id,
            name=title,
            url=url,
            price=price,
            release=None,  # not available in the Shopify storefront products API
            availability=availability,
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(tags: list[str], available: bool) -> Availability:
        """Map Shopify ``tags`` and ``available`` flag to an Availability value.

        The site uses a third-party Shopify preorder app (SD PreOrder) that
        controls the ``available`` flag independently of native Shopify
        inventory: ``available: true`` means the pre-order app has open slots;
        ``available: false`` means the quota is exhausted or unreleased.

        Mapping (per site spec):

        - ``"precommande"`` in tags + ``available == True``  → ``PREORDER``
        - ``"precommande"`` in tags + ``available == False`` → ``OUT_OF_STOCK``
        - ``"precommande"`` not in tags + ``available == True``  → ``IN_STOCK``
        - ``"precommande"`` not in tags + ``available == False`` → ``OUT_OF_STOCK``
        """
        is_preorder = "precommande" in tags
        if is_preorder and available:
            return Availability.PREORDER
        if is_preorder:
            return Availability.OUT_OF_STOCK
        if available:
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

"""Outpost Brussels pre-sale scraper.

Outpost Brussels (outpostbrussels.be) is a Shopify storefront; the
``/collections/<handle>/products.json`` JSON API is used instead of HTML
parsing, matching the approach in ``sites/ludisphere.py``.

Three hardcoded collections give full coverage in 4 requests/run:

- ``precommande-pokemon`` — Pokémon pre-orders only (1 page).
- ``pokemon`` — the full Pokémon catalogue (2 pages) — catches PREORDER →
  IN_STOCK graduation, since pre-order items are absent from this listing
  while still pre-ordered.
- ``one-piece-1`` — the full One Piece catalogue, including its pre-orders
  (there is no dedicated One Piece pre-order collection).

Fetch order matters: ``precommande-pokemon`` is scraped first, then the two
catalogues, so that on the rare day a product briefly appears in both a
pre-order listing and a catalogue, the catalogue's more-current view wins
when we dedupe same-run duplicate ids in ``fetch()`` (see gotcha #1 in
``specs/outpost.md``).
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

    # Order matters: fetch the pre-order-only listing first, then the full
    # catalogues, so that on overlap days (item present in both) the
    # catalogue's more-current view wins when we dedupe by id below.
    _collections = [
        "precommande-pokemon",  # Pokémon pre-orders only (1 page)
        "pokemon",               # full Pokémon catalogue (2 pages) — catches releases
        "one-piece-1",           # full One Piece catalogue incl. its pre-orders (1 page)
    ]

    def fetch(self) -> Iterable[Product]:
        # Same product id can legitimately appear in two listings within a
        # single run (e.g. a Pokémon item mid-transition from pre-order to
        # released). Accumulate by id so each run yields at most one Product
        # per id, with later listings overwriting earlier ones.
        by_id: dict[str, Product] = {}
        for handle in self._collections:
            for product in self._scrape_collection(handle):
                by_id[product.id] = product
        yield from by_id.values()

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        """Fetch, paginate, and parse one collection's products.json.

        The guarded pagination loop (page cap + non-JSON handling) lives in the
        shared ``scraper.shopify`` helper; here we just parse each raw product.
        """
        for p in iter_collection_products(self, handle):
            product = self._parse_product(p)
            if product is not None:
                yield product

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

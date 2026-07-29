"""GamesAvenue scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's own master, single-game category
collections (``pokemon`` and ``one-piece-1``); see ``specs/gamesavenue.md`` for
why these two collections are a complete, minimal-request covering set.

Pre-order state comes from two independent signals — a manual ``précommande``
tag and a "Date de sortie" parsed out of ``body_html`` — with
``variants[0]["available"]`` deciding pending (``COMING_SOON``) vs open
(``PREORDER``). No live product exercises the open branch today (spec gotcha
#1); it is the forward-looking mapping for the next real pre-order.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

# Label-anchored and site-specific; the date shapes it captures are the ones
# `scraper.dates_fr` can parse.
RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)

# The store's pre-order tag, accent-stripped: staff tag by hand, so match it
# through `normalize` rather than requiring the exact "précommande" spelling.
PREORDER_TAG = "precommande"


@register
class GamesAvenue(BaseScraper):
    name = "gamesavenue"
    base_url = "https://gamesavenue.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's own master, single-game collections — see spec's "Request
    # budget" for why these 2 (and only these 2) are fetched.
    _collections = ["pokemon", "one-piece-1"]

    def fetch(self) -> Iterable[Product]:
        # The `pokemon` collection rule is disjunctive over tag *and* title, so
        # a crossover/mis-tagged item could surface in both collections within a
        # run. Accumulate by id so each run yields at most one Product per id.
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

        tags = {normalize(t) for t in (p.get("tags") or [])}
        has_preco_tag = PREORDER_TAG in tags

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None
        release_is_future = bool(release) and is_future(release)

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=(p.get("title") or "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, has_preco_tag, release_is_future),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(
        available: bool, has_preco_tag: bool, release_is_future: bool
    ) -> Availability:
        # The tag / future release date only decide *whether this is a pre-order
        # at all*; `available` alone decides pending vs orderable-now.
        if has_preco_tag or release_is_future:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

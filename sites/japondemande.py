"""Jap'On Demande pre-sale scraper.

Jap'On Demande (japondemande.com) is a Shopify storefront selling Japanese-import
Pokémon and One Piece card products; the ``/collections/<handle>/products.json``
JSON API is used instead of HTML parsing, matching the approach in
``sites/outpost.py``.

Two hardcoded, single-game collections give full coverage in 5 requests/run:

- ``cards-games-pokemon`` — the Pokémon Card Game collection (1 page).
- ``cards-anime-one-piece`` — the One Piece Card Game collection (4 pages).

Both collections mix single cards in with sealed products (displays, boosters,
starters, coffrets…) — this scraper is scoped to sealed products only, so
non-sealed items are filtered out client-side using the shared
``scraper.filters.is_card_product`` predicate (see spec gotcha #1).

There is no "coming soon / no price yet" state on this store (every product
always has a real numeric price); instead a future "Date de sortie" (release
date) in ``body_html`` combined with ``variants[0]["available"]`` stands in for
the pre-order announce → open workflow, exactly mirroring the pattern in
``sites/outpost.py``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

import config
from scraper.base import BaseScraper
from scraper.filters import is_card_product
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(r"Date de sortie\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", re.I)


@register
class JaponDemande(BaseScraper):
    name = "japondemande"
    base_url = "https://japondemande.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The whole catalogue is Japanese import, and the titles say so nowhere —
    # without this the untagged names read as French (scraper.filters.is_french)
    # and JP products land in the French-only curated deal channels.
    language_hint = "jp"

    # Hardcoded, single-game card-game collections (see specs/japondemande.md
    # "Request budget" for why these two — and only these two — are fetched).
    _collections = [
        "cards-games-pokemon",     # Pokémon Card Game (1 page)
        "cards-anime-one-piece",   # One Piece Card Game (4 pages)
    ]

    def fetch(self) -> Iterable[Product]:
        for handle in self._collections:
            yield from self._scrape_collection(handle)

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

        Returns ``None`` when no stable ``id`` can be derived, when the
        product has no variants (malformed API response), or when the
        product doesn't look like a sealed card product (see spec gotcha #1
        — these collections mix in hundreds of individual single cards, whose
        titles also contain "Pokemon"/"One Piece" so the central keyword
        filter can't drop them).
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

        body_html = p.get("body_html", "")
        m = RELEASE_RE.search(body_html)
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        product = Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(release, available),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

        if not is_card_product(product, config.CARD_KEYWORDS):
            return None  # single card / accessory — out of scope, see gotcha #1

        return product

    @staticmethod
    def _availability(release: str | None, available: bool) -> Availability:
        """Derive availability from the parsed release date and orderability.

        - future ``release`` + ``available`` → ``PREORDER`` (open, orderable now)
        - future ``release`` + not ``available`` → ``COMING_SOON`` (announced,
          not yet orderable — the state that must exist for ``PREORDER_OPEN``
          to ever fire; not observed in the fixture, but kept per the spec)
        - no ``release`` (or a past/unparseable one) → ``IN_STOCK`` /
          ``OUT_OF_STOCK`` based on ``available``

        The date is hand-written in ``body_html`` by the shop, so an impossible
        value like ``35/07/2026`` (or a ``MM/DD`` transposition giving month 25)
        can slip through ``RELEASE_RE``. Guard ``strptime`` so one bad date
        doesn't raise and abort the whole site's run — treat it as no release.
        """
        if release:
            try:
                release_date = datetime.strptime(release, "%d/%m/%Y").date()
            except ValueError:
                release_date = None
            if release_date and release_date > datetime.now().date():
                return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

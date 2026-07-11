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

import json
import logging
import re
from collections.abc import Iterable
from datetime import datetime

import config
from scraper.base import BaseScraper
from scraper.filters import is_card_product
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

RELEASE_RE = re.compile(r"Date de sortie\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", re.I)

# Shopify's hard cap for products.json; also our stop signal — a page that
# comes back shorter than this is the last one, so we never spend an extra
# request confirming an empty page.
PAGE_SIZE = 250

# Hard ceiling on pages per collection: normal collections are 1–4 pages, so
# this is generous headroom (5000 items) while bounding the request loop if the
# endpoint ever ignores ?page and keeps returning a full page (WAF, edge cache).
MAX_PAGES = 20


@register
class JaponDemande(BaseScraper):
    name = "japondemande"
    base_url = "https://japondemande.com"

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
        """Paginate through a Shopify collection JSON API and yield Products.

        Stops as soon as a page returns fewer than ``PAGE_SIZE`` products (the
        last page), so a single-page collection costs exactly one request
        rather than two. Bounded by ``MAX_PAGES`` so a misbehaving endpoint
        can't spin an unbounded request loop.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/collections/{handle}"
                f"/products.json?limit={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                # A non-JSON body (Cloudflare interstitial, HTML error page)
                # would otherwise abort the whole site run; warn and give up on
                # this collection so the other collection still yields.
                logger.warning(
                    "[japondemande] non-JSON response for %s; skipping rest of collection",
                    url,
                )
                return
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                return
        logger.warning(
            "[japondemande] collection %s hit the %d-page cap; results may be truncated",
            handle, MAX_PAGES,
        )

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

"""Figuyatta scraper — WooCommerce Store API JSON, no HTML scraping.

Not a Shopify site — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``), the
same endpoint WooCommerce's own Cart/Checkout blocks use (same API family as
``sites/konobacards.py``).

Figuyatta is primarily an anime/manga figure & goods store with a small
dedicated TCG section. Unlike konobacards, a text ``search=`` query here is
the *wrong* choice — the catalogue is dominated by non-TCG merch sharing the
game name (``search=pokemon`` returns ~172 hits site-wide vs. 26 real TCG
products) — so this scraper instead filters by the site's own two clean,
dedicated **leaf** product categories: Pokémon TCG (id 422) and One Piece
Card Game (id 423). See ``specs/figuyatta.md`` "Redundant listings dropped".

There is no dedicated pre-order category — pre-order state is conveyed by the
``add_to_cart.text`` button label (``"Précommander"``), combined with
``is_in_stock`` to split pending (``COMING_SOON``) vs. open (``PREORDER``).
Both branches are exercised in tests (the real fixture only has pending
examples; the open branch is validated against
``fixtures/figuyatta_preorder_open_sample.json``).

Language is set explicitly per-item from the product's own ``tags`` array
(``fr``/``en``/``jp``/``cn``/``kr``) rather than left to the central
name-only heuristic, which has no notion of ``CN``/``KR`` markers and would
silently misroute Chinese/Korean imports as French. The tags are not
infallible, though, so a ``fr`` tag is dropped when the name says otherwise
— see ``_parse_item``.
"""

from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import is_french
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's confirmed hard cap (per_page=150 returns HTTP 400); also our
# stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages per category, in case the endpoint ever ignores ?page
# and keeps returning a full page (WAF, edge cache). Both categories fit in a
# single page today (26 and 12 products), so this is generous headroom.
MAX_PAGES = 10

# Product tag slugs the site uses to mark a product's language variant.
_LANG_TAG_SLUGS = {"fr", "en", "jp", "cn", "kr"}

# Shared parent category every TCG product also carries alongside its own
# leaf — not useful as a specific label (see spec's field mapping for
# `category`).
_PARENT_CATEGORY_NAME = "Cartes / TCG"


@register
class Figuyatta(BaseScraper):
    name = "figuyatta"
    base_url = "https://www.figuyatta.com"

    # WooCommerce Store API, filtered by the site's own dedicated leaf
    # category per game — not a text search (see module docstring / spec's
    # "Redundant listings dropped" for why search=pokemon would pull in
    # ~150 non-TCG merch items here). Static, immutable term ids confirmed
    # during recon; no discovery request needed at runtime.
    _category_ids = [422, 423]  # Pokémon TCG, One Piece Card Game

    def fetch(self) -> Iterable[Product]:
        for category_id in self._category_ids:
            yield from self._scrape_category(category_id)

    def _scrape_category(self, category_id: int) -> Iterable[Product]:
        """Paginate ``category=category_id`` and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON body ends this
        category cleanly rather than aborting the whole site run — the
        runner materialises ``fetch()`` with ``list()``, so an exception here
        would discard every product already yielded, not just the failed
        page.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; skipping rest of category",
                    self.name, url,
                )
                return
            if not data:
                return

            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] category %s hit the %d-page cap; results may be truncated",
            self.name, category_id, MAX_PAGES,
        )

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        name = html.unescape(item.get("name", ""))

        price = None
        minor = (item.get("prices") or {}).get("price")
        if minor not in (None, ""):
            price = f"{int(minor) / 100:.2f}".replace(".", ",") + " €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_preorder = (item.get("add_to_cart") or {}).get("text") == "Précommander"
        availability = self._availability(price, is_preorder, is_in_stock)

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        categories = item.get("categories") or []
        # Unlike konobacards, categories are not mutually exclusive here:
        # every target product also carries the shared parent alongside its
        # own leaf. Prefer the leaf (non-parent) entry for a specific label.
        leaf = [c for c in categories if c.get("name") != _PARENT_CATEGORY_NAME]
        category = (leaf or categories)[0].get("name", "") if (leaf or categories) else ""

        language = None
        for tag in item.get("tags") or []:
            if tag.get("slug") in _LANG_TAG_SLUGS:
                language = tag["slug"]
                break
        # The store's own tags are not always right, and the two directions of
        # error are not symmetric: a wrong non-`fr` tag only *removes* a product
        # from the French-only deal channels, but a wrong `fr` tag *adds* an
        # import to them. So `fr` only stands when the name doesn't contradict
        # it — e.g. "...OP16 : The Time of Battle (EN)" (id 67863) is tagged
        # `fr` by the site. Falling back to None lets the central name
        # heuristic, which reads "(EN)" correctly, decide.
        if language == "fr" and not is_french(f"{name} {category}"):
            language = None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            language=language,
        )

    @staticmethod
    def _availability(
        price: str | None, is_preorder: bool, is_in_stock: bool
    ) -> Availability:
        # Pre-order is checked first because it is the more specific state:
        # a pre-order is orderable-or-not on its own axis, so it needs the
        # two-way split below rather than the plain in-stock answer. Note
        # `is_in_stock` still outranks the price fallback further down — an
        # item you can actually buy is never "à venir", whatever its price
        # field says.
        if is_preorder:
            # Announced but not orderable yet (is_in_stock: false) vs open
            # for order right now (is_in_stock: true). Reserve PREORDER for
            # the latter so the COMING_SOON -> PREORDER transition actually
            # fires the "Précommande ouverte" event when it opens.
            return Availability.PREORDER if is_in_stock else Availability.COMING_SOON
        if is_in_stock:
            return Availability.IN_STOCK
        # Out of stock *and* unpriced — the standard WooCommerce "not yet
        # priced" convention, i.e. announced but not yet on sale. Not
        # observed on any of the 38 target-category products at recon time
        # (every one has a price even out of stock) — kept as a defensive
        # fallback, same as konobacards.
        if price is None:
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK

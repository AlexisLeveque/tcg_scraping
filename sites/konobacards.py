"""KonobaCards scraper — WooCommerce Store API JSON, no HTML scraping.

Not a Shopify site — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``), the
same endpoint WooCommerce's own Cart/Checkout blocks use.

Covers both target games via a text ``search=`` query per game (``pokemon`` /
``one+piece``) rather than category listings — see ``specs/konobacards.md``
"Redundant listings dropped" for why: products are tagged with exactly one
leaf category each (never a shared game-level parent), so covering both games
via categories would need enumerating 8-15+ category ids per game for the
same coverage a single text search already gives (every product title is
game-prefixed).

There is no dedicated pre-order field/tag on this store — pre-order state is
conveyed purely by a "Précommande(s)" prefix in the product name, combined
with ``is_in_stock`` deciding pending (``COMING_SOON``) vs open
(``PREORDER``). Both branches are exercised live (see spec: id 18122 pending,
id 18101 open).
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)

# The Store API's confirmed hard cap (per_page=150 returns HTTP 400); also our
# stop signal — a short page is the last one, so a 3-page search costs exactly
# 3 requests rather than 4.
PAGE_SIZE = 100

# Hard ceiling on pages per search: the biggest query is 3 pages today, so this
# is generous headroom (1000 items) while bounding the request loop if the
# endpoint ever ignores ?page and keeps returning a full page (WAF, edge cache).
# Same guard as scraper/shopify.py's MAX_PAGES, for the same reason.
MAX_PAGES = 10


@register
class KonobaCards(BaseScraper):
    name = "konobacards"
    base_url = "https://www.konobacards.fr"

    # WooCommerce Store API text search — one query per game. Search matches
    # the game name that's always prefixed onto every product title,
    # regardless of which (of 8-15+) leaf category the product is filed
    # under. See spec's "Request budget" for why this beats category-based
    # scraping.
    _search_queries = ["pokemon", "one+piece"]

    def fetch(self) -> Iterable[Product]:
        for query in self._search_queries:
            yield from self._scrape_search(query)

    def _scrape_search(self, query: str) -> Iterable[Product]:
        """Paginate ``search=query`` and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        the ``PAGE_SIZE`` cap (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON body ends this
        search cleanly rather than aborting the whole site run — the runner
        materialises ``fetch()`` with ``list()``, so an exception here would
        discard every product already yielded, not just the failed page.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?search={query}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; skipping rest of search",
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
            "[%s] search %r hit the %d-page cap; results may be truncated",
            self.name, query, MAX_PAGES,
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
        is_preorder = bool(PREORDER_RE.search(name))
        availability = self._availability(price, is_preorder, is_in_stock)

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        categories = item.get("categories") or []
        category = categories[0].get("name", "") if categories else ""

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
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
        # priced" convention, i.e. announced but not yet on sale.
        if price is None:
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK

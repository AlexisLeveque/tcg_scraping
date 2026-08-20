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

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)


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
        for item in iter_products(
            self,
            f"{self.base_url}/wp-json/wc/store/v1/products"
            f"?search={query}&per_page={{page_size}}&page={{page}}",
            what=f"search {query!r}",
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        availability = self._availability(
            fields.price,
            bool(PREORDER_RE.search(fields.name)),
            bool(item.get("is_in_stock")),
        )

        # Not `fields.category`: this store's categories are mutually exclusive,
        # so the first (only) one is already the specific label.
        categories = fields.categories
        category = categories[0].get("name", "") if categories else ""

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            category=category,
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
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

"""CuriousPop scraper — WooCommerce Store API JSON, no HTML scraping.

Fetches the *entire* unfiltered product catalogue (2 pages at per_page=100)
rather than a per-game search or category filter — see specs/curiouspop.md
"Request budget" / "Games are mixed into other categories" for why: the
catalogue mixes Pokémon/One Piece in with Funko Pop, board games, and graded
singles across ~14 overlapping categories, and graded single cards (e.g.
"Nosferalto obscur 7/82 Team Rocket PCA 6") carry no "pokemon" text in their
name at all — only in their category — so a name-based search would
under-cover. The central scraper.filters.is_target()/detect_game() (name +
category) does the per-game split; this scraper's only job is to yield every
product it finds.

No confirmed pre-order signal exists on this site (see spec) — availability
is derived purely from is_in_stock today; a defensive "Précommande"
name-regex (mirroring sites/konobacards.py) is included for
forward-compatibility but is untested against real data, since no product in
the current catalogue carries that prefix.

``category`` joins *all* of a product's WooCommerce categories (not just the
first), because a product can carry 2-3 at once and the game-level one isn't
always first — see ``_parse_item`` for the concrete example that makes this
necessary for correct game detection.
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
# stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages: the catalogue is 2 pages today (183 products), so
# this is generous headroom while bounding the request loop if the endpoint
# ever ignores ?page and keeps returning a full page (WAF, edge cache).
MAX_PAGES = 10


@register
class CuriousPop(BaseScraper):
    name = "curiouspop"
    base_url = "https://curiouspop.com"
    # No language_hint: mixed FR/JP catalogue (untagged is French by default,
    # per the standard heuristic), not a whole-catalogue import store.

    def fetch(self) -> Iterable[Product]:
        """Paginate the full, unfiltered catalogue and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. No search/category filter is applied on purpose (see module
        docstring) — this must yield the *entire* catalogue.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; stopping pagination",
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
            "[%s] hit the %d-page cap; results may be truncated",
            self.name, MAX_PAGES,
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

        # Join *all* categories rather than just categories[0]: a product can
        # carry 2-3 (e.g. id 2379: "Cartes pokémon" + "Displays Pokémon
        # Japonaises" + "Pokémon Japonais"), and the game-level one isn't
        # always first (id 1337's categories[0] is the grading category
        # "Cartes gradées PCA PSA", not "Cartes pokémon"). Central filtering
        # (scraper.filters.is_target/detect_game) only ever sees
        # product.category as a single string, so using just categories[0]
        # here would silently drop the ~21 graded single cards whose name
        # carries no "pokemon" text at all and rely entirely on category to
        # be picked up (see specs/curiouspop.md "Games are mixed into other
        # categories").
        categories = item.get("categories") or []
        category = ", ".join(c.get("name", "") for c in categories)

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
        # `is_in_stock` is the authoritative orderability signal, so it is
        # consulted first: an item you can actually buy is never "à venir",
        # whatever its price field says.
        #
        # No product in this site's catalogue carries a "Précommande" prefix
        # today (see spec) — this branch mirrors konobacards defensively, in
        # case curiouspop adopts the same convention later, but is untested
        # against real data on this site.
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
        # observed in the current catalogue (every product has a price).
        if price is None:
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK

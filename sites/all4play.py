"""all4play scraper — WooCommerce Store API JSON, no HTML scraping.

all4play.fr is a WordPress/WooCommerce shop whose public, unauthenticated
Store API (``/wp-json/wc/store/v1/products``) exposes everything we need —
``id``, ``name``, ``permalink``, ``prices``, ``is_purchasable``,
``is_in_stock``, ``categories``, ``images`` — so there is no HTML to parse.
See specs/all4play.md.

Unlike sites/curiouspop.py (which fetches the whole catalogue and lets central
filtering split the games), this store's Pokémon and One Piece catalogues are
fetched as two separate per-game category requests, so the game is known up
front and stamped onto each Product directly. The spec rejects a single
combined ``category=pokemon,one-piece`` request (which would be 1 req/run
instead of 2): two Pokémon accessory products carry only a subcategory slug on
their own ``categories`` field, not the literal ``pokemon`` slug, so a combined
query would have to infer each product's game from a category substring —
fragile for the sake of one saved request. Two clean per-game requests it is.

Pre-order signal: this store flags an *open* pre-order with its own
"Précommande" WooCommerce category (slug ``precommande``) applied alongside the
game category, so a priced, in-stock product tagged ``precommande`` maps to
PREORDER; the same product without the tag is a released IN_STOCK item. A
product with no price / not purchasable is COMING_SOON. The store does not
reliably tag every announced pre-order (some out-of-stock displays carry a real
price but no tag), so those stay OUT_OF_STOCK — a known data gap in this
specific store, per the spec.
"""

from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's server-enforced cap (per_page=200 returns HTTP 400
# rest_invalid_param); also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages per category: both catalogues are a single page today
# (42 Pokémon, 22 One Piece), so this is generous headroom while bounding the
# request loop if the endpoint ever ignores ?page and keeps returning a full
# page (WAF, edge cache).
MAX_PAGES = 10

# Each request is scoped to one game's WooCommerce category slug, so the game
# is known up front and stamped onto every Product directly (see module
# docstring) rather than left to central name/category detection.
CATEGORIES: list[tuple[str, Game]] = [
    ("pokemon", Game.POKEMON),
    ("one-piece", Game.ONE_PIECE),
]

# WooCommerce category slug this store applies to an *open* pre-order, in
# addition to the game category.
PREORDER_SLUG = "precommande"


@register
class All4Play(BaseScraper):
    name = "all4play"
    base_url = "https://all4play.fr"
    # No language_hint: French stock is the default and imports are tagged
    # EN/ENG/FR in the name, matching the standard is_french_product heuristic.
    # No impersonate/throttle_group: plain requests gets a clean 200, not
    # Shopify (see spec — no TLS/WAF concerns).

    def fetch(self) -> Iterable[Product]:
        for category_slug, game in CATEGORIES:
            yield from self._scrape_category(category_slug, game)

    def _scrape_category(self, category_slug: str, game: Game) -> Iterable[Product]:
        """Paginate one game's category and yield a Product per item.

        Plain WordPress REST offset pagination: loop until a page returns fewer
        than ``PAGE_SIZE`` items (or an empty array). Bounded by ``MAX_PAGES``
        so a misbehaving endpoint can't spin an unbounded request loop.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_slug}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; stopping pagination",
                    self.name, url,
                )
                return
            # A 4xx that still returns a JSON *object* (a WooCommerce REST error
            # body like {"code": "rest_invalid_param", ...}) decodes cleanly but
            # is not the product array we expect; iterating it would yield string
            # keys and crash _parse_item. Treat anything but a list as the end.
            if not isinstance(data, list):
                logger.warning(
                    "[%s] expected a JSON array from %s, got %s; stopping pagination",
                    self.name, url, type(data).__name__,
                )
                return
            if not data:
                return

            for item in data:
                product = self._parse_item(item, game)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] hit the %d-page cap on category %s; results may be truncated",
            self.name, MAX_PAGES, category_slug,
        )

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        name = html.unescape(item.get("name", ""))

        prices = item.get("prices") or {}
        price_minor = prices.get("price", "0")
        in_stock = bool(item.get("is_in_stock"))

        slugs = [c.get("slug") for c in (item.get("categories") or [])]

        # Format from the integer minor-units directly (divmod, not float
        # division) so the rendered price is exact. A priced item keeps its
        # price whatever its stock state, so PRICE_CHANGED can still fire while
        # it is out of stock.
        price = None
        if price_minor not in (None, "", "0"):
            minor_unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(price_minor), 10 ** minor_unit)
            price = f"{euros},{cents:0{minor_unit}d} €"

        availability = self._availability(price_minor, in_stock, slugs)

        images = item.get("images") or []
        src = images[0].get("src") if images else None
        image_url = self.absolute(src) if src else None

        # categories[].name can carry HTML entities ("Booster &amp; Display").
        categories = item.get("categories") or []
        category = ", ".join(html.unescape(c.get("name", "")) for c in categories)

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            game=game,
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(
        price_minor: str | None,
        in_stock: bool,
        slugs: list[str],
    ) -> Availability:
        # No price yet → announced but not orderable. This store zeroes the
        # price on both genuinely-upcoming and delisted listings; both are the
        # unorderable state, so COMING_SOON is safe either way. Keyed on price
        # rather than is_purchasable so a priced-but-not-purchasable sell-out is
        # correctly OUT_OF_STOCK below (keeping its price) instead of being
        # mislabeled "à venir".
        if price_minor in (None, "", "0"):
            return Availability.COMING_SOON
        if in_stock:
            # Priced and orderable right now: the store's own "Précommande"
            # category is what separates a currently-orderable pre-order from a
            # released in-stock item. Reserve PREORDER for the tagged case so
            # the COMING_SOON→PREORDER / →IN_STOCK transition fires correctly.
            return Availability.PREORDER if PREORDER_SLUG in slugs else Availability.IN_STOCK
        # Priced but not in stock — sold out, or an untagged pending pre-order
        # (a real data gap on this store, per the spec). Conservatively OOS.
        return Availability.OUT_OF_STOCK

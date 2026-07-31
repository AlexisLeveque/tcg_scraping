"""lantredepo scraper — WooCommerce Store API JSON, no HTML scraping.

lantredepo.com is a WordPress/WooCommerce shop whose public, unauthenticated
Store API (``/wp-json/wc/store/v1/products``) exposes everything we need —
``id``, ``name``, ``permalink``, ``prices``, ``is_in_stock``, ``categories``,
``images`` — so there is no HTML to parse. Same endpoint family as
``sites/all4play.py`` / ``sites/pokemoms.py``.

Unlike ``all4play`` (whose combined category query was rejected because two
Pokémon accessories only carry a subcategory slug, not the literal game
slug), this store's Request budget confirms every one of the 15
Pokémon/One Piece products carries its game's literal category slug on its
own ``categories`` field — so a single combined
``category=pokemon,one-piece`` request is safe, and game/category are read
per-product rather than fixed per listing. See specs/lantredepo.md.

This store has no dedicated "Précommande" WooCommerce category — an open or
pending pre-order is instead marked purely by a ``"Précommande – "`` name
prefix, refined by the Store API's own ``is_in_stock`` signal: prefixed +
not in stock -> COMING_SOON (announced, not yet orderable); prefixed + in
stock -> PREORDER (orderable now). An unprefixed name just follows
``is_in_stock`` -> IN_STOCK / OUT_OF_STOCK. See specs/lantredepo.md
"Availability mapping" for the live examples this was verified against.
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

# Hard ceiling on pages: today's combined catalogue is a single page (15
# products, X-WP-TotalPages: 1), so this is generous headroom in case the
# endpoint ever ignores ?page and keeps returning a full page (WAF, cache).
MAX_PAGES = 10

LIST_URL = (
    "https://lantredepo.com/wp-json/wc/store/v1/products"
    "?category=pokemon,one-piece&per_page={page_size}&page={page}"
)

# WooCommerce category slug -> Game, read per-product from each item's own
# `categories` field (not fixed per listing, since one combined request
# covers both games — see module docstring).
_SLUG_TO_GAME = {"pokemon": Game.POKEMON, "one-piece": Game.ONE_PIECE}


@register
class Lantredepo(BaseScraper):
    name = "lantredepo"
    base_url = "https://lantredepo.com"
    # No game_hint (one request covers both games; game is read per-product).
    # No throttle_group/impersonate — plain WooCommerce Store API, no
    # Shopify/WAF/TLS-fingerprint concern (see spec).

    def fetch(self) -> Iterable[Product]:
        for page in range(1, MAX_PAGES + 1):
            url = LIST_URL.format(page_size=PAGE_SIZE, page=page)
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                # A 200 that isn't JSON (a WAF/cache HTML page) is treated as the
                # end of pagination, not a hard failure — same as all4play.
                logger.warning(
                    "[%s] non-JSON response for %s; stopping pagination",
                    self.name, url,
                )
                return
            if not isinstance(data, list):
                logger.warning(
                    "[%s] expected a JSON array from %s, got %s; stopping pagination",
                    self.name, url, type(data).__name__,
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

        Returns ``None`` when no stable ``id`` can be derived, or when the
        product carries neither target game's category slug (shouldn't
        happen given the query, but guarded defensively).
        """
        product_id = item.get("id")
        if not product_id:
            return None

        categories = item.get("categories") or []
        game = Game.OTHER
        for c in categories:
            mapped = _SLUG_TO_GAME.get(c.get("slug"))
            if mapped is None:
                continue
            if game is Game.OTHER:
                game = mapped  # first game slug wins, regardless of ordering
            elif mapped is not game:
                logger.warning(
                    "[%s] product %s carries conflicting game slugs; keeping %s",
                    self.name, item.get("id"), game.name,
                )
        if game is Game.OTHER:
            return None

        # Join every category name (like all4play) so the game/type signal in
        # Product.category survives even if a non-game term is listed first.
        category_name = ", ".join(
            html.unescape(c.get("name", "")) for c in categories
        )

        name = html.unescape(item.get("name", ""))

        prices = item.get("prices") or {}
        price_minor = prices.get("price")
        price = None
        if price_minor not in (None, "", "0"):
            minor_unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(price_minor), 10 ** minor_unit)
            price = f"{euros},{cents:0{minor_unit}d} €"

        in_stock = bool(item.get("is_in_stock"))
        is_preorder_named = name.strip().lower().startswith("précommande")
        if is_preorder_named:
            availability = Availability.PREORDER if in_stock else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK

        images = item.get("images") or []
        src = images[0].get("src") if images else None
        image_url = self.absolute(src) if src else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            game=game,
            category=category_name,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

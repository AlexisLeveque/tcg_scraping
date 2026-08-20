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

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

logger = logging.getLogger(__name__)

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
        # Lenient (``strict=False``): a 200 that isn't JSON — a WAF/cache HTML
        # page — ends pagination with a warning rather than failing the site.
        # Safe here, and NOT on the siblings that set
        # ``absence_means_unavailable`` (lecercledujeu, lecoindesbarons): this
        # shop lists its sold-out products, so a short read is late data rather
        # than a wave of false OUT_OF_STOCK.
        for item in iter_products(
            self, LIST_URL, what="category=pokemon,one-piece"
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived, or when the
        product carries neither target game's category slug (shouldn't
        happen given the query, but guarded defensively).
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        game = Game.OTHER
        for c in fields.categories:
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

        in_stock = bool(item.get("is_in_stock"))
        is_preorder_named = fields.name.strip().lower().startswith("précommande")
        if is_preorder_named:
            availability = Availability.PREORDER if in_stock else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            category=fields.category,
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
        )

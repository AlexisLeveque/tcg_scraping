"""lerepairedelexie scraper — WooCommerce Store API JSON, no HTML scraping.

lerepairedelexie.fr is a small WordPress/WooCommerce shop (not the same as
``lerepaireducollectionneur``). Two category listings cover every sealed
Pokémon / One Piece product, one request each (see specs/lerepairedelexie.md):
category 28 ("L'univers des cartes", Pokémon) and category 88 (One Piece).

The game is supplied by the listing, not read from the product: most Pokémon
sealed names ("ETB ME05 – Nuit Noire [FR]") and category names ("ETB",
"Displays") never say "Pokémon", so ``category`` is prefixed with the game —
``filters.is_target`` needs the game word, and the original category names stay
after it so pack-count typing still sees "Displays" / "ETB".

Scope is sealed product only: single cards and TCG accessories (sleeves,
binders, ...) share category 28 and are excluded by slug.

Availability: ``is_in_stock`` decides; the shop lists sold-out items and uses no
pre-order plugin, so PREORDER is only the defensive native backorder flag and
COMING_SOON has no signal.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

logger = logging.getLogger(__name__)

LIST_URL = (
    "https://www.lerepairedelexie.fr/wp-json/wc/store/v1/products"
    "?category={cat}&orderby=id&order=asc&per_page={page_size}&page={page}"
    "&_fields=" + FIELDS
)

# (category id, game word prepended to `category`, game set on the product).
# The game is set explicitly so attribution never depends on detect_game's
# keyword order; the word stays in `category` because is_target reads it.
LISTINGS = (
    (28, "Pokémon", Game.POKEMON),
    (88, "One Piece", Game.ONE_PIECE),
)

# Product classes outside the sealed scope the core cannot tell apart.
EXCLUDED_SLUGS = frozenset({
    "cartes-a-l-unite", "cartes_a_lunite",  # single cards
    "rangements-et-protections", "portfolio_binders", "sleeves_toploaders",
    "accessoires_tcg", "deckbox", "playmat",  # accessories
    "lot-de-cartes",  # mystery lots of loose cards ("Booster surprise", 3 €)
})


@register
class LeRepaireDeLexie(BaseScraper):
    name = "lerepairedelexie"
    base_url = "https://www.lerepairedelexie.fr"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for cat, label, game in LISTINGS:
            # strict: a WAF page on one listing must fail the site, not leave
            # the other listing's handful of products looking like a full run.
            for item in iter_products(
                self, LIST_URL, params={"cat": cat},
                strict=True, allow_empty=False, what=f"category={cat}",
            ):
                product = self._parse_item(item, label, game)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _parse_item(self, item: dict, label: str, game: Game) -> Product | None:
        """Parse one Store API product, or ``None`` to skip it."""
        fields = parse_common_fields(item, self)
        if fields is None or fields.slugs & EXCLUDED_SLUGS:
            return None
        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            price=fields.price,
            availability=self._availability(item),
            image_url=fields.image_url,
            category=f"{label}, {fields.category}",
            game=game,
        )

    @staticmethod
    def _availability(item: dict) -> Availability:
        # Backorder is checked first: a backordered item also reports in stock.
        if item.get("is_in_stock") and item.get("is_on_backorder"):
            return Availability.PREORDER
        if item.get("is_in_stock"):
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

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

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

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

        Plain WordPress REST offset pagination, bounded and guarded by
        :func:`scraper.woocommerce.iter_products`. Lenient (``strict=False``):
        this shop lists its sold-out products rather than hiding them, so a
        short read is late data, not a wave of false OUT_OF_STOCK.
        """
        for item in iter_products(
            self,
            f"{self.base_url}/wp-json/wc/store/v1/products"
            f"?category={category_slug}&per_page={{page_size}}&page={{page}}",
            what=f"category {category_slug}",
        ):
            product = self._parse_item(item, game)
            if product is not None:
                yield product

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        # The raw minor-units value, which `_availability` keys on: this store
        # zeroes the price of an announced (or delisted) product, and that is
        # its only "not orderable yet" signal.
        price_minor = (item.get("prices") or {}).get("price", "0")

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            category=fields.category,
            price=fields.price,
            release=None,
            availability=self._availability(
                price_minor,
                bool(item.get("is_in_stock")),
                sorted(fields.slugs),
            ),
            image_url=fields.image_url,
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

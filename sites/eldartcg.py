"""EldarTcg scraper — WooCommerce Store API JSON, no HTML scraping.

Not Shopify — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``),
the same endpoint family as ``sites/pokemoms.py`` / ``sites/all4play.py`` /
``sites/figuyatta.py`` / ``sites/konobacards.py``. Confirmed via plain
``requests`` returning a clean ``200`` + valid JSON, no TLS-fingerprint block
— do **not** set ``throttle_group``/``impersonate`` here.

Both games are fetched via their site's own top-level, cumulative category id
(Pokémon ``159``, One Piece CG ``173``) — confirmed structurally to already
include every descendant subcategory (boosters, displays, decks, accessories,
sleeves, binders, ...), so one request per game (paginated) covers the whole
catalogue with no per-leaf fan-out — see ``specs/eldartcg.md`` "Request
budget".

**Availability has no clean structural "open pre-order" signal on this site**
(same dead end documented for figuyatta/konobacards/pokemoms):
``is_purchasable`` is ``true`` on every sampled product regardless of stock,
and ``is_on_backorder`` was ``False`` on every one of the 420+500 products
sampled during recon — this site doesn't even have a pre-order plugin
installed. So ``is_in_stock and is_on_backorder`` is shipped as the
structurally-correct PREORDER signal per WooCommerce's own core semantics,
even though it is completely unverified against a live example — see
``specs/eldartcg.md`` "Availability mapping". Out-of-stock free-text
release-date mentions exist but are too sparse (4 of 420 products, three
different inconsistent phrasings) to build a reliable COMING_SOON split the
way pokemoms.fr's fairly consistent line allowed — every out-of-stock product
here maps uniformly to ``OUT_OF_STOCK``.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

logger = logging.getLogger(__name__)

# Both are the site's own top-level, cumulative game categories — see
# specs/eldartcg.md "Request budget" for how this was confirmed to already
# include every subcategory (boosters/displays/decks/accessories/...).
# The game label is carried alongside the id (hardcoded per listing, not read
# from the product's own leaf category) so it can be folded back into
# Product.category — see _combine_category / the CATEGORIES-note below.
CATEGORIES: list[tuple[int, Game, str]] = [
    (159, Game.POKEMON, "Pokémon"),
    (173, Game.ONE_PIECE, "One Piece"),
]


def _combine_category(game_label: str, product_type: str) -> str:
    """Fold the (hardcoded, per-listing) game label into the per-product leaf
    type, e.g. ``("Pokémon", "Boosters")`` -> ``"Pokémon Boosters"``.

    `filters.is_target` gates tracking on name+category text against KEYWORDS
    (``"pokemon"``/``"one piece"``) and ignores ``product.game`` — so a leaf
    category of just ``"Boosters"`` on a product whose *name* happens not to
    spell out the game (e.g. ``"Booster EB08 – FR"``) would be silently
    dropped from tracking. All 420 fixture names do carry the game word today,
    but folding the label in closes that latent silent-miss, matching
    ``sites/pokemoms.py`` and the ``category-carries-game-and-type`` note.
    Skips the prefix when the leaf already names the game (e.g. a
    ``"One Piece CG"`` leaf) to avoid an awkward doubled label.
    """
    if not product_type:
        return game_label
    if normalize(game_label) in normalize(product_type):
        return product_type
    return f"{game_label} {product_type}"


@register
class EldarTcg(BaseScraper):
    name = "eldartcg"
    # www.eldartcg.com 301s to the bare host — call the API on the bare host
    # to skip the extra hop (see spec).
    base_url = "https://eldartcg.com"
    # Not Shopify: no throttle_group/impersonate needed (plain requests works
    # cleanly — see spec).

    def fetch(self) -> Iterable[Product]:
        for category_id, game, game_label in CATEGORIES:
            yield from self._scrape_category(category_id, game, game_label)

    def _scrape_category(
        self, category_id: int, game: Game, game_label: str
    ) -> Iterable[Product]:
        """Paginate ``category=category_id`` and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON/non-list body ends
        this category cleanly rather than aborting the whole site run — the
        runner materialises ``fetch()`` with ``list()``, so an exception here
        would discard every product already yielded, not just the failed
        page.
        """
        for item in iter_products(
            self,
            f"{self.base_url}/wp-json/wc/store/v1/products"
            f"?category={category_id}&per_page={{page_size}}&page={{page}}",
            what=f"category {category_id}",
        ):
            product = self._parse_item(item, game, game_label)
            if product is not None:
                yield product

    def _parse_item(
        self, item: dict, game: Game, game_label: str
    ) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        # Returns None without a stable id, or without a permalink — url is
        # load-bearing (the Discord alert links to it) and an empty one would
        # resolve to the site homepage.
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        is_in_stock = bool(item.get("is_in_stock"))
        is_on_backorder = bool(item.get("is_on_backorder"))
        availability = self._availability(is_in_stock, is_on_backorder)

        # Every sampled product (420/420) has exactly one categories entry —
        # no generic "Pokémon"/"One Piece CG" umbrella tag alongside it, so
        # there is no alphabetical-ordering trap to handle here (unlike
        # pokemoms/all4play): just take the sole entry, rather than
        # `fields.category`'s join. The game label is then folded in (see
        # _combine_category) so filters.is_target keeps tracking products whose
        # name alone doesn't spell out the game.
        categories = fields.categories
        leaf = html.unescape(categories[0].get("name") or "") if categories else ""
        category = _combine_category(game_label, leaf)

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            category=category,
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
        )

    @staticmethod
    def _availability(is_in_stock: bool, is_on_backorder: bool) -> Availability:
        if is_in_stock and is_on_backorder:
            # Structurally derived from WooCommerce's native "Allow
            # backorders" setting; unverified live at recon time
            # (is_on_backorder is False on every sampled product, and no
            # pre-order plugin is even installed) — see specs/eldartcg.md
            # "Availability mapping". Shipped anyway: cheap, correct per
            # WooCommerce semantics, and self-corrects the day a real
            # backorder-flagged product appears.
            return Availability.PREORDER
        if is_in_stock:
            return Availability.IN_STOCK
        # No structural signal distinguishes "announced, not yet released"
        # from "sold out" on this site — see spec. Uniformly OUT_OF_STOCK.
        return Availability.OUT_OF_STOCK

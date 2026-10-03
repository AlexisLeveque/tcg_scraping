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
game tree with no per-leaf fan-out — see ``specs/eldartcg.md`` "Request
budget".

**A third, multi-game listing: « Les pépites d'Eldon » (``344``)** — added
2026-10-03. It is the shop's collector shelf (older sealed Pokémon / One Piece
product, plus Yu-Gi-Oh and Magic), filed **outside** both game trees: of its
151 products, 104 carry only the bare ``les-pepites-deldon`` term and the rest
a per-game child (``pokemon-les-pepites-deldon``,
``one-piece-les-pepites-deldon``, ``yu-gi-oh-…``) that is not under 159/173
either. None of it was tracked — 109 Pokémon/OP products, 8 of them in stock,
and the other 101 could never alert a restock. The listing mixes games, so the
game is **not** a property of the request there: it comes from the per-game
child term when the product carries one, and otherwise is left to the core's
name-based detection — every one of the 151 titles is game-prefixed
("Pokémon – …", "One Piece – …", "Yu-Gi-Oh! – …", "MTG – …"), and
``filters.is_target`` drops the other games as it should.

**Accessories are excluded at the source** (2026-10-03): sleeves, binders,
deck boxes and playmats sit in each game's own accessory subtree
(``accessoires-pokemon`` 435, ``accessoires-one-piece-cg`` 439 and their
children, every one of whose slugs carries the ``accessoires`` token), and 97
of them were tracked. A product is dropped only when **all** its terms are
accessory terms — see :func:`_is_accessory_only`.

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
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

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

# « Les pépites d'Eldon » — the multi-game collector shelf filed outside both
# game trees (see module docstring). Fetched after the game listings, so a
# product filed in both keeps its game-tree attribution.
PEPITES_CATEGORY = 344

# The pépites shelf's per-game children: the only *structured* per-product
# game signal on that listing. A product carrying neither (most of them) has
# its game detected from the title by the runner.
_PEPITES_GAME_SLUGS: dict[str, Game] = {
    "pokemon-les-pepites-deldon": Game.POKEMON,
    "one-piece-les-pepites-deldon": Game.ONE_PIECE,
}

# The token every accessory term's slug carries on this shop
# (`accessoires-pokemon`, `deckbox-accessoires-pokemon`,
# `sleeves-accessoires-one-piece-cg-one-piece-cg-2`, …) — WordPress builds a
# child's slug from its parent's. Matched as a whole hyphen-separated token,
# never as a substring.
_ACCESSORY_SLUG_TOKEN = "accessoires"

# `_fields` trims the ~10 KB/product payload to what a Product uses (see
# woocommerce.FIELDS); `orderby=id` keeps a merchant edit between two page
# requests from moving a product across the page boundary.
_LIST_URL = (
    "{base}/wp-json/wc/store/v1/products?category={category_id}"
    "&_fields=" + FIELDS + "&orderby=id&order=asc"
    "&per_page={{page_size}}&page={{page}}"
)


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


def _is_accessory_only(slugs: set[str]) -> bool:
    """True when every term the product carries is an accessory term.

    *Every*, not *any*: a sealed product the shop also shelved under an
    accessory term is still one we want, and an uncategorised product is
    never dropped. Excluding this class here is scoping out a product kind
    the core cannot tell apart (a "Pokémon – Classeur A4" names the game like
    any display does), not re-deciding what counts as a target.
    """
    return bool(slugs) and all(
        _ACCESSORY_SLUG_TOKEN in slug.split("-") for slug in slugs
    )


@register
class EldarTcg(BaseScraper):
    name = "eldartcg"
    # www.eldartcg.com 301s to the bare host — call the API on the bare host
    # to skip the extra hop (see spec).
    base_url = "https://eldartcg.com"
    # Not Shopify: no throttle_group/impersonate needed (plain requests works
    # cleanly — see spec).

    def fetch(self) -> Iterable[Product]:
        listings: list[tuple[int, Game | None, str | None]] = [
            *CATEGORIES,
            (PEPITES_CATEGORY, None, None),
        ]
        seen: set[str] = set()
        for category_id, game, game_label in listings:
            for product in self._scrape_category(category_id, game, game_label):
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _scrape_category(
        self, category_id: int, game: Game | None, game_label: str | None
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
            _LIST_URL.format(base=self.base_url, category_id=category_id),
            what=f"category {category_id}",
        ):
            product = self._parse_item(item, game, game_label)
            if product is not None:
                yield product

    def _parse_item(
        self, item: dict, game: Game | None, game_label: str | None
    ) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        ``game``/``game_label`` are the listing's for a single-game tree, and
        ``None`` for the multi-game pépites shelf, which is attributed per
        product (:meth:`_pepites_game`).

        Returns ``None`` when no stable ``id`` can be derived, and for an
        accessory (:func:`_is_accessory_only`).
        """
        # Returns None without a stable id, or without a permalink — url is
        # load-bearing (the Discord alert links to it) and an empty one would
        # resolve to the site homepage.
        fields = parse_common_fields(item, self)
        if fields is None:
            return None
        if _is_accessory_only(fields.slugs):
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
        if game is None:
            game = self._pepites_game(fields.slugs)
            category = leaf
        else:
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
    def _pepites_game(slugs: set[str]) -> Game:
        """The game of a product off the multi-game pépites shelf.

        The per-game child term decides when there is one (its own name,
        "Pokemon" / "One Piece", is then also the category label, so the game
        reaches ``filters.is_target`` through the category as well as the
        title). A product carrying only the bare parent term gets
        ``Game.OTHER``: the runner then detects the game from the title, which
        on this shelf always names it — never a guess made here.
        """
        for slug, game in _PEPITES_GAME_SLUGS.items():
            if slug in slugs:
                return game
        return Game.OTHER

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

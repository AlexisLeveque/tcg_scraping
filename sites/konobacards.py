"""KonobaCards scraper — WooCommerce Store API JSON, no HTML scraping.

Not a Shopify site — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``), the
same endpoint WooCommerce's own Cart/Checkout blocks use.

Two kinds of listing, deduplicated on the product id (first one wins):

1. **One category listing per game** (since 2026-10-03): the game's top-level
   term plus its « Nos reprises » child — ``category=124,187`` for Pokémon,
   ``category=129,293`` for One Piece. A term includes its whole subtree, so
   this is the full game catalogue, and the game is a property of the
   *request*: its label is folded into ``Product.category``. That matters
   because « Nos reprises » (second-hand sealed product: a 580 € Battle Heart
   Pokébox, Radiant Energy Gift Box, McDo boosters…) titles its products
   without the game ("Battle Heart Tin: Pokebox Pikachu EX", "Deck combat
   Miraidon Ex") and files them under a term whose own name is just
   "Pokémon"/"One Piece" — the text search below never matched them, so
   none was tracked, 5 of them in stock.
2. **The original text ``search=`` per game** (``pokemon`` / ``one+piece``),
   kept for what no category reaches: this shop leaves products
   uncategorised — the "Précommande – Pokémon – … Nuit Noire" pre-orders, a
   Premium Card Collection, a Base Shop Leader were only ever found by
   search — and a search covers title and description whatever the filing.
   Every title the search finds is game-prefixed, so the category label is
   just the product's own term.

**Accessories are excluded at the source** (2026-10-03): 67 sleeves,
portfolios and playmats were tracked. A product is dropped when **every** term
it carries is one of the shop's accessory *leaf* terms (``_ACCESSORY_SLUGS``).
The parent shelves are deliberately not in that set, nor ``livrets``: the shop
files One Piece Premium Card Collections — sealed promo product — under
"Accessoires › Livrets".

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
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)

# Per game: the top-level term + its « Nos reprises » child, the game, and the
# label folded into Product.category (see _combine_category).
_CATEGORY_LISTINGS: list[tuple[str, Game, str]] = [
    ("124,187", Game.POKEMON, "Pokémon"),
    ("129,293", Game.ONE_PIECE, "One Piece"),
]

# Search catches the uncategorised products no category listing can see.
_SEARCH_QUERIES = ["pokemon", "one+piece"]

# The shop's accessory *leaf* terms — Pokémon (classeurs, sleeves-accessoires),
# One Piece (sleeves, tapis-accessoires-one-piece) and the general accessory
# shelf the search reaches. Matched as whole slugs. Not here: the parent
# shelves, and `livrets`, which holds sealed Premium Card Collections.
_ACCESSORY_SLUGS = frozenset({
    "classeurs",
    "sleeves-accessoires",
    "sleeves",
    "tapis-accessoires-one-piece",
    "classeurs-et-folios",
    "deckbox-accessoires-generaux",
    "pochettes-ultimate-guard",
    "protections-rigides",
    "proteges-cartes-taille-japonaise",
    "proteges-cartes-taille-standard",
    "tapis-de-jeu",
})

_API = "{base}/wp-json/wc/store/v1/products"
# `_fields` trims the ~10 KB/product payload to what a Product uses;
# `orderby=id` keeps a merchant edit from moving a product across a page
# boundary between two requests.
_QUERY_TAIL = (
    "&_fields=" + FIELDS + "&orderby=id&order=asc"
    "&per_page={page_size}&page={page}"
)


def _combine_category(game_label: str, leaf: str) -> str:
    """Fold the listing's game label into the product's own term name,
    ``("Pokémon", "Decks")`` -> ``"Pokémon Decks"``, unless the term already
    names the game (the « Nos reprises › Pokémon » term is just
    ``"Pokémon"``).

    ``filters.is_target`` reads name + category and ignores ``Product.game``,
    so a title without the game ("Deck combat Miraidon Ex") is tracked only if
    the category carries it.
    """
    if not leaf:
        return game_label
    if normalize(game_label) in normalize(leaf):
        return leaf
    return f"{game_label} {leaf}"


def _is_accessory(slugs: set[str]) -> bool:
    """True when every term the product carries is an accessory leaf.

    *Every*, not *any*, so a sealed product also shelved as an accessory is
    kept, and an uncategorised product is never dropped.
    """
    return bool(slugs) and slugs <= _ACCESSORY_SLUGS


@register
class KonobaCards(BaseScraper):
    name = "konobacards"
    base_url = "https://www.konobacards.fr"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()

        def fresh(products: Iterable[Product]) -> Iterable[Product]:
            for product in products:
                if product.id not in seen:
                    seen.add(product.id)
                    yield product

        for category_ids, game, game_label in _CATEGORY_LISTINGS:
            yield from fresh(self._scrape_category(category_ids, game, game_label))
        for query in _SEARCH_QUERIES:
            yield from fresh(self._scrape_search(query))

    def _scrape_category(
        self, category_ids: str, game: Game, game_label: str
    ) -> Iterable[Product]:
        """Paginate ``category=category_ids``; see :meth:`_scrape_search` for
        the pagination contract. An empty first page raises: a game catalogue
        is never empty, so that is a broken query."""
        for item in iter_products(
            self,
            _API.format(base=self.base_url)
            + f"?category={category_ids}"
            + _QUERY_TAIL,
            allow_empty=False,
            what=f"category {category_ids}",
        ):
            product = self._parse_item(item, game, game_label)
            if product is not None:
                yield product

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
            _API.format(base=self.base_url) + f"?search={query}" + _QUERY_TAIL,
            what=f"search {query!r}",
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(
        self,
        item: dict,
        game: Game = Game.OTHER,
        game_label: str | None = None,
    ) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        ``game``/``game_label`` are the category listing's; a search result
        carries neither and is attributed by the runner from its title.

        Returns ``None`` when no stable ``id`` can be derived, and for an
        accessory (:func:`_is_accessory`).
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None
        if _is_accessory(fields.slugs):
            return None

        availability = self._availability(
            fields.price,
            bool(PREORDER_RE.search(fields.name)),
            bool(item.get("is_in_stock")),
        )

        # Not `fields.category`: this store's categories are mutually exclusive,
        # so the first (only) one is already the specific label.
        categories = fields.categories
        leaf = categories[0].get("name", "") if categories else ""
        category = _combine_category(game_label, leaf) if game_label else leaf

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

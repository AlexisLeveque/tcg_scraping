"""Figuyatta scraper — WooCommerce Store API JSON, no HTML scraping.

Not a Shopify site — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``), the
same endpoint WooCommerce's own Cart/Checkout blocks use (same API family as
``sites/konobacards.py``).

Figuyatta is primarily an anime/manga figure & goods store with a small
dedicated TCG section. Unlike konobacards, a text ``search=`` query here is
the *wrong* choice — the catalogue is dominated by non-TCG merch sharing the
game name (``search=pokemon`` returns ~197 hits site-wide) — so this scraper
reads the shop's own TCG section instead: the **parent** category ``Cartes /
TCG`` (id 101, ~485 products across every card game it sells).

Until 2026-10-03 it read the two per-game leaves under it (Pokémon TCG 422,
One Piece Card Game 423) — which looked equivalent and is not: the shop files
many sealed products in the parent **alone** (Black Bolt / White Flare and
Mega Symphonia / Mega Brave JP displays, Premium Trainer Box M1, File Sets…),
so ~12 orderable Pokémon products and a long tail of sold-out ones (which
could never alert a restock) were invisible. The parent covers both leaves
(the Store API's ``category`` includes child terms), and the other games in it
(Weiss Schwarz, Hololive, Riftbound, Final Fantasy…) are dropped by the core's
keyword gate like anywhere else — every Pokémon / One Piece title here names
its game. The parent-only products get the parent's name as their category.

**Single cards are dropped at the source** (2026-10-03): the One Piece leaf
carries loose promo cards ("One Piece – Carte Usopp OP11-003 JP (Round One)",
"Luffy Ichibankuji op13-001 JP") that name the game and would otherwise be
tracked as products. See :func:`_is_single_card`.

There is no dedicated pre-order category — pre-order state is conveyed by the
``add_to_cart.text`` button label (``"Précommander"``), combined with
``is_in_stock`` to split pending (``COMING_SOON``) vs. open (``PREORDER``).
Both branches are exercised in tests (the real fixture only has pending
examples; the open branch is validated against
``fixtures/figuyatta_preorder_open_sample.json``). A *backordered* product
(``is_on_backorder``, most of the JP imports) shows "Ajouter au panier" and is
read as ``IN_STOCK``: it is orderable now, which is what the alert gate needs.

Language is set explicitly per-item from the product's own ``tags`` array
(``fr``/``en``/``jp``/``cn``/``kr``) rather than left to the central
name-only heuristic, which has no notion of ``CN``/``KR`` markers and would
silently misroute Chinese/Korean imports as French. The tags are not
infallible, though, so a ``fr`` tag is dropped when the name says otherwise
— see ``_parse_item``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import is_french
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

# Product tag slugs the site uses to mark a product's language variant.
_LANG_TAG_SLUGS = {"fr", "en", "jp", "cn", "kr"}

# Shared parent category every TCG product carries — alongside its own leaf
# when it has one, alone when it doesn't (see module docstring).
_PARENT_CATEGORY_NAME = "Cartes / TCG"

# The TCG section: the parent term, which includes both per-game leaves.
_CATEGORY_ID = 101

# `add_to_cart` (the pre-order tell) and `tags` (the language) are read on top
# of the shared field set, and are read as `item["…"]`, never `.get()`: a
# trimmed response that silently dropped either would grade the whole
# catalogue in-stock / French while the fetch "succeeded". `images` stays whole
# (`images.src` empties it — see woocommerce.FIELDS).
_FIELDS = FIELDS + ",add_to_cart,tags"

_LIST_URL = (
    "{base}/wp-json/wc/store/v1/products?category={category_id}"
    "&_fields=" + _FIELDS + "&orderby=id&order=asc"
    "&per_page={{page_size}}&page={{page}}"
)

# A single card, in the two shapes this shop titles one:
# - a title segment that *starts* with the word "Carte" (singular): "One Piece –
#   Carte Usopp OP11-003 JP (Round One)", "… – Carte Luffy 29th Anniversary
#   P-159 (JP)". Anchored on the segment start so a sealed product that merely
#   *includes* a card is kept — "Coffret Pokémon Day 26 (3 boosters + Carte
#   exclu)", "(livre + carte promo)" — and singular, so "Booster Cartes
#   pokemon" is not one;
# - a set code glued to a card number, "op13-001", "PRB02-006" — what separates
#   one card from a sealed product of that set (cf. classify._SINGLE_RES).
#   Three digits after the dash, so "Display Decks ST31-36" is not one.
# Matched on the raw title, not filters.normalize(): normalising strips the en
# dash the segment rule anchors on.
_SINGLE_CARD_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[–—:-])\s*carte\s", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])[a-z]{2,4}\d{1,3}-\d{3}(?![a-z0-9])", re.IGNORECASE),
)


def _is_single_card(name: str) -> bool:
    """True for a loose single card — a product class the core cannot tell
    apart from sealed product (the title names the game either way), scoped
    out here the way ``sites/japondemande.py`` scopes out its singles."""
    return any(pattern.search(name) for pattern in _SINGLE_CARD_RES)


@register
class Figuyatta(BaseScraper):
    name = "figuyatta"
    base_url = "https://www.figuyatta.com"

    def fetch(self) -> Iterable[Product]:
        """Paginate the TCG section and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON body ends the listing
        cleanly rather than raising — the runner materialises ``fetch()`` with
        ``list()``, so an exception here would discard every product already
        yielded, not just the failed page. An empty *first* page raises: the
        TCG section is never empty, so that is a broken query.
        """
        for item in iter_products(
            self,
            _LIST_URL.format(base=self.base_url, category_id=_CATEGORY_ID),
            allow_empty=False,
            what=f"category {_CATEGORY_ID}",
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived, and for a single
        card (:func:`_is_single_card`).
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None
        name = fields.name
        if _is_single_card(name):
            return None

        is_in_stock = bool(item.get("is_in_stock"))
        is_preorder = (item["add_to_cart"] or {}).get("text") == "Précommander"
        availability = self._availability(fields.price, is_preorder, is_in_stock)

        # Not `fields.category` (which joins every term): unlike konobacards,
        # categories are not mutually exclusive here — most target products
        # also carry the shared parent alongside their own leaf. Prefer the
        # leaf (non-parent) entry for a specific label; a parent-only product
        # gets the parent's name.
        categories = fields.categories
        leaf = [c for c in categories if c.get("name") != _PARENT_CATEGORY_NAME]
        category = (leaf or categories)[0].get("name", "") if (leaf or categories) else ""

        language = None
        for tag in item["tags"] or []:
            if tag.get("slug") in _LANG_TAG_SLUGS:
                language = tag["slug"]
                break
        # The store's own tags are not always right, and the two directions of
        # error are not symmetric: a wrong non-`fr` tag only *removes* a product
        # from the French-only deal channels, but a wrong `fr` tag *adds* an
        # import to them. So `fr` only stands when the name doesn't contradict
        # it — e.g. "...OP16 : The Time of Battle (EN)" (id 67863) is tagged
        # `fr` by the site. Falling back to None lets the central name
        # heuristic, which reads "(EN)" correctly, decide.
        if language == "fr" and not is_french(f"{name} {category}"):
            language = None

        return Product(
            id=fields.id,
            name=name,
            url=fields.url,
            category=category,
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
            language=language,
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
        # priced" convention, i.e. announced but not yet on sale. Not
        # observed on any of the 38 target-category products at recon time
        # (every one has a price even out of stock) — kept as a defensive
        # fallback, same as konobacards.
        if price is None:
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK

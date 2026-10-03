"""IronShop scraper (ironshop.fr) — a Shopify store, scraped through *tag* pages.

IronShop (Paray-le-Monial) is a Shopify storefront, so it is tagged
``throttle_group = "shopify"`` / ``impersonate = "chrome"`` like every other
Shopify site here. What it does **not** use is ``products.json``, and that is
the one design decision worth reading before touching this file.

Why not products.json
---------------------
This shop is overwhelmingly a **singles** house: 4 882 Pokémon and 2 834 One
Piece products, of which 4 867 and 2 807 respectively are individual cards
(measured 2026-08-18). The sealed range this project cares about is ~24 items.

``products.json`` cannot filter — it only paginates 250 at a time — so covering
the sealed range through it means sweeping both game collections whole: 20 + 12
= **32 requests per run** to surface two dozen products, at 288 runs/day.

Reading the shop's *manual* sealed collections instead is cheap but wrong: they
lag reality. ``one-piece-produit-sceller`` listed 11 of the 19 One Piece sealed
products, missing both OP-17 displays and both Illustration Boxes — i.e. exactly
the new releases this project exists to catch. (``collections.json`` is no help
either: its ``products_count`` is a stale cache — it claimed 39 for a collection
holding 5, confirmed against the collection page's own "5 produits".)

The tag pages are what the shop actually keeps current. Shopify serves
``/collections/<collection>/<tag>`` as an ordinary collection page filtered to
one tag, and the merchant tags every sealed listing:

- ``/collections/one_piece/scellé``        → 19 products
- ``/collections/pokemon/pokémon-scellé``  → 5 products
- ``/collections/<game>/prévente``         → the pre-sale tag (see below)

Four requests per run (five since 2026-10-03, see below), and a full sweep of
both game collections (32 requests, 2026-08-18) proves the coverage: of the 7 716 products, the tag pages miss 36
non-single items — 35 of them a single frozen bulk import from 2026-06-24
(TCGplayer-style rows, tagged "Near Mint"/"Normal", *every one* unavailable,
several priced at a placeholder 1 000,00 €) and one the OP-16 pre-sale below.
Nothing the shop actively sells is outside the tags.

That stopped being true for the shop's **vintage and Play! stock** (2026-10-03
coverage audit): five in-stock Pokémon boosters ("Booster de Play! Pokémon
Packs Récompense Première / Sixième / Septième Série", "Booster Pokemon
Expension Pack 1996"…) carry no tag at all, only the product type ``TCG -
Scellé``. Shopify's built-in ``/collections/types?q=<product type>`` page lists
exactly that type — 13 products, singles-free by construction, since the shop
types its singles otherwise — so it is read as a fifth listing. It spans games
(Lorcana, Riftbound and One Piece share the type), so its products are *not*
bound to a game: the runner reads the game off the title, as it does for every
site without a per-listing game, and the Lorcana/Riftbound rows fall to the
keyword gate. One entry there is not a product but an event ticket ("One Piece
OP15 Avant-premeir", filed in the shop's ``tcg-event-avant-premier``
collection), and is dropped on its ``avant-première`` token — on this listing
only: a sealed "Kit Avant-Première" filed under a game's ``scellé`` tag is a
product, and stays. Still out of
reach: "Pokemon Académie de Combat", which has neither a tag nor a type.

Note ``products.json`` does **not** accept the tag path (it 404s), and neither
does the collection ``.atom`` feed (it silently returns the *unfiltered*
collection, One Piece singles included) — so the HTML grid is the only filtered
view. It costs ~600 KB a page against ~30 KB of JSON; four requests of it is
still far less traffic than the 32-request sweep it replaces.

The listing decides the game
----------------------------
Each URL is bound to a :class:`~scraper.models.Game` (as in ``sites/givet.py``)
rather than reading the game back off the product, and the game's label is
prepended to ``Product.category``. Pokémon cards here carry no vendor line at
all, so several names ("Coffret Pokémon…" aside) would be un-attributable, and
the keyword gate matches ``KEYWORDS`` against name + category. Only the game
label is hardcoded — never a type word (see ``sites/displayz.py`` for what that
costs). The merchant's own vendor/type line ("Bandai / One Piece TCG") follows
it when present.

Availability
------------
The grid card carries the state in a class: a sold-out card is
``<li class="… unavailable …">`` and renders "Rupture de stock". The buy button
is **not** a signal — the theme prints "Ajouter au panier" on sold-out cards
too (verified on the OP-16 pre-sale, which is unavailable and still shows it).

Pre-sales are the shop's own ``prévente`` tag, and they are read as pre-orders:
on a ``prévente`` listing an orderable card is ``PREORDER`` and an unavailable
one is ``COMING_SOON`` (announced, not yet open) rather than ``OUT_OF_STOCK`` —
so when it opens, the alert reads "Sortie" instead of "De retour en stock" for
an item that was never in stock. The name is honoured as a second signal
("… - PRÉVENTE" is how this merchant titles them), so a pre-sale filed under
the ``scellé`` tag is still read as one.

``absence_means_unavailable`` stays False: this shop *shows* its sold-out items,
so a product missing from a run is a fetch gap, not a sell-out.

Release dates and language
--------------------------
The grid embeds each product's full description, which carries a release date
for 21 of the 24 sealed products ("Date de sortie : 31 juillet 2026", "Sortie
officielle : 28 août 2026"). Only those two labelled forms are matched: the
descriptions also use the bare word in prose ("premier set principal en sortie
mondiale"), which a looser pattern turns into a garbage ``release`` string.

Language needs no per-product handling — this merchant suffixes every name with
"- FR" or "- EN", which ``filters.is_french`` already reads (the uppercase code
is matched case-sensitively, so "- EN" is an import and "- FR" is not).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The grid paginates at 24 products; the tag listings hold 19 and 5 today, so
# this is generous headroom while bounding the loop if `link[rel=next]` ever
# starts pointing at itself.
MAX_PAGES = 10

# The collection grid. Cards are only ever read from inside it — see
# `_scrape_listing`.
GRID_SELECTOR = "ul#collection"

# Release date, matched against the description text embedded in each card.
# ONLY the two labelled forms the merchant actually uses — the same
# descriptions say "sortie" in prose ("en sortie mondiale", "sortie anticipée"),
# which a bare-word alternative would capture as the release date.
RELEASE_RE = re.compile(
    r"(?:date\s+de\s+sortie|sortie\s+officielle|sortie\s+pr[ée]vue)"
    r"\s*:?\s*(?:le\s+)?"
    r"(\d{1,2}(?:er)?\s+[^\W\d_]+\s+\d{4}"       # 31 juillet 2026
    r"|\d{1,2}/\d{1,2}/\d{4}"                     # 31/07/2026
    r"|[^\W\d_]+\s+\d{4})",                       # juillet 2026
    re.I,
)

# How this merchant names a pre-sale in the product title ("… FR - PRÉVENTE").
PREORDER_WORDS = ("prevente", "precommande")

# A pre-release event ticket, which the shop types "TCG - Scellé" like its
# sealed stock ("One Piece OP15  Avant-premeir" — sic, in the shop's
# `tcg-event-avant-premier` collection). Matched as a token, typo included,
# and only on the cross-game product-type listing: "avant-première" also names
# sealed pre-release kits, which the tag listings carry as products.
_EVENT_RE = re.compile(r"\bavant\W?prem")


@register
class IronShop(BaseScraper):
    name = "ironshop"
    base_url = "https://ironshop.fr"
    # Shopify rate-limits per client IP across every store, and its edge 429s
    # urllib3's TLS fingerprint — see tests/test_throttle_groups.py.
    throttle_group = "shopify"
    impersonate = "chrome"

    # (path, game, is_preorder_listing). Paths are percent-encoded: every tag
    # here is accented, and the shop 404s anything else (`scelle` without the
    # accent returns nothing). `Game.OTHER` means the listing spans games and
    # the runner reads the game off the title.
    #
    # The `prévente` listings come FIRST because `fetch` keeps the first copy of
    # a product carrying both tags, and the pre-order reading is the one to
    # keep: `PREORDER` and `IN_STOCK` are both orderable, so nothing is lost by
    # preferring it, while the reverse order reports an open pre-order as
    # `IN_STOCK` — and `diff.py` then fires BACK_IN_STOCK/NEW instead of
    # PREORDER_OPEN.
    _listings: list[tuple[str, Game, bool]] = [
        ("/collections/one_piece/pr%C3%A9vente", Game.ONE_PIECE, True),
        ("/collections/one_piece/scell%C3%A9", Game.ONE_PIECE, False),
        ("/collections/pokemon/pr%C3%A9vente", Game.POKEMON, True),
        ("/collections/pokemon/pok%C3%A9mon-scell%C3%A9", Game.POKEMON, False),
        # Last, so a product also carrying a tag keeps that listing's game.
        # The untagged vintage/Play! boosters — see the module docstring.
        ("/collections/types?q=TCG%20-%20Scell%C3%A9", Game.OTHER, False),
    ]

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for path, game, is_preorder in self._listings:
            for product in self._scrape_listing(path, game, is_preorder):
                # A product carrying both `scellé` and `prévente` is yielded
                # twice; the first listing wins, which is why the pre-sale ones
                # are listed first (see `_listings`).
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _scrape_listing(
        self, path: str, game: Game, is_preorder: bool
    ) -> Iterable[Product]:
        """Yield every product of one tag listing, following its next links."""
        url = f"{self.base_url}{path}"
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            # Scoped to the grid, never a bare `li.product-card`: the game is a
            # property of the *listing*, so any card the theme renders outside
            # it (a "recently viewed" carousel, or the suggestions an empty tag
            # page is liable to show — `pokemon/prévente` holds 0 products
            # today) would be emitted with this listing's hardcoded game and a
            # fabricated category.
            for card in soup.select(f"{GRID_SELECTOR} li.product-card"):
                product = self._parse_card(card, game, is_preorder)
                if product is not None:
                    yield product
            # Shopify emits <link rel="next"> in <head> while more pages exist,
            # and omits it on the last one — so a single-page listing costs
            # exactly one request.
            next_link = soup.select_one('link[rel="next"]')
            href = next_link.get("href") if next_link else None
            if not href:
                return
            url = self.absolute(href)
        logger.warning(
            "[%s] %s hit the %d-page cap; results may be truncated",
            self.name, path, MAX_PAGES,
        )

    def _parse_card(self, card, game: Game, is_preorder: bool) -> Product | None:
        title_tag = card.select_one("h3 a[href]")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        product_id = self._extract_id(card, href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)
        if game is Game.OTHER and _EVENT_RE.search(normalize(name)):
            return None  # an event ticket on the product-type listing

        # The merchant's vendor/product-type line, absent on every Pokémon card
        # — hence the game label, which is what keeps those products matching
        # the keyword gate. A cross-game listing carries no label.
        vendor_tag = card.select_one("h3 span.small")
        vendor = vendor_tag.get_text(" ", strip=True) if vendor_tag else ""
        if game is Game.OTHER:
            category = vendor
        else:
            game_label = "Pokémon" if game is Game.POKEMON else "One Piece"
            category = f"{game_label} / {vendor}" if vendor else game_label

        img_tag = card.select_one("figure img[src]")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        info_tag = card.select_one("div.info")
        release = self._extract_release(
            info_tag.get_text(" ", strip=True) if info_tag else ""
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=self._parse_price(card),
            release=release,
            availability=self._availability(card, name, is_preorder),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(card, href: str) -> str | None:
        """The Shopify product id, or the URL handle if the theme omits it.

        The numeric id lives on the wishlist button the theme renders inside
        every card. Falling back to the handle rather than skipping the card is
        deliberate: the button is a *theme* element that a settings change could
        remove, and losing every product (silently, since an empty catalogue
        looks like a shop with no stock) is far worse than the one-off duplicate
        NEW alert a key change would cost. Handles are stable slugs, and can't
        collide with the numeric ids.
        """
        button = card.select_one("button[data-product-id]")
        if button:
            product_id = (button.get("data-product-id") or "").strip()
            if product_id:
                return product_id
        # Query/fragment first: Shopify grids commonly append `?variant=` or
        # `?_pos=&_sid=` to card links (this theme currently does not). Left in,
        # the key would change with the default variant — recurring duplicate
        # NEW alerts, not the one-off cost above.
        path = href.split("?", 1)[0].split("#", 1)[0]
        handle = path.rstrip("/").rsplit("/", 1)[-1]
        return handle or None

    @staticmethod
    def _parse_price(card) -> str | None:
        """The displayed price, e.g. ``"€19,99"`` (kept raw, as every site does).

        ``scraper.deals.parse_price`` reads this format directly, thousands
        separator included ("€1.000,00" → 1000.0 EUR).

        No product in the 7 716-item catalogue carried a ``compare_at_price``
        when this was written, so a discounted card's markup is unobserved;
        struck-through nodes are dropped defensively, since concatenating an old
        and a new price would corrupt the very field this project alerts on.
        """
        price_tag = card.select_one("p.price")
        if not price_tag:
            return None
        for struck in price_tag.select("s, del"):
            struck.decompose()
        return price_tag.get_text(" ", strip=True) or None

    @staticmethod
    def _extract_release(info_text: str) -> str | None:
        match = RELEASE_RE.search(info_text)
        return match.group(1).strip() if match else None

    @staticmethod
    def _availability(card, name: str, is_preorder_listing: bool) -> Availability:
        """Map the card's state class (plus the pre-sale signals) to availability.

        - Orderable + pre-sale  → ``PREORDER``    (open pre-order)
        - Orderable             → ``IN_STOCK``
        - Sold out + pre-sale   → ``COMING_SOON`` (announced, not yet open)
        - Sold out              → ``OUT_OF_STOCK``

        "Sold out" is the ``unavailable`` class the theme puts on the ``<li>``,
        which is the only reliable signal on the card: the buy button reads
        "Ajouter au panier" whether or not the item can be bought.
        """
        orderable = "unavailable" not in (card.get("class") or [])
        is_preorder = is_preorder_listing or any(
            word in normalize(name) for word in PREORDER_WORDS
        )
        if is_preorder:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK

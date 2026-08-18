"""2nains.ch scraper — WooCommerce Store API JSON, no HTML scraping.

Les 2 Nains is a Swiss shop (Yverdon-les-Bains, prices in **CHF**) running
WordPress/WooCommerce behind a NitroPack cache. Its public, unauthenticated
Store API (``/wp-json/wc/store/v1/products``) exposes everything we need, so
there is no HTML to parse. Same endpoint family as ``sites/lantredepo.py`` /
``sites/all4play.py`` / ``sites/lecoindesbarons.py``.

Plain ``requests`` gets 200 on urllib3's own TLS fingerprint (verified
2026-08-18), so no ``impersonate``. Not Shopify, so no ``throttle_group``.
And sold-out products stay in the catalogue with ``is_in_stock: false`` (16 of
them across the two game listings), so **no** ``absence_means_unavailable``
either — absence here really is a fetch gap, which is the default reading.

Three requests per run
----------------------
The two game categories are fetched separately — ``pokemon`` (32 products) and
``one-piece`` (23). Neither has child terms, and the shop's cross-game
``display`` term holds no Pokémon or One Piece product at all, so those two
cover the whole target catalogue. Fetching per game (rather than a combined
``category=pokemon,one-piece`` OR, which the API does accept) makes the game a
property of the *request*, so it can never be un-derivable — the
``lecoindesbarons`` lesson. It costs nothing: both fit in one page at the
server's ``per_page`` cap of 100 (200 is rejected with ``rest_invalid_param``).

A third listing, ``pre-commandes``, is fetched because on this shop that term
is the **only** pre-order signal (see `_availability`). Every product in it
today also carries its own game term, so the two game listings already cover
any Pokémon pre-order — but a Pokémon pre-order filed under ``pre-commandes``
*alone* would never be fetched, never alert, and leave nothing in the log to
show for it. One request per run is cheap insurance for the alert this project
exists to send.

Most of what that listing returns is other games (MTG, Lorcana, Riftbound…),
and `_parse_item` **drops** anything it cannot attribute to Pokémon or One
Piece — by the product's own terms, else by its name. Leaving them to the
runner's keyword gate would not do: that gate keeps a product on
``is_target(...) or matched_watchlist(...)``, and a watchlist rule that omits
its game (the shape a bare keyword typed into the Discord status channel takes)
matches on name alone, so a rule like "display" would start tracking this
shop's MTG pre-orders and route them to the Pokémon channel. The cost of
dropping is the honest limit of the insurance: it covers a stray pre-order
whose *name* carries its game — which is how this shop titles them — but not
one that is filed under the term alone *and* names no game.

A tracked game's pre-order is returned by *two* listings, so `fetch`
deduplicates by id and the game listings are dispatched first. Today the two
copies are identical — `_parse_item` attributes a pre-order-listing product
from its own terms, which include the game term that put it in the game
listing — so this ordering is defensive rather than load-bearing. It costs
nothing and keeps the weaker attribution path (name detection) from ever
winning if the shop grows child terms under a game, which would leave the game
term off the product itself.

``_fields`` trims the response to what :class:`~scraper.models.Product` uses,
which matters at 288 runs/day: the Pokémon page is 73.6 KB trimmed against
171.5 KB whole. ``images`` is kept at full width despite being the bulk of what
remains — the nested form ``images.src`` is accepted but returns
``"images": []`` for every product, so it is a silent way to lose every alert
thumbnail rather than a saving.

``orderby=id&order=asc`` is for pagination safety, not presentation: the default
ordering is by date/menu order, which a merchant edit can shift *between* two
page requests, silently moving a product across the page boundary. Ids are
immutable, so consecutive pages can never overlap or leave a gap.

Release dates and language are deliberately **not** scraped
-----------------------------------------------------------
Both live only in ``description``, and only on **board games**: the "Date de
Sortie" / "Langue" block is a publisher template. Of the 32 Pokémon products,
zero carry either field, while requesting ``description`` adds 37.8 KB to every
Pokémon page. So ``release`` stays ``None``, as on ``lantredepo``.

``language`` is left ``None`` too, so the engine's ``filters.is_french``
heuristic runs. That is right here: this shop tags its imports in the *title*
with the bare code the heuristic already matches — "Pokémon EN : Coffret Day
26" against "Pokémon: Coffret Day 26", "One Piece EN – Deck ST 33 – Kuzan"
against "One Piece FR – Deck ST 33 – Kuzan". Setting a per-product language
would only re-derive what ``_LANG_CODE_RE`` gets right.
"""

from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable

import config
from scraper.base import BaseScraper
from scraper.filters import detect_game
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's server-enforced cap (per_page=200 returns HTTP 400
# rest_invalid_param); also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages *per listing*: the largest listing is 32 products, so
# this is generous headroom in case the endpoint ever ignores ?page and keeps
# returning a full page (WAF, cache).
MAX_PAGES = 10

# Only the fields Product uses — see the module docstring on why `images` is
# kept whole and `description` is dropped.
_FIELDS = "id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images"

LIST_URL = (
    "https://2nains.ch/wp-json/wc/store/v1/products"
    "?category={slug}"
    "&orderby=id&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={_FIELDS}"
)

# The shop's pre-order term. Its *only* pre-order signal — see `_availability`.
PREORDER_SLUG = "pre-commandes"

# The shop's category slug for each tracked game — both a listing to fetch and,
# on a product, the term that attributes it.
GAME_BY_SLUG: dict[str, Game] = {
    "pokemon": Game.POKEMON,
    "one-piece": Game.ONE_PIECE,
}

# The label prepended to Product.category, which is what makes the game survive
# into the keyword gate — see `_parse_item`. A game name only: putting a *type*
# word here would type every product in the listing (the displayz bug).
LABEL_BY_GAME: dict[Game, str] = {
    Game.POKEMON: "Pokémon",
    Game.ONE_PIECE: "One Piece",
}

# Fetched in order; the game listings come first so their (authoritative) game
# wins the dedup in `fetch`.
LISTINGS: tuple[str, ...] = ("pokemon", "one-piece", PREORDER_SLUG)


@register
class DeuxNains(BaseScraper):
    # A module name may not start with a digit, hence sites/deuxnains.py — but
    # `name` is what config.SITES and state/<name>.json use, and it is free to
    # differ (as with shop-tcg / sites/shop_tcg.py).
    name = "2nains"
    base_url = "https://2nains.ch"
    # No game_hint — the game comes from the listing, or from the product's own
    # categories in the pre-order listing.
    # No throttle_group/impersonate/absence_means_unavailable — see the docstring.

    def fetch(self) -> Iterable[Product]:
        """Yield every tracked product once, game listings taking precedence."""
        by_id: dict[str, Product] = {}
        for slug in LISTINGS:
            for product in self._fetch_listing(slug):
                # First listing to yield an id wins; the game listings run
                # first. See the module docstring — defensive, not load-bearing.
                by_id.setdefault(product.id, product)
        yield from by_id.values()

    def _fetch_listing(self, slug: str) -> Iterable[Product]:
        """Yield every product of one category, page by page.

        A malformed response always raises. An **empty** first page raises only
        for the two game listings: neither is ever empty (32 and 23 products),
        so an empty one is a broken query or a cold cache, and failing loudly
        shows the site red on the status board and alarms after
        ``ALARM_MIN_CONSECUTIVE_FAILURES`` runs instead of quietly dropping a
        game's whole catalogue for a run.

        The pre-order listing is exempt, because "no pre-orders open right now"
        is an ordinary state for it — a shop between releases empties that term
        legitimately, and treating it as a failure would alarm every run and
        take the two game listings down with it.
        """
        for page in range(1, MAX_PAGES + 1):
            url = LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError as exc:
                # A 200 that isn't JSON is a WAF challenge or a cached HTML error
                # page, never an empty catalogue.
                raise ValueError(f"{self.name}: non-JSON response for {url}") from exc
            if not isinstance(data, list):
                raise ValueError(
                    f"{self.name}: expected a JSON array from {url}, "
                    f"got {type(data).__name__}"
                )
            if not data:
                if page == 1 and slug in GAME_BY_SLUG:
                    raise ValueError(
                        f"{self.name}: empty catalogue for {slug} from {url}"
                    )
                if page == 1:
                    # WARNING, not INFO: this is also the only way the pre-order
                    # term breaking shows up. PREORDER_SLUG does double duty —
                    # the listing fetched here and the term `_availability`
                    # reads — and the Store API answers an unknown slug with an
                    # empty array rather than an error. So a merchant rename
                    # would empty this listing *and* silently make every
                    # pre-order on the site report IN_STOCK for ever, with
                    # nothing red on the status board to say so.
                    logger.warning(
                        "[%s] %s listing is empty: either no pre-orders are "
                        "open, or the term was renamed (pre-orders would then "
                        "silently read as in-stock)",
                        self.name,
                        slug,
                    )
                return  # a later page running out is ordinary pagination

            for item in data:
                product = self._parse_item(item, slug)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        raise ValueError(
            f"{self.name}: {slug} hit the {MAX_PAGES}-page cap; "
            f"catalogue may be truncated"
        )

    def _parse_item(self, item: dict, slug: str) -> Product | None:
        """Parse one Store API product returned by the ``slug`` listing.

        For a game listing the game comes from ``slug`` itself. For the
        pre-order listing it is read off the product's own terms, then off its
        name; a product that names no tracked game is **dropped** (see below).
        Returns ``None`` when no stable ``id`` can be derived.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        categories = item.get("categories") or []
        slugs = {c.get("slug") or "" for c in categories}

        game = GAME_BY_SLUG.get(slug)
        if game is None:
            # Pre-order listing: attribute from the product's own terms…
            for cat_slug in sorted(slugs):
                if cat_slug in GAME_BY_SLUG:
                    game = GAME_BY_SLUG[cat_slug]
                    break
        if game is None:
            # …then from its name, and drop it if that names no tracked game.
            #
            # This listing is fetched only to catch a *tracked* game's pre-order
            # that the game listings missed, so anything unattributable is not
            # ours to yield. Dropping it here rather than leaving it to the
            # runner's keyword gate matters: that gate keeps a product on
            # `is_target(...) or matched_watchlist(...)`, and a watchlist rule
            # that omits its game — the shape you get typing a bare keyword into
            # the Discord status channel — matches on name alone. A rule like
            # "display" would otherwise start tracking this shop's MTG, Lorcana
            # and Riftbound pre-orders and route them to the Pokémon channel.
            game = detect_game(
                html.unescape(item.get("name", "")), config.GAME_KEYWORDS
            )
            if game not in LABEL_BY_GAME:
                return None

        # The game label first, then the merchant's own taxonomy terms — which
        # carry the product type that deal detection reads. `filters.is_target`
        # matches KEYWORDS against name + category, so the label is what keeps a
        # product named without its game ("Coffret premium Méga-Amphinobi")
        # inside the gate.
        term_names = [html.unescape(c.get("name", "")) for c in categories]
        category_name = ", ".join([LABEL_BY_GAME[game]] + term_names)

        prices = item.get("prices") or {}
        price_minor = prices.get("price")
        price = None
        if price_minor not in (None, "", "0"):
            minor_unit = prices.get("currency_minor_unit", 2)
            francs, cents = divmod(int(price_minor), 10**minor_unit)
            # Switzerland writes the decimal point as "." — the CHF format
            # `deals.parse_price` documents.
            price = f"{francs}.{cents:0{minor_unit}d} CHF"

        images = item.get("images") or []
        src = images[0].get("src") if images else None
        image_url = self.absolute(src) if src else None

        return Product(
            id=str(product_id),
            name=html.unescape(item.get("name", "")),
            url=self.absolute(item.get("permalink", "")),
            game=game,
            category=category_name,
            price=price,
            release=None,
            availability=self._availability(item, slugs),
            image_url=image_url,
        )

    @staticmethod
    def _availability(item: dict, slugs: set[str]) -> Availability:
        """Map one product's stock flags and terms to an Availability.

        The ``pre-commandes`` term is this shop's only pre-order signal: its
        pre-orders are sold as ordinary stock (``is_in_stock: true``,
        ``is_on_backorder: false``, "Ajouter au panier"), and the product page's
        sole pre-order marking is that category link.

        Stock is therefore checked **first**, so a term left on a sold-out
        pre-order can't advertise it as orderable — the live catalogue holds
        exactly that case (id 158219, in ``pre-commandes`` with
        ``is_in_stock: false``), and calling it PREORDER would defeat
        ``NOTIFY_ONLY_ORDERABLE``. ``is_on_backorder`` is still honoured after
        the term, so the generic WooCommerce pre-order shape keeps working if
        the shop ever switches to it.
        """
        if not item.get("is_in_stock") and not item.get("is_on_backorder"):
            return Availability.OUT_OF_STOCK
        if PREORDER_SLUG in slugs or item.get("is_on_backorder"):
            return Availability.PREORDER
        return Availability.IN_STOCK

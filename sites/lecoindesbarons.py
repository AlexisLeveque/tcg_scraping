"""lecoindesbarons scraper — WooCommerce Store API JSON, no HTML scraping.

lecoindesbarons.com is a WordPress/WooCommerce shop whose public,
unauthenticated Store API (``/wp-json/wc/store/v1/products``) exposes
everything we need, so there is no HTML to parse. Same endpoint family as
``sites/lantredepo.py`` / ``sites/all4play.py``.

Behind Cloudflare, but only as a plain CDN: the Store API answers 200 to
urllib3's own fingerprint, so no ``impersonate`` (verified 2026-08-06 —
default-UA ``requests`` and a Chrome UA both returned the full catalogue).
Not Shopify, so no ``throttle_group``.

One request per game
--------------------
The shop's two **top-level** game categories are fetched separately —
``cartes-pokemon`` (83 products) and ``cartes-onepiece`` (28). WooCommerce's
taxonomy query **includes child terms**, so each covers its game's tree whole
(``display-pokemon``, ``booster-one-piece``, …) and no sub-category sweep is
needed. At the server's ``per_page`` cap of 100 (200 is rejected with
``rest_invalid_param``) that is 2 requests per run.

``category`` does accept a comma-separated OR, and one combined request for
both games returns the same 111 products for the same 2 requests. It is *not*
used, because then the game has to be read back off each product — and that is
not always possible. Two child terms of the queried categories name no game at
all (``coffret-dresseur-delite``, ``collection-de-cartes``), and this shop
demonstrably files a product under a subcategory *alone*: id 170781
("Pokémon – Pack – 1 display ME03 + …") carries only ``pack-pokemon``. A
product filed under one of those two would be un-attributable and silently
dropped — a missed alert with nothing in the log to show for it. Fetching per
game makes the game a property of the *request*, so it can never be
un-derivable. The cost is nil: 83 and 28 both fit in one page.

For the same reason the game's own label is prepended to ``Product.category``.
The keyword gate matches ``KEYWORDS`` against name + category, so a product
whose taxonomy is only "Collection de cartes" and whose title omits the game
would otherwise never be tracked. Only the **game label** is hardcoded, never a
type word — see ``sites/displayz.py`` for what a hardcoded per-listing *type*
costs. The merchant's own terms follow it and carry the type
("Pokémon, Display Pokémon"), which is what deal detection reads.

``_fields`` trims the response to what :class:`~scraper.models.Product`
actually uses, which matters at 288 runs/day: the untrimmed payload is ~11.5 KB
per product, and dropping ``description`` alone takes a full page from 51 KB
gzipped to 26 KB. ``images`` is kept at full width despite being the bulk of
what remains — the nested form ``images.src`` is accepted but returns
``"images": []`` for every product, so it is a silent way to lose every alert
thumbnail rather than a saving.

``orderby=id&order=asc`` is for pagination safety, not for the order itself:
the default ordering is by date/menu order, which a merchant edit can shift
*between* two page requests, silently moving a product across the page
boundary. Ids are immutable, so consecutive pages can never overlap or leave a
gap.

Release dates are deliberately **not** scraped. They exist only in
``description`` (33 of 111 products carry a "Date de sortie prévue pour le :"
line), which doubles the payload, and the field is unreliable anyway — the
live catalogue holds a month-only value ("Mars 2026"), two rows whose date
sits outside the sentence, and one corrupted by a price ("5 Juin 15,992026").
``release`` stays ``None``, as on ``lantredepo``.

Singles are excluded
--------------------
``cartes-a-lunite-pokemon`` (159 single cards) is a child of
``cartes-pokemon``, so the query above pulls it in. It contributes nothing
today — every single is sold out, and sold-out products are hidden (below) —
but a restock would put up to 159 individual cards into one run as ``NEW``.
They are also not what this project tracks. Dropped per-product on that slug
rather than by trying to exclude the term server-side, which the Store API
has no parameter for.

Availability
------------
Out-of-stock products are **hidden from the catalogue** (WooCommerce's "hide
out of stock items" setting): a 100-product store-wide sample returned
``is_in_stock: True`` with zero exceptions, so a sold-out item *vanishes* from
the API rather than flipping.

That is exactly what :attr:`BaseScraper.absence_means_unavailable` exists for,
and this scraper sets it. Without it the runner carries an unseen product's last
snapshot forward verbatim, which here would make a sell-out invisible **and
silence the restock**: the product returns at its old price, diffs equal to its
stale ``in_stock`` snapshot, and emits nothing at all — losing the most valuable
alert this project sends. With the flag the runner records the missing product
``OUT_OF_STOCK``, which arms ``BACK_IN_STOCK`` for its return.

The flag's price is that a truncated response would mark the shortfall sold out,
which is why :meth:`fetch` raises rather than yielding a partial catalogue.

``is_on_backorder`` is this shop's pre-order signal, and it is *not* the
generic WooCommerce reading of "buyable now, ships late". The theme renders
its own ``Précommande <date>`` badge on exactly these products, they carry a
negative stock level (``stocklevel: -500``), and their product page omits the
"En stock" line an ordinary product shows. Verified 2026-08-06 against a
control: an in-stock display whose description *does* carry a release date
shows no badge anywhere, so the badge tracks the backorder flag rather than
the date. Mapping these to ``IN_STOCK`` would put "En stock" in Discord on an
item the shop itself sells as a 28 August pre-order.

``add_to_cart.text`` gives nothing here — it is "Ajouter au panier" for
backordered and stocked products alike (no pre-order plugin), so the boolean
is the only signal.

Language
--------
This shop names the language in the title ("… en français", "… en coréen") for
89 of its 111 products, and it sells a lot of **Korean** imports — 14 of them,
all sealed displays, which is the exact shape the curated deal channels look
for. ``filters.is_french`` does not know the word: its import-tag regex covers
English/Japanese/Chinese only, so every one of those Korean displays reads as
French and lands in the French-only deal channel (all 14 verified doing so
before this was added). So ``language`` is set per product from the title —
the same per-product fix ``kairyu`` and ``onepiece-cards`` use, rather than
widening the shared regex.

A title with no language tag leaves ``language`` at ``None`` on purpose, so the
core heuristic still runs: it is what reads "One Piece CG – Starter Deck – ST14
3D2Y – EN" as an import, and untagged-means-French is the right default for the
rest.
"""

from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's server-enforced cap (per_page=200 returns HTTP 400
# rest_invalid_param); also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages *per listing*: the larger listing is 83 products, so
# this is generous headroom in case the endpoint ever ignores ?page and keeps
# returning a full page (WAF, cache).
MAX_PAGES = 10

# Only the fields Product uses — see the module docstring on why `images` is
# kept whole and `description` is dropped.
_FIELDS = "id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images"

LIST_URL = (
    "https://lecoindesbarons.com/wp-json/wc/store/v1/products"
    "?category={slug}"
    "&orderby=id&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={_FIELDS}"
)

# (top-level category slug, game, label prepended to Product.category).
# The label is what makes the game survive into the keyword gate — see the
# module docstring. It is a game name only: putting a *type* word here would
# type every product in the listing (the displayz bug).
LISTINGS: tuple[tuple[str, Game, str], ...] = (
    ("cartes-pokemon", Game.POKEMON, "Pokémon"),
    ("cartes-onepiece", Game.ONE_PIECE, "One Piece"),
)

# Single cards: tracked by nobody here, and a restock would flood one run.
# See the module docstring.
_EXCLUDED_SLUGS = frozenset({"cartes-a-lunite-pokemon"})

# "… en coréen" / "… en français" — the shop's own language tag, always at the
# end of the title. Accents are optional because the catalogue holds both
# "français" and "francais". See the module docstring on why this is read here
# rather than left to `filters.is_french`.
_LANGUAGE_RE = re.compile(
    r"\ben\s+(fran[çc]ais|anglais|cor[ée]en|japonais|chinois)\b", re.I
)
_LANGUAGE_CODES = {
    "francais": "fr",
    "anglais": "en",
    "coreen": "kr",
    "japonais": "jp",
    "chinois": "cn",
}


def _language_of(name: str) -> str | None:
    """The language code the title declares, or ``None`` if it declares none."""
    match = _LANGUAGE_RE.search(name)
    if match is None:
        return None
    word = (
        unicodedata.normalize("NFD", match.group(1))
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    return _LANGUAGE_CODES.get(word)


@register
class LeCoinDesBarons(BaseScraper):
    name = "lecoindesbarons"
    base_url = "https://lecoindesbarons.com"
    # No game_hint — one listing per game, so the game is known per request.
    # No throttle_group/impersonate — plain WooCommerce Store API behind a
    # pass-through Cloudflare, no TLS-fingerprint concern (see docstring).

    # This shop hides sold-out products from the catalogue, so a product missing
    # from a run has sold out rather than been missed. fetch() upholds the
    # attribute's contract: it returns the complete catalogue or raises.
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        """Yield both games' whole catalogues, or raise.

        Never yields a *partial* catalogue: because this scraper sets
        ``absence_means_unavailable``, a product missing from the run is recorded
        as sold out, so a silently-truncated response would mark the shortfall
        OUT_OF_STOCK and alert the lot as BACK_IN_STOCK next run. With one
        listing per game that cuts both ways — a failed Pokémon request must not
        let the 28 One Piece products stand as "the catalogue" and bury the other
        83. Any malformed or empty response therefore raises, failing the site
        loudly (red on the status board, and the alarm channel after
        ``ALARM_MIN_CONSECUTIVE_FAILURES`` runs) instead of going quietly dark.
        The runner materialises this generator with ``list()``, so a raise part
        way through discards the products already yielded and saves no state.

        Deliberately stricter than the sibling ``lantredepo`` / ``all4play``
        scrapers, which treat a non-JSON body as the end of pagination — a
        reading only safe for a site whose state does not depend on the
        catalogue being complete.
        """
        for slug, game, label in LISTINGS:
            yield from self._fetch_listing(slug, game, label)

    def _fetch_listing(self, slug: str, game: Game, label: str) -> Iterable[Product]:
        """Yield every product of one game's category tree, page by page."""
        for page in range(1, MAX_PAGES + 1):
            url = LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError as exc:
                # A 200 that isn't JSON is a WAF challenge or a cached HTML error
                # page, never an empty catalogue.
                raise ValueError(
                    f"{self.name}: non-JSON response for {url}"
                ) from exc
            if not isinstance(data, list):
                raise ValueError(
                    f"{self.name}: expected a JSON array from {url}, "
                    f"got {type(data).__name__}"
                )
            if not data:
                if page == 1:
                    # Neither game's tree is ever empty (83 and 28 products), so
                    # this is a broken query or a cold cache, not a real state.
                    raise ValueError(
                        f"{self.name}: empty catalogue for {slug} from {url}"
                    )
                return  # a later page running out is ordinary pagination

            for item in data:
                product = self._parse_item(item, game, label)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        raise ValueError(
            f"{self.name}: {slug} hit the {MAX_PAGES}-page cap; "
            f"catalogue may be truncated"
        )

    def _parse_item(self, item: dict, game: Game, label: str) -> Product | None:
        """Parse one WooCommerce Store API product from a known game's listing.

        ``game``/``label`` come from the request that returned ``item`` (see the
        module docstring), so they are never guessed. Returns ``None`` when no
        stable ``id`` can be derived, or when the product is a single card.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        categories = item.get("categories") or []
        if any((c.get("slug") or "") in _EXCLUDED_SLUGS for c in categories):
            return None

        # The game label first, then the merchant's own taxonomy terms — which
        # carry the product type ("Display Pokémon", "Coffret One Piece") that
        # deal detection reads. See the module docstring.
        category_name = ", ".join(
            [label] + [html.unescape(c.get("name", "")) for c in categories]
        )

        name = html.unescape(item.get("name", ""))

        prices = item.get("prices") or {}
        price_minor = prices.get("price")
        price = None
        if price_minor not in (None, "", "0"):
            minor_unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(price_minor), 10 ** minor_unit)
            price = f"{euros},{cents:0{minor_unit}d} €"

        # Backorder first: a backordered item also reports is_in_stock True,
        # so testing stock first would hide every pre-order behind IN_STOCK.
        if item.get("is_on_backorder"):
            availability = Availability.PREORDER
        elif item.get("is_in_stock"):
            availability = Availability.IN_STOCK
        else:
            availability = Availability.OUT_OF_STOCK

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
            language=_language_of(name),
        )

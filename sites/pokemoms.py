"""Pokemoms scraper — WooCommerce Store API JSON, no HTML scraping.

Not Shopify — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``),
the same endpoint family as ``sites/figuyatta.py`` / ``sites/konobacards.py``.

Pokemoms' Pokémon catalogue is dominated by non-TCG merch (Funko Pop,
Loungefly bags, plushes, ...) and by accessories (sleeves/binders/protectors),
so this scraper filters by the site's own dedicated category ids rather than
a text search — see ``specs/pokemoms.md`` "Request budget" for exactly how
the minimal covering set (``410`` + ``419`` for Pokémon, ``525`` for One
Piece) was derived by diffing product ids across ~20 candidate categories.

**Availability has no clean structural "open pre-order" signal on this
site** (unlike figuyatta's ``add_to_cart.text == "Précommander"``): no
target-category product ever showed a pre-order button label at recon time,
and ``is_on_backorder`` was ``False`` on every one of 218+ sampled products.
The site does run the ``yith-pre-order-for-woocommerce`` plugin, though,
which — per WooCommerce core semantics — works by setting a product's
``stock_status`` to ``"onbackorder"`` while open for pre-order (and
``is_in_stock()`` returns ``True`` for ``onbackorder``, only ``outofstock``
makes it ``False``). So ``is_in_stock and is_on_backorder`` is the
structurally-correct PREORDER signal, **shipped per the owner's decision**
even though it is unverified against any live example at recon time (it is
``False`` everywhere today, so this scraper simply won't emit ``PREORDER``
until the site actually drives a product that way — see
``specs/pokemoms.md`` "Availability mapping").

For products that are out of stock, the only other signal is the free-text
"DATE DE SORTIE OFFICIELLE : <date>" line in ``short_description`` — but
that text is never removed after release (present on displays released over
a year before recon), so its mere presence is not a "still upcoming" signal.
The date itself must be parsed and compared against "today" (injectable, see
``_availability``): a future date means genuinely not yet released
(``COMING_SOON``), a past one means "just out of stock" (``OUT_OF_STOCK``).
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's confirmed hard cap (per_page=150 returns HTTP 400); also our
# stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages per category, in case the endpoint ever ignores ?page
# and keeps returning a full page (WAF, edge cache). All three target
# categories fit in a single page today (15, 2, 12 products), so this is
# generous headroom.
MAX_PAGES = 10

# Card-protector accessories mis-categorized into the sealed-product tree
# (see specs/pokemoms.md "Excluding the 2 non-sealed accessory items").
_EXCLUDED_CATEGORY_NAMES = {"Protection Acrylique"}

# Shared/umbrella category names every target product also carries alongside
# its own leaf — categories are returned alphabetically by the API, not in
# parent->child order, so "first"/"last" is not a usable heuristic; instead
# prefer any entry that isn't one of these generic names.
_GENERIC_CATEGORY_NAMES = {
    "Pokémon", "One Piece", "Coffrets & Boosters", "Autres TCG", "Animés",
    "Rangements & Protections Pokémon", "Protection Acrylique",
}


def _combine_category(game_label: str, product_type: str) -> str:
    """Fold the (hardcoded, per-listing) game label into the per-product
    type, e.g. ``("Pokémon", "Deck")`` -> ``"Pokémon Deck"``.

    Skips the prefix when the type already names the game (One Piece's own
    "One Piece TCG" leaf category), to avoid an awkward "One Piece One Piece
    TCG" — everywhere else the type is a plain type word with no game name
    in it, so the two combine cleanly. See ``category-carries-game-and-type``
    for why *both* halves are needed: the game label so the central keyword
    gate keeps tracking the product, the type so deal detection still works.
    """
    if not product_type:
        return game_label
    if normalize(game_label) in normalize(product_type):
        return product_type
    return f"{game_label} {product_type}"


_RELEASE_RE = re.compile(r"DATE DE SORTIE OFFICIELLE\s*:\s*([^<\n]+)", re.I)
_DATE_RE = re.compile(r"(\d{1,2})(?:er)?\s+([a-zéû]+)\s+(\d{4})")
_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}


@register
class Pokemoms(BaseScraper):
    name = "pokemoms"
    base_url = "https://pokemoms.fr"

    # WooCommerce Store API, filtered by the site's own dedicated categories
    # per game — see specs/pokemoms.md "Request budget" for how this minimal
    # covering set was derived (410 union 419 for Pokémon, 525 for One
    # Piece). Static, immutable term ids confirmed during recon; no discovery
    # request needed at runtime.
    #
    # The game label is hardcoded per category id (not read from the
    # product's own `categories`, unlike the per-product *type* below):
    # several real Pokémon products (e.g. "Deck combat de ligue Mega Lucario
    # Ex", id 60344) mention neither "pokemon" nor "one piece" in their name,
    # and the recon spec's category rule deliberately strips the generic
    # "Pokémon"/"One Piece" tag in favour of a specific one ("Deck",
    # "Coffrets", ...) for display. Without the game label folded back in,
    # `filters.is_target` would silently drop these products from tracking
    # entirely (name+category text never contains "pokemon"/"one piece") —
    # the exact failure mode documented for masterset/hitndrop/kairyu. See
    # `_combine_category`.
    _category_ids = [(410, "Pokémon"), (419, "Pokémon"), (525, "One Piece")]

    def fetch(self) -> Iterable[Product]:
        for category_id, game_label in self._category_ids:
            yield from self._scrape_category(category_id, game_label)

    def _scrape_category(self, category_id: int, game_label: str) -> Iterable[Product]:
        """Paginate ``category=category_id`` and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON body ends this
        category cleanly rather than aborting the whole site run — the
        runner materialises ``fetch()`` with ``list()``, so an exception here
        would discard every product already yielded, not just the failed
        page.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; skipping rest of category",
                    self.name, url,
                )
                return
            # A valid-JSON but non-list 200 body (e.g. a WooCommerce error
            # object `{"code":..., "message":...}` served with status 200, or
            # an edge/WAF error page as JSON) slips past the JSONDecodeError
            # guard above; iterating it would hand `_parse_item` a bare string
            # key and raise AttributeError out of the whole site fetch — the
            # exact "discard everything already yielded" failure the guard
            # exists to prevent. Treat it as the end of the category instead.
            if not isinstance(data, list):
                logger.warning(
                    "[%s] expected a JSON array from %s, got %s; skipping rest "
                    "of category", self.name, url, type(data).__name__,
                )
                return
            if not data:
                return

            for item in data:
                product = self._parse_item(item, game_label)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] category %s hit the %d-page cap; results may be truncated",
            self.name, category_id, MAX_PAGES,
        )

    def _parse_item(self, item: dict, game_label: str) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` or ``permalink`` can be
        derived, or when the product is one of the "Protection Acrylique"
        accessories that are mis-categorized into the sealed-product tree.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        # `url` is a load-bearing field (the Discord alert links to it). An
        # empty permalink would resolve via self.absolute("") to the site
        # homepage, alerting with a link that points nowhere useful — skip the
        # product entirely, as with a missing id. The Store API always
        # populates permalink, so this is a defensive guard, not a live case.
        permalink = item.get("permalink") or ""
        if not permalink:
            return None

        categories = item.get("categories") or []
        # Category names carry HTML entities (e.g. "Coffrets &amp; Boosters")
        # on this site — unescape before comparing against the generic-name
        # set, otherwise the entity-bearing form never matches its plain
        # counterpart and umbrella categories leak through as "specific".
        cat_names = [html.unescape(c.get("name", "")) for c in categories]
        if set(cat_names) & _EXCLUDED_CATEGORY_NAMES:
            return None  # card-protector accessory, not sealed TCG product

        name = html.unescape(item.get("name", ""))

        price = None
        minor = (item.get("prices") or {}).get("price")
        if minor not in (None, ""):
            price = f"{int(minor) / 100:.2f}".replace(".", ",") + " €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_on_backorder = bool(item.get("is_on_backorder"))
        release_text, release_date = self._release(item.get("short_description") or "")
        availability = self._availability(is_in_stock, is_on_backorder, release_date)

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        specific = [n for n in cat_names if n not in _GENERIC_CATEGORY_NAMES]
        product_type = (specific or cat_names)[0] if cat_names else ""
        category = _combine_category(game_label, product_type)

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(permalink),
            category=category,
            price=price,
            release=release_text,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _release(short_description: str) -> tuple[str | None, date | None]:
        """Extract the raw "DATE DE SORTIE OFFICIELLE" text and, if it
        parses, the date itself.

        The raw text is kept for display even when the date fails to parse
        (unexpected format) — only the parsed ``date`` feeds availability.
        """
        m = _RELEASE_RE.search(short_description)
        if not m:
            return None, None
        text = m.group(1).strip()
        dm = _DATE_RE.search(text.lower())
        if not dm:
            return text, None
        day, month_name, year = dm.groups()
        month = _MONTHS.get(month_name)
        if not month:
            return text, None
        try:
            return text, date(int(year), month, int(day))
        except ValueError:
            return text, None

    @staticmethod
    def _availability(
        is_in_stock: bool,
        is_on_backorder: bool,
        release_date: date | None,
        today: date | None = None,
    ) -> Availability:
        if is_in_stock and is_on_backorder:
            # Structurally derived from WooCommerce/YITH semantics (the
            # yith-pre-order-for-woocommerce plugin sets stock_status to
            # "onbackorder" while a product is open for pre-order, and
            # is_in_stock() is True for "onbackorder" — only "outofstock"
            # makes it False). Unverified against a live example at recon
            # time (is_on_backorder was False on every one of 218+ sampled
            # products) — shipped anyway per the owner's decision: it's
            # cheap, correct per WooCommerce's own docs, and self-corrects
            # the day a real pre-order-via-backorder product appears. See
            # specs/pokemoms.md "Availability mapping".
            return Availability.PREORDER
        if is_in_stock:
            return Availability.IN_STOCK
        if release_date is not None and release_date > (today or date.today()):
            # Genuinely not yet released — the stated release date is still
            # in the future. The mere presence of a "DATE DE SORTIE
            # OFFICIELLE" line is not enough on its own: it's never removed
            # after release, so a past date here means "just out of stock",
            # not "upcoming" (see the OUT_OF_STOCK fallback below).
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK

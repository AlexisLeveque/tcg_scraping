"""lemaitredejeux scraper — WooCommerce Store API JSON, no HTML scraping.

shop.lemaitredejeux.ch is a Swiss (Lausanne) **general board-game shop** that
also carries a collectible-card section, running WordPress/WooCommerce on plain
Apache. Its public, unauthenticated Store API
(``/wp-json/wc/store/v1/products``) exposes everything a
:class:`~scraper.models.Product` needs, so there is no HTML to parse — same
endpoint family as ``sites/lecercledujeu.py`` / ``sites/lecoindesbarons.py`` /
``sites/lantredepo.py``. Prices are in **CHF**. See specs/lemaitredejeux.md.

No ``impersonate`` (no CDN in front of the shop, plain urllib3 gets a 200), no
``throttle_group`` (not Shopify), no ``game_hint`` (one listing carries several
games).

Three requests per run
----------------------
Each of the three listings below is a single page today (58 / 11 / 0 items,
``X-WP-TotalPages: 1``), so a run costs 3 requests:

- ``category=jeux-de-cartes`` — WooCommerce's taxonomy query includes child
  terms, so this one request covers the shop's whole collectible-card tree
  (``pokemon``, ``disney-lorcana``, ``magic-the-gathering``, ``yu-gi-oh``,
  ``flesh-and-blood``, …) *and* any game category the merchant adds later.
  There is no One Piece category today.
- ``search=pokemon`` / ``search=one+piece`` — the category query is blind to a
  product the merchant forgot to file, and this shop has one: id 21949
  ("Pokémon : EV10.5 – Tripack Flamme Blanche FR") carries ``"categories": []``
  and appears in no category listing at all. ``search`` covers title, excerpt
  and content, which is what recovers it.

The listings overlap on purpose (10 of the 11 search hits are already in the
card tree); :meth:`fetch` dedupes on ``id``, so a product is yielded once.

Non-target games are **not** dropped here. ``config.KEYWORDS``
(``["one piece", "pokemon"]``) filters them centrally, and passing the whole
card tree through means a watchlist entry for something outside those keywords
(the watchlist widens the tracking gate) still works.

No pre-orders exist on this site
--------------------------------
A store-wide sample (1333 products, 2026-08-18) returned exactly two states:
1054 ``is_in_stock`` / 279 out of stock, **zero** products on backorder, and no
pre-order plugin (the cart label is only ever "Ajouter au panier" or "Lire la
suite"). An upcoming product is simply listed out of stock ("Bientôt de
retour"), so neither PREORDER nor COMING_SOON occurs today and what this site
brings the project is BACK_IN_STOCK on restock. The backorder flag is still
mapped (to PREORDER) because enabling backorders is the standard WooCommerce
way to open a pre-order, and it is the way this shop would most plausibly grow
one — see :meth:`LeMaitreDeJeux._availability`.

Sold-out products **stay in the catalogue** (all 279 of them are returned by
the API), so ``absence_means_unavailable`` stays off: a product missing from a
run here really is a fetch gap, and the runner's carry-forward is the right
reading. That in turn is why a truncated response is merely late data rather
than a wave of false OUT_OF_STOCK — but :meth:`fetch` still raises on a
malformed body instead of reading it as "the catalogue ended", so a WAF page or
a broken query shows red on the status board rather than going quietly dark.
"""

from __future__ import annotations

import html
import json
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

# The Store API's server-enforced cap (per_page=200 returns HTTP 400
# rest_invalid_param); also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages *per listing*: the largest listing is 58 products
# (1 page), so this is headroom in case the endpoint ever ignores ?page and
# keeps returning a full page (WAF, cache).
MAX_PAGES = 10

# Only the fields Product uses. `images` is requested WHOLE on purpose: the
# nested form `images.src` is accepted and returns "images": [] for every
# product — a silent way to lose every alert thumbnail. `description` (the full
# marketing copy) is the bulk of the untrimmed payload and is dropped.
_FIELDS = "id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images"

LIST_URL = (
    "https://shop.lemaitredejeux.ch/wp-json/wc/store/v1/products"
    "?{query}"
    # Not for the ordering itself: the default order is date/menu-order, which a
    # merchant edit can shift *between* two page requests, moving a product
    # across the page boundary. Ids are immutable.
    "&orderby=id&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={_FIELDS}"
)

# (query string, may this listing legitimately come back empty?).
# Only `one+piece` may: the shop sells none at all today, and failing the site
# every run over that would bury a real breakage in permanent red.
#
# The other two may not, for the same reason in two forms — an empty first page
# there is a broken query, not a state. The card tree holds 58 products; and
# `search=pokemon`, which returns 11, is the *only* path to a product the
# merchant left uncategorized, so a search that quietly starts answering `[]`
# (index rebuild, plugin change, cached WAF answer) would drop exactly what the
# request was added to catch, indefinitely and with the site still green.
LISTINGS: tuple[tuple[str, bool], ...] = (
    ("category=jeux-de-cartes", False),
    ("search=pokemon", False),
    ("search=one+piece", True),
)


@register
class LeMaitreDeJeux(BaseScraper):
    name = "lemaitredejeux"
    base_url = "https://shop.lemaitredejeux.ch"
    # No game_hint: one listing carries every card game the shop sells, so the
    # engine detects the game per product from name + category.
    # No impersonate / throttle_group / absence_means_unavailable — see the
    # module docstring.

    def fetch(self) -> Iterable[Product]:
        """Yield every product of the three listings, each product once."""
        seen: set[str] = set()
        for query, allow_empty in LISTINGS:
            for product in self._fetch_listing(query, allow_empty):
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _fetch_listing(self, query: str, allow_empty: bool) -> Iterable[Product]:
        """Yield one listing's products, page by page until a short page."""
        for page in range(1, MAX_PAGES + 1):
            url = LIST_URL.format(query=query, page_size=PAGE_SIZE, page=page)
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
                if page == 1 and not allow_empty:
                    raise ValueError(
                        f"{self.name}: empty catalogue for {query} from {url}"
                    )
                return  # a later page running out is ordinary pagination

            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        raise ValueError(
            f"{self.name}: {query} hit the {MAX_PAGES}-page cap; "
            f"catalogue may be truncated"
        )

    def _parse_item(self, item: dict) -> Product | None:
        """Parse one Store API product dict, or ``None`` if it has no stable id.

        ``game`` is left at its default so the runner detects it from name +
        category, and no product type is invented here: the category names are
        the merchant's own and carry the type deal detection reads.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        # Join every category name, so a product filed under several terms keeps
        # both the game and the type signal. Empty for the uncategorized
        # products this shop has (id 21949) — their name carries the game.
        categories = item.get("categories") or []
        category_name = ", ".join(
            html.unescape(c.get("name", "")) for c in categories
        )

        # The API HTML-escapes names (&#8211; for the en dash, &rsquo;, &amp;).
        name = html.unescape(item.get("name", ""))

        # `price` is the *current* price — already the discounted one on a sale
        # item, with the original left in `regular_price`. Minor units, as a
        # string ("4990" + currency_minor_unit 2 -> "49.90 CHF"). The currency
        # goes in the string because scraper/deals.py reads it back off there to
        # judge the item against the Swiss thresholds rather than the euro ones.
        prices = item.get("prices") or {}
        price_minor = prices.get("price")
        price = None
        if price_minor not in (None, "", "0"):
            minor_unit = prices.get("currency_minor_unit", 2)
            currency = prices.get("currency_code") or "CHF"
            major, minor = divmod(int(price_minor), 10 ** minor_unit)
            price = f"{major}.{minor:0{minor_unit}d} {currency}"

        images = item.get("images") or []
        src = images[0].get("src") if images else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            category=category_name,
            price=price,
            release=None,  # not exposed anywhere in the Store API
            availability=self._availability(item),
            image_url=self.absolute(src) if src else None,
        )

    @staticmethod
    def _availability(item: dict) -> Availability:
        """Map one Store API item to an :class:`Availability`.

        This shop has two states today (see the module docstring), so the
        backorder branch is defensive — no product in the store uses it. It is
        checked **first** because a backordered WooCommerce item also reports
        ``is_in_stock: True``, so the stock test would otherwise swallow it.

        It maps to PREORDER rather than IN_STOCK on the reading that costs least
        if the guess is wrong. The sibling scrapers split on this with evidence
        each way — ``lecercledujeu`` reads its "Disponible sur commande" as
        buyable-now (IN_STOCK), ``lecoindesbarons`` renders a "Précommande
        <date>" badge on exactly its backordered items (PREORDER) — and this
        shop offers none, because it has no such product at all. What it does
        have is no pre-order mechanism *whatsoever*, so the day one appears it
        will most likely be this flag (enabling backorders is the standard
        WooCommerce way to open a pre-order). Reading that as IN_STOCK would put
        "En stock" on an unshipped item and make PREORDER_OPEN unreachable here
        forever; reading an ordinary ships-late backorder as PREORDER only
        mislabels an alert that fires either way, since both states are orderable.

        ``stock_availability.text`` is deliberately not matched on: it is
        presentational ("En stock", "Bientôt de retour", and ``""`` on at least
        one product). The booleans are the stable half.
        """
        if item.get("is_on_backorder"):
            return Availability.PREORDER
        if item.get("is_in_stock"):
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

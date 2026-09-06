"""minotaurejeux scraper — WooCommerce Store API JSON, no HTML scraping.

Modelled closely on ``sites/lecoindesbarons.py``: one Store API request per
game category (``pokemon`` and ``one-piece`` are both leaf categories under
"Jeux de cartes à collectionner", no children to miss), games attributed from
the request rather than the product's own — occasionally sloppy — category
list, and ``absence_means_unavailable`` because sold-out products are hidden
from the catalogue rather than flipped to ``is_in_stock: false`` (a
~2,100-product store-wide sweep found zero ``is_in_stock: false`` products,
and the product sitemaps list ~1,150 more URLs than the Store API reports).

Not Shopify (plain Apache, no TLS-fingerprint block — a vanilla ``requests``
call returned 200 directly), so no ``throttle_group``/``impersonate``.

Prices are Swiss francs (``prices.currency_code == "CHF"`` on every sampled
product), so every call to :func:`~scraper.woocommerce.parse_common_fields`
passes ``default_currency="CHF"`` explicitly — the module's own default is
``"EUR"``, and a trimmed/partial ``prices`` block could otherwise mislabel a
CHF price.

Availability needs a field the shared ``FIELDS`` constant does not request —
``is_purchasable`` — so this module defines its own, extending the shared one
rather than replacing it. The mapping distinguishes three states the generic
``is_on_backorder``-only reading (used by other WooCommerce sites here)
cannot: a product can carry the "Disponible sur commande" backorder flag and
still be genuinely un-orderable (``is_purchasable: false``, price "0", the
add-to-cart button replaced by a "Lire la suite" link) — that is
``COMING_SOON``, not ``PREORDER``. Only ``is_purchasable: true`` together with
``is_on_backorder: true`` is a pre-order actually open for business. No
current Pokémon/One Piece product is in either pre-order state, but the
mechanism is store-wide WooCommerce/theme behaviour (verified on other
categories), so it applies the same way the day this shop lists a TCG
pre-order.

No release date is available anywhere in this API (a full ``description``
fetch on one product turned up only AI-generated marketing copy), so
``release`` stays ``None``, as it does on ``lecoindesbarons``/``lantredepo``.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS as _COMMON_FIELDS
from scraper.woocommerce import iter_products, parse_common_fields

# The shared FIELDS constant has no is_purchasable — the orderability signal
# this shop needs (see module docstring) — so it is added here rather than
# widening the shared constant for every other WooCommerce site.
FIELDS = _COMMON_FIELDS + ",is_purchasable"

LIST_URL = (
    "https://minotaurejeux.ch/wp-json/wc/store/v1/products"
    "?category={slug}"
    "&orderby=id&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={FIELDS}"
)

# (leaf category slug, game, label prepended to Product.category). The label
# is what makes the game survive into the keyword gate even when a listing's
# own category text omits it — see sites/lecoindesbarons.py's docstring for
# the general failure mode (id 22981 here is filed under jeux-de-role +
# pokemon, so the raw text still happens to say "pokemon", but that is not
# something to rely on in general).
LISTINGS: tuple[tuple[str, Game, str], ...] = (
    ("pokemon", Game.POKEMON, "Pokémon"),
    ("one-piece", Game.ONE_PIECE, "One Piece"),
)


@register
class MinotaureJeux(BaseScraper):
    name = "minotaurejeux"
    base_url = "https://minotaurejeux.ch"
    # No game_hint — one listing per game, so the game is known per request.

    # This shop hides sold-out products from the catalogue entirely, so a
    # product missing from a run has sold out rather than been missed.
    # fetch() upholds the attribute's contract: it returns the complete
    # catalogue or raises (see below).
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        """Yield both games' whole catalogues, or raise.

        Never yields a *partial* catalogue: because this scraper sets
        ``absence_means_unavailable``, a product missing from the run is
        recorded as sold out, so a silently-truncated response would mark the
        shortfall OUT_OF_STOCK and alert the lot as BACK_IN_STOCK next run.
        Any malformed or empty response therefore raises rather than going
        quietly dark, per ``iter_products(strict=True, allow_empty=False)``.
        """
        for slug, game, label in LISTINGS:
            yield from self._fetch_listing(slug, game, label)

    def _fetch_listing(self, slug: str, game: Game, label: str) -> Iterable[Product]:
        """Yield every product of one game's category, or raise.

        ``allow_empty=False``: neither category is ever empty today (17 and 7
        products), so an empty one is a broken query or a cold cache.
        """
        for item in iter_products(
            self,
            LIST_URL,
            params={"slug": slug},
            strict=True,
            allow_empty=False,
            what=f"category={slug}",
        ):
            product = self._parse_item(item, game, label)
            if product is not None:
                yield product

    def _parse_item(self, item: dict, game: Game, label: str) -> Product | None:
        """Parse one WooCommerce Store API product from a known game's listing.

        ``game``/``label`` come from the request that returned ``item`` (see
        the module docstring), so they are never guessed. Returns ``None``
        when no stable ``id``/``permalink`` can be derived.
        """
        fields = parse_common_fields(item, self, default_currency="CHF")
        if fields is None:
            return None

        # A *missing* is_purchasable is not a false one. The whole availability
        # mapping hangs off a field this module adds to `_fields` by hand, and
        # the Store API accepts an unknown entry there silently — that is how
        # `images.src` returns [] for every product (see scraper/woocommerce.py).
        # Read absently, `.get()` would answer None for all 24 products, grade
        # the catalogue COMING_SOON, and NOTIFY_ONLY_ORDERABLE would then drop
        # every alert this shop can produce — while the fetch succeeded, so the
        # status board stays green and nothing ever says the shop went dark.
        # Raising instead turns that into a red site and an alarm, which is the
        # same trade `impersonate` makes against yielding an empty catalogue.
        if "is_purchasable" not in item:
            raise ValueError(
                f"{self.name}: product {item.get('id')} has no is_purchasable "
                f"field — the availability mapping cannot be derived; check "
                f"_fields in sites/minotaurejeux.py"
            )

        # Check is_purchasable first: a product can carry the backorder flag
        # and a positive is_in_stock while still being genuinely un-orderable
        # (see module docstring) — only is_purchasable can tell them apart.
        if not item["is_purchasable"]:
            availability = Availability.COMING_SOON
        elif item.get("is_on_backorder"):
            availability = Availability.PREORDER
        elif item.get("is_in_stock"):
            availability = Availability.IN_STOCK
        else:
            availability = Availability.OUT_OF_STOCK

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            # The game label first, then the merchant's own taxonomy terms —
            # which carry the product type — so both the keyword gate and
            # deal detection have what they need. See module docstring.
            category=", ".join(filter(None, [label, fields.category])),
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
        )

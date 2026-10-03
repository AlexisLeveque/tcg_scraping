"""mgs-shop.fr scraper — WooCommerce Store API JSON, no HTML scraping.

MGS Shop is a French WordPress/WooCommerce shop (Pokémon and One Piece among
other games). Its public Store API answers plain ``requests`` with 200 JSON
through Cloudflare, so no ``impersonate``; it is not Shopify, so no
``throttle_group``. ``robots.txt`` disallows ``/wp-json/`` (a Yoast default);
it is the same endpoint a dozen other sites here use.

Two requests per run
--------------------
The shop is ~85% sold-out archive that never changes, so a full crawl (6
requests) would mostly re-read static data. Instead, both queries cover
``category=48,264`` (``jcc-pokemon`` + ``jcc-one-piece``, comma = OR; the
categories include their children):

- **A, orderable** — ``stock_status=instock,onbackorder``, paginated normally
  (30 products today, one page). ``onbackorder`` costs nothing and keeps a
  backordered product (orderable, ``is_in_stock: true``) from reading as absent. Catches everything orderable, old catalogue included.
- **B, newest 100** — ``orderby=id&order=desc``, page 1 only. Announced
  pre-orders that are not yet orderable (``COMING_SOON``) are always new, so
  they sit at the top of the id order. This is a fixed *window*, not a
  paginated listing, hence the dedicated `_fetch_newest` rather than
  ``iter_products`` (whose page cap would warn/raise on every healthy run).

A and B overlap; `fetch` dedupes by id.

``absence_means_unavailable``: A hides sold-out products, so a sell-out is a
product *vanishing* from A (and from B once it scrolls out of the newest 100).
Absence is the signal, hence ``strict=True`` on A: a truncated answer must fail
red rather than mark the shortfall sold out.

Availability
------------
The pre-order tell is a category term starting with ``precommande``
(``precommande-pkm`` today; a One Piece twin would follow the same pattern) —
not the ``[PRECOMMANDE]`` name prefix, which is missing on one live pre-order
and present on one that is not. ``is_in_stock`` then splits orderable from not:
in stock -> ``PREORDER``, not -> ``COMING_SOON``. The API cannot tell an
announced pre-order from a sold-out one (both are ``is_in_stock: false``), so
``COMING_SOON`` here means "a pre-order you cannot order right now"; both are
unorderable, so alerting is the same either way.

Game and language
-----------------
Pokémon products carry no game term of their own (their terms are
"Display", "Coffret", a set name…), so `_parse_item` prepends the game label to
``category`` — the same device ``2nains`` uses — keeping ``filters.is_target``
satisfied for names that omit it. Only a game name goes in the label, never a
type word. The ``chinese`` term marks Chinese imports: ``language="cn"``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import config
from scraper.base import BaseScraper
from scraper.filters import detect_game
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

_BASE = (
    "https://mgs-shop.fr/wp-json/wc/store/v1/products"
    "?category=48,264&orderby=id"
)
URL_IN_STOCK = (
    _BASE + "&stock_status=instock,onbackorder&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={FIELDS}"
)
URL_NEWEST = _BASE + f"&order=desc&per_page=100&page=1&_fields={FIELDS}"

PREORDER_PREFIX = "precommande"
CHINESE_SLUG = "chinese"

# Every term under the One Piece branch (jcc-one-piece, id 264) carries this in
# its slug (jcc-one-piece, deck-jcc-one-piece, display-jcc-one-piece…).
ONE_PIECE_SLUG_MARK = "one-piece"

LABEL_BY_GAME: dict[Game, str] = {
    Game.POKEMON: "Pokémon",
    Game.ONE_PIECE: "One Piece",
}


@register
class MgsShop(BaseScraper):
    name = "mgsshop"
    base_url = "https://mgs-shop.fr"
    # The in-stock query hides sold-out products: absence is the signal.
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        """Yield every product of the in-stock query and the newest-100 window."""
        seen: set[str] = set()
        streams = (
            iter_products(
                self, URL_IN_STOCK, strict=True, allow_empty=True, what="orderable"
            ),
            self._fetch_newest(),
        )
        for stream in streams:
            for item in stream:
                product = self._parse_item(item)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _fetch_newest(self) -> Iterable[dict]:
        """Yield the newest 100 products — one fixed page, never paginated.

        Same guards as ``woocommerce.iter_products`` (non-JSON, non-array,
        never-empty), which can't be reused here: it treats a full page as
        "more to come" and would fail on the page cap every run.
        """
        try:
            data = json.loads(self.get(URL_NEWEST))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{self.name}: non-JSON response for newest") from exc
        if not isinstance(data, list):
            raise ValueError(
                f"{self.name}: expected a JSON array for newest, "
                f"got {type(data).__name__}"
            )
        if not data:
            raise ValueError(f"{self.name}: empty catalogue for newest")
        yield from data

    def _parse_item(self, item: dict) -> Product | None:
        """Parse one Store API product, or ``None`` when it has no stable id."""
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        slugs = fields.slugs
        # The name usually states the game; the One Piece terms back it up, and
        # everything else under the query is the Pokémon branch.
        game = detect_game(fields.name, config.GAME_KEYWORDS)
        if game not in LABEL_BY_GAME:
            one_piece = any(ONE_PIECE_SLUG_MARK in slug for slug in slugs)
            game = Game.ONE_PIECE if one_piece else Game.POKEMON

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            # Game label first (keeps `is_target` satisfied for names that omit
            # the game), then the shop's own terms, which carry the type.
            category=", ".join(filter(None, [LABEL_BY_GAME[game], fields.category])),
            price=fields.price,
            release=None,
            availability=self._availability(item, slugs),
            image_url=fields.image_url,
            language="cn" if CHINESE_SLUG in slugs else None,
        )

    @staticmethod
    def _availability(item: dict, slugs: set[str]) -> Availability:
        """Map the pre-order term and ``is_in_stock`` to an Availability.

        ``PREORDER`` is reserved for orderable-now: 6 of the 14 live pre-orders
        are priced but not purchasable (``is_in_stock: false`` — announced or
        sold out, the API does not say which).
        """
        in_stock = bool(item.get("is_in_stock"))
        if any(slug.startswith(PREORDER_PREFIX) for slug in slugs):
            return Availability.PREORDER if in_stock else Availability.COMING_SOON
        return Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK

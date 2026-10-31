"""Fuji-Store scraper — WooCommerce Store API (JSON, no HTML parsing).

Two Store API requests per page (Pokémon category id 16, One Piece category id
27), paginated at ``per_page=100`` (the server-enforced max) until a page
returns fewer than 100 items. ``game_hint`` is set per category since each
request is already scoped to one game.

The Store API reuses ``is_in_stock`` for both "genuinely out of stock" and
"not yet released", so availability needs three signals: ``prices.price``
(``"0"`` = no price set yet → pending pre-order), ``is_in_stock``, and a
best-effort release date regex'd out of the HTML description (a still-future
date on an otherwise-purchasable item promotes it to PREORDER instead of
IN_STOCK). See specs/fuji_store.md for the full mapping.
"""

from __future__ import annotations

import html as html_module
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import iter_products

# Page cap for this site alone — see `_scrape_category`. 25 pages is 2500
# products against today's 611, where the shared default (10) would leave only
# three pages of headroom on the project's largest Store API catalogue.
MAX_PAGES = 25

RELEASE_RE = re.compile(r"sortie[^<.]{0,60}", re.IGNORECASE)

MONTHS_FR = {
    "janvier": 1,
    "février": 2,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
    "decembre": 12,
}

DATE_RE = re.compile(
    r"(\d{1,2})\s*(" + "|".join(MONTHS_FR) + r")\s*(\d{4})",
    re.IGNORECASE,
)


@register
class FujiStore(BaseScraper):
    name = "fuji-store"
    base_url = "https://fuji-store.fr"

    # `rest_route`, not `/wp-json/wc/store/v1/products`: since the 2026-09 outage
    # the host answers that path a bare Apache 403, while the same route through
    # WordPress's query-string entry point serves the full catalogue. If that
    # rule was a reaction to load, the answer is the SITE_MIN_INTERVAL band in
    # config.py, never a higher cadence through this door.
    _api = "https://fuji-store.fr/?rest_route=/wc/store/v1/products"
    # Each request is scoped to one game's WooCommerce category, so the game is
    # known up front — stamped onto every Product rather than left to the
    # runner's name/category keyword detection, which misses One Piece products
    # whose name lacks "one piece" and whose (sub)category doesn't either.
    _categories = [
        (16, Game.POKEMON),
        (27, Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for category_id, game in self._categories:
            yield from self._scrape_category(category_id, game)

    def _scrape_category(self, category_id: int, game: Game) -> Iterable[Product]:
        """Paginate one game's category, guarded by the shared Store API loop.

        This used to be an unbounded ``while True``: an endpoint that ignored
        ``?page`` and kept answering a full page (WAF, edge cache) would have
        spun requests forever and hung the run. ``iter_products`` bounds it and
        adds the non-JSON / non-array guards.

        The bound is raised well above the shared default here, because this is
        the project's biggest Store API listing by far: the Pokémon category is
        **611 products / 7 pages** (specs/fuji_store.md), where every other
        WooCommerce site fits in one or two. The default 10 would leave three
        pages of headroom on a catalogue that grows with every single card
        added, and outgrowing it logs a warning rather than failing: a pre-order
        sitting past the last page would simply never fire a NEW event.

        ``strict``, because ``rest_route`` is served off the homepage: a plugin
        stripping the parameter answers a 200 HTML page, not an error, and
        read leniently that is a shorter catalogue on a green run.
        """
        for item in iter_products(
            self,
            f"{self._api}&category={category_id}"
            f"&orderby=id&order=asc&per_page={{page_size}}&page={{page}}",
            strict=True,
            allow_empty=False,
            max_pages=MAX_PAGES,
            what=f"category {category_id}",
        ):
            product = self._parse_product(item, game)
            if product is not None:
                yield product

    def _parse_product(self, item: dict, game: Game) -> Product | None:
        product_id = str(item.get("id") or "")
        if not product_id:
            return None

        name = html_module.unescape(item.get("name") or "")
        url = self.absolute(item.get("permalink") or "")

        prices = item.get("prices") or {}
        price_minor = prices.get("price", "0")
        price = self._format_price(price_minor, prices)

        release = self._extract_release(item.get("description") or "")
        is_in_stock = bool(item.get("is_in_stock"))
        availability = self._availability(price_minor, is_in_stock, release)

        images = item.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        categories = item.get("categories") or []
        category = (
            html_module.unescape(categories[0]["name"])
            if categories and categories[0].get("name")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=url,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
            category=category,
            game=game,
        )

    @staticmethod
    def _format_price(price_minor: str, prices: dict) -> str | None:
        if not price_minor or price_minor == "0":
            return None
        minor = prices.get("currency_minor_unit", 2)
        amount = int(price_minor) / (10**minor)
        # unescape turns a "&nbsp;€" suffix into "\xa0€"; splitting on any
        # whitespace (\xa0 included) and rejoining collapses it to one space.
        suffix = html_module.unescape(prices.get("currency_suffix", "€"))
        return " ".join(f"{amount:.2f} {suffix}".split())

    @staticmethod
    def _extract_release(description: str) -> str | None:
        """Return the release *date* found near a "sortie" mention, if any.

        Descriptions are free prose, so "sortie" alone matches marketing copy
        ("sortie avec seulement très peu de displays…") that would be shown as a
        release date in Discord. Only a phrase that actually carries a
        `<jour> <mois> <année>` date is kept, and only that date is returned.
        """
        text = html_module.unescape(description or "")
        for m in RELEASE_RE.finditer(text):
            date_match = DATE_RE.search(m.group(0))
            if date_match:
                return date_match.group(0).strip()
        return None

    @classmethod
    def _availability(
        cls, price_minor: str, is_in_stock: bool, release: str | None
    ) -> Availability:
        if not price_minor or price_minor == "0":
            return Availability.COMING_SOON
        if is_in_stock:
            if cls._is_future(release):
                return Availability.PREORDER
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

    @staticmethod
    def _is_future(release_text: str | None) -> bool:
        if not release_text:
            return False
        m = DATE_RE.search(release_text)
        if not m:
            return False
        day, month_name, year = m.groups()
        month = MONTHS_FR.get(month_name.lower())
        if not month:
            return False
        try:
            release_date = date(int(year), month, int(day))
        except ValueError:
            return False
        return release_date > date.today()

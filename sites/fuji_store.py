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

    _api = "https://fuji-store.fr/wp-json/wc/store/v1/products"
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
        page = 1
        while True:
            data = self.get_json(
                f"{self._api}?category={category_id}&per_page=100&page={page}"
            )
            if not data:
                break
            for item in data:
                product = self._parse_product(item, game)
                if product is not None:
                    yield product
            if len(data) < 100:
                break
            page += 1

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

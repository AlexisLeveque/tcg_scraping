"""Parkage scraper — JSON API (no headless browser, no HTML parsing).

The storefront (www.parkage.com) is a client-side-rendered Next.js app; the
actual product data comes from a public, unauthenticated backend API
(back.parkage.com). Two requests per run — one per game, ``category_id=4``
(Pokémon) and ``category_id=9883`` (One Piece Card Game), each
``limit=100&offset=0`` (the server-side cap). See specs/parkage.md for the
full field mapping / availability rules and how the API endpoint was found.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    return _SLUG_RE.sub("-", name.lower()).strip("-")


@register
class Parkage(BaseScraper):
    name = "parkage"
    base_url = "https://www.parkage.com"

    _API = "https://back.parkage.com/api/parkage/search/get"
    _IMG_BASE = "https://embedded.parkage.com/files/img/"

    # (category_id, Game) — one request per game per run.
    _LISTINGS = [
        (4, Game.POKEMON),
        (9883, Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for category_id, game in self._LISTINGS:
            url = f"{self._API}?category_id={category_id}&limit=100&offset=0"
            data = json.loads(self.get(url))
            for item in data.get("data", {}).get("list", []):
                product = self._parse_item(item, game)
                if product is not None:
                    yield product

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        item_id = item.get("id")
        name = item.get("name")
        if not item_id or not name:
            return None

        # The API returns numbers today, but a stringified price would
        # otherwise blow up the format below and kill the whole run.
        try:
            price_val = float(item.get("price") or 0)
        except (TypeError, ValueError):
            price_val = 0.0
        price = f"{price_val:.2f} €" if price_val else None

        availability = self._availability(item)

        image_path = item.get("image_url_1") or ""
        image_url = f"{self._IMG_BASE}{image_path}" if image_path else None

        return Product(
            id=str(item_id),
            name=name,
            url=f"{self.base_url}/fr/{item_id}-{_slugify(name)}",
            game=game,
            category=item.get("type") or "",
            price=price,
            release=item.get("preorder_date") or None,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(item: dict) -> Availability:
        """Derive availability from the backend's own flags (no HTML wording).

        See specs/parkage.md "Availability mapping" for the worked examples
        that motivate this exact ordering (a real price does not imply
        orderability — ``canSelling`` is the decisive flag).
        """
        is_preorder = bool(item.get("isPreorder"))
        can_sell = bool(item.get("canSelling"))
        is_stock = bool(item.get("isStock"))
        if is_preorder and can_sell:
            return Availability.PREORDER
        if is_preorder and not can_sell:
            return Availability.COMING_SOON
        if not is_preorder and is_stock and can_sell:
            return Availability.IN_STOCK
        if not is_preorder and not can_sell:
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

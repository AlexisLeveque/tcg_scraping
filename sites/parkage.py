"""Parkage scraper — JSON API (no headless browser, no HTML parsing).

The storefront (www.parkage.com) is a client-side-rendered Next.js app; the
actual product data comes from a public, unauthenticated backend API
(back.parkage.com). One listing per game, ``category_id=4`` (Pokémon) and
``category_id=9883`` (One Piece Card Game), each ``type=sealed`` and paged by
``offset`` at ``limit=100`` (the server-side cap) until a short page. See
specs/parkage.md for the full field mapping / availability rules and how the
API endpoint was found.

2026-10-03: the first version read ``offset=0`` only, on the recon's premise
that the 100 newest items were enough for a pre-order scraper. They are not:
the Pokémon catalogue is 512 sealed products, so every restock or price change
past the top 100 — the ME03 display FR and the ME02.5 ETB among them — was
invisible, and items sliding out of the window froze in state at their last
availability. ``type=sealed`` (verified live: it filters server-side) keeps
the walk off the singles that follow the sealed products in One Piece
(``type: unite``), which would otherwise be the bulk of the pages. ~8
requests/run (Pokémon 6, One Piece 2), against a JSON API.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

# The API's own cap on ``limit``; a page shorter than this is the last one.
PAGE_SIZE = 100
# 2026-10-03: Pokémon 512 sealed products (6 pages), One Piece 122 (2). Ten
# pages is ~2x headroom on the larger one.
MAX_PAGES = 10

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    return _SLUG_RE.sub("-", name.lower()).strip("-")


@register
class Parkage(BaseScraper):
    name = "parkage"
    base_url = "https://www.parkage.com"

    _API = "https://back.parkage.com/api/parkage/search/get"
    _IMG_BASE = "https://embedded.parkage.com/files/img/"

    # (category_id, Game) — one paginated listing per game.
    _LISTINGS = [
        (4, Game.POKEMON),
        (9883, Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for category_id, game in self._LISTINGS:
            for product in self._scrape_listing(category_id, game):
                # Offset paging over a list sorted newest-first: a product
                # created mid-walk shifts everything down by one and the
                # boundary item comes back on the next page.
                if product.id not in seen:
                    seen.add(product.id)
                    yield product

    def _scrape_listing(self, category_id: int, game: Game) -> Iterable[Product]:
        for page in range(MAX_PAGES):
            url = (
                f"{self._API}?category_id={category_id}&type=sealed"
                f"&limit={PAGE_SIZE}&offset={page * PAGE_SIZE}"
            )
            data = self.get_json(url)
            items = data.get("data", {}).get("list") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise ValueError(f"unexpected payload from {url}: no data.list array")
            if not items and page == 0:
                # Both games have hundreds of sealed products; an empty first
                # page is a changed API (or a dropped filter), not an empty shop.
                raise ValueError(f"no products on the first page of {url}")
            for item in items:
                product = self._parse_item(item, game)
                if product is not None:
                    yield product
            if len(items) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] hit the %d-page cap on category %s; results may be truncated",
            self.name, MAX_PAGES, category_id,
        )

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

"""Shop-TCG scraper — WooCommerce Store API (JSON, no HTML parsing).

Two Store API requests per run (one per game category, ``per_page=100``), each
returning the full catalogue in a single page. Both Pokémon and One Piece are
covered here, so ``game_hint`` is intentionally left unset — the product
``category`` string carries enough text (e.g. ``"Pokémon, ETB, Précommandes
TCG"``) for the core's game detection and the deal-type rules to work from.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import iter_products

RELEASE_RE = re.compile(r"[Ss]ortie[^—-]*")


@register
class ShopTcg(BaseScraper):
    name = "shop-tcg"
    base_url = "https://shop-tcg.fr"

    _categories = ["pokemon", "one-piece"]
    _api = "https://shop-tcg.fr/wp-json/wc/store/v1/products"

    def fetch(self) -> Iterable[Product]:
        for category in self._categories:
            yield from self._scrape_category(category)

    def _scrape_category(self, category: str) -> Iterable[Product]:
        """Paginate one game's category, guarded by the shared Store API loop.

        This used to be an unbounded ``while True``: an endpoint that ignored
        ``?page`` and kept answering a full page (WAF, edge cache) would have
        spun requests forever and hung the run. ``iter_products`` bounds it at
        ``MAX_PAGES`` and adds the non-JSON / non-array guards.
        """
        for p in iter_products(
            self,
            f"{self._api}?per_page={{page_size}}&category={category}&page={{page}}",
            what=f"category {category}",
        ):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        pid = str(p.get("id") or "")
        if not pid:
            return None

        prices = p.get("prices") or {}
        price = self._format_price(prices)

        m = RELEASE_RE.search(p.get("name", ""))
        release = m.group(0) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        cat_names = [c["name"] for c in p.get("categories", [])]
        category = ", ".join(cat_names)

        return Product(
            id=pid,
            name=p.get("name", ""),
            url=self.absolute(p.get("permalink", "")),
            price=price,
            release=release,
            availability=self._availability(p),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _format_price(prices: dict) -> str | None:
        raw = prices.get("price")
        if not raw:
            return None
        minor = prices.get("currency_minor_unit", 2)
        amount = int(raw) / (10**minor)
        suffix = prices.get("currency_suffix", "")
        return f"{amount:.2f}{suffix}"

    @staticmethod
    def _availability(p: dict) -> Availability:
        sa = p.get("stock_availability") or {}
        cls = sa.get("class")
        if cls == "in-stock":
            return Availability.IN_STOCK
        if cls == "available-on-backorder":
            return Availability.PREORDER
        if cls == "out-of-stock":
            slugs = {c["slug"] for c in p.get("categories", [])}
            if "precommandes" in slugs:
                return Availability.COMING_SOON
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

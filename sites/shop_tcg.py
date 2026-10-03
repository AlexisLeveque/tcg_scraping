"""Shop-TCG scraper — WooCommerce Store API (JSON, no HTML parsing).

Two Store API requests per run (one per game category, ``per_page=100``), each
returning the full catalogue in a single page. Both Pokémon and One Piece are
covered here, so ``game_hint`` is intentionally left unset — the product
``category`` string carries enough text (e.g. ``"Pokémon, ETB, Précommandes
TCG"``) for the core's game detection and the deal-type rules to work from.

The common fields (id, unescaped name and categories, permalink, price, image)
come from :func:`scraper.woocommerce.parse_common_fields`; what stays here is
the availability mapping and the release text read off the name.

The host is intermittently unstable (503 bursts, the odd non-JSON page 1). A
503 that outlives the retries raises out of ``fetch()`` — a failed run, the
debounced alarm. A non-JSON page ends that listing cleanly (lenient
``iter_products``); with ``absence_means_unavailable`` off, the products
missing from such a partial run keep their last snapshot, so nothing is
falsely marked sold out.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

# The release text ends at the first dash: em, en (the unescaped ``&#8211;``)
# or hyphen.
RELEASE_RE = re.compile(r"[Ss]ortie[^—–-]*")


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
        # The shared extractor HTML-unescapes the name and category names: the
        # Store API sends "Luffy &#038; Ace", "d&#8217;Oda", and until
        # 2026-10-03 this plugin passed them raw into Discord and history.db.
        # It also formats the price the platform way ("19,90 €", was
        # "19.90 €") — same amount, so the one-off reformat cannot alert
        # (diff.is_non_drop_price_change) nor write a history row.
        common = parse_common_fields(p, self)
        if common is None:
            return None

        m = RELEASE_RE.search(common.name)
        release = m.group(0).strip() if m else None

        return Product(
            id=common.id,
            name=common.name,
            url=common.url,
            price=common.price,
            release=release,
            availability=self._availability(p),
            image_url=common.image_url,
            category=common.category,
        )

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

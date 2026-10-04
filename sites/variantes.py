"""Variantes scraper (PrestaShop 1.7, server-rendered HTML).

One mixed category, "TCG - JCC" (Pokémon, One Piece, Magic, Riftbound, Star
Wars Unlimited…), listed at 100 products a page. The category carries no game,
so the game and the language come from the *title* and the core decides what is
tracked; this plugin yields every product the listing shows.

Availability:

- the ``out_of_stock`` flag (``Epuisé``) -> ``OUT_OF_STOCK`` (sold-out products
  stay listed), or ``COMING_SOON`` for a pre-order;
- otherwise ``PREORDER`` when the product appears in the shop's pre-order
  category (``/191-precommandes``), the only place the shop marks a pre-order —
  the TCG grid never does;
- otherwise ``IN_STOCK``.

The pre-order category is read in full (paginated like the TCG listing, since
board-game pre-orders can push a TCG one past the first page), and its products
are *yielded* too, not only used as marks: a TCG pre-order filed only there
would otherwise never be seen. Its board games are dropped by the core like the
TCG listing's other games. It is often nearly empty, so an empty or odd page
there is logged, never fatal — the TCG listing is the one that must not be.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

TCG_PATH = "/193-jcc-tcg-jeux-cartes-a-collectionner"
PREORDER_PATH = "/191-precommandes"

# The ``rel=next`` href drops ``resultsPerPage``, so page URLs are built here.
PAGE_SIZE = 100
MAX_PAGES = 8

CATEGORY = "TCG - JCC"


@register
class Variantes(BaseScraper):
    name = "variantes"
    base_url = "https://www.variantes.com"

    def fetch(self) -> Iterable[Product]:
        preorder_blocks = list(self._blocks(PREORDER_PATH, required=False))
        preorder_ids = {
            b["data-id-product"] for b in preorder_blocks if b.get("data-id-product")
        }
        seen: set[str] = set()
        for block in [*self._blocks(TCG_PATH, required=True), *preorder_blocks]:
            product = self._parse_block(block, preorder_ids)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _blocks(self, path: str, *, required: bool) -> Iterable:
        """Every product block of one category, 100 a page.

        ``required``: an empty page fails the run (the TCG listing). Otherwise
        an empty category is normal and only logged when the page carries no
        product-list markup at all.
        """
        listing = f"{self.base_url}{path}?resultsPerPage={PAGE_SIZE}"
        seen: set[str] = set()
        for page in range(1, MAX_PAGES + 1):
            soup = self.soup(self.get(f"{listing}&page={page}"))
            blocks = soup.select("article.product-miniature")
            if not blocks:
                if required:
                    raise RuntimeError(
                        f"[{self.name}] listing page {page} ({listing}) has no "
                        "product blocks; blocked, rate-limited or markup changed"
                    )
                if not soup.select_one("#js-product-list"):
                    logger.warning(
                        "[%s] %s has no product-list markup; pre-orders unread",
                        self.name, listing,
                    )
                return
            added = 0
            for block in blocks:
                pid = block.get("data-id-product")
                if pid in seen:
                    continue
                seen.add(pid)
                added += 1
                yield block
            if added == 0 or not soup.select_one("link[rel=next], a[rel=next]"):
                return
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, listing, MAX_PAGES,
        )

    def _parse_block(self, block, preorder_ids=frozenset()) -> Product | None:
        product_id = (block.get("data-id-product") or "").strip()
        title_tag = block.select_one(".product-title a")
        if not product_id or not title_tag or not title_tag.get("href"):
            return None
        name = title_tag.get_text(strip=True)
        if not name:
            return None

        price_tag = block.select_one(".price")
        price = " ".join(price_tag.get_text().split()) or None if price_tag else None

        img = block.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        sold_out = block.select_one(".product-flag.out_of_stock") is not None or any(
            f.get_text(strip=True).lower() in ("epuisé", "épuisé")
            for f in block.select(".product-flag")
        )
        preorder = product_id in preorder_ids
        if sold_out:
            availability = Availability.COMING_SOON if preorder else Availability.OUT_OF_STOCK
        elif preorder:
            availability = Availability.PREORDER
        else:
            availability = Availability.IN_STOCK

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(title_tag["href"]),
            price=price,
            availability=availability,
            image_url=image_url,
            category=CATEGORY,
        )

"""MasterYeti (WooCommerce) scraper.

Three listings are scraped per run: the site-wide ``précommandes`` catch-all
(cross-game, catches pre-orders whichever game they belong to), the Pokémon
category (capped at 2 pages, sorted newest-first, for request-budget reasons —
see ``specs/masteryeti.md``), and the One Piece TCG category (fetched in full,
it's small enough). A fresh pre-order can legitimately appear on both its game
category *and* the précommandes catch-all in the same run, so ``fetch()``
tracks ids already yielded (a local ``set()``, not module state — see
"no module-level mutable state" in ADDING_A_SITE.md) and skips re-yielding.

Not Shopify: no ``throttle_group``/``impersonate`` — plain ``requests`` is
fine, no anti-bot challenge observed (see spec gotchas #7/#8).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

IMG_URL_RE = re.compile(r"url\((.*?)\)")
PAGE_SIZE = 18
POKEMON_PAGE_CAP = 2  # deliberately capped — see specs/masteryeti.md "Request budget"

CATEGORY_LABELS = {
    "product_cat-pokemon": "Pokémon",
    "product_cat-one-piece-tcg": "One Piece TCG",
}


@register
class MasterYeti(BaseScraper):
    name = "masteryeti"
    base_url = "https://masteryeti.fr"  # bare domain — www redirects here (gotcha #1)

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()  # local to this call — dedup across the 3 listings

        def emit(products: Iterable[Product]) -> Iterable[Product]:
            for product in products:
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

        yield from emit(
            self._scrape_listing(
                f"{self.base_url}/categorie-produit/precommandes/", max_pages=None
            )
        )
        yield from emit(
            self._scrape_listing(
                f"{self.base_url}/categorie-produit/cartes-a-collectionner/pokemon/",
                max_pages=POKEMON_PAGE_CAP,
                query="?orderby=date",
            )
        )
        yield from emit(
            self._scrape_listing(
                f"{self.base_url}/categorie-produit/cartes-a-collectionner/one-piece-tcg/",
                max_pages=None,
            )
        )

    def _scrape_listing(
        self, base_url: str, *, max_pages: int | None, query: str = ""
    ) -> Iterable[Product]:
        """Paginate through ``base_url`` and yield one Product per block.

        Page 1 has no ``/page/1/`` segment (bare listing URL); page N (N>=2)
        appends ``page/N/`` *before* the query string.
        """
        page = 1
        while max_pages is None or page <= max_pages:
            url = base_url if page == 1 else f"{base_url}page/{page}/"
            html = self.get(url + query)
            soup = self.soup(html)

            blocks = soup.select("li.product")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when a short page or no "next page" link (belt-and-suspenders).
            if len(blocks) < PAGE_SIZE or not soup.select_one("a.next.page-numbers"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        btn = block.select_one("div.bottom-product a.button")
        product_id = btn.get("data-product_id") if btn else None
        if not product_id:
            return None

        link = block.select_one("a.woocommerce-LoopProduct-link")
        title = block.select_one("h2.woocommerce-loop-product__title")
        if link is None or not link.get("href") or title is None:
            return None

        li_classes = block.get("class", [])
        btn_classes = btn.get("class", [])

        price_tag = block.select_one(
            "span.price ins .woocommerce-Price-amount"
        ) or block.select_one("span.price > .woocommerce-Price-amount")
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(".wpro-pre-order-shop-page")
        release = release_tag.get_text(strip=True) if release_tag else None

        image_url = None
        thumb = block.select_one("div.thumb-product")
        if thumb and thumb.get("style"):
            m = IMG_URL_RE.search(thumb["style"])
            if m:
                image_url = m.group(1).strip("'\"")

        category = next(
            (label for cls, label in CATEGORY_LABELS.items() if cls in li_classes), ""
        )

        return Product(
            id=str(product_id),
            name=title.get_text(strip=True),
            url=self.absolute(link["href"]),
            category=category,
            price=price,
            release=release,
            availability=self._availability(li_classes, btn_classes),
            image_url=image_url,
        )

    @staticmethod
    def _availability(li_classes: list[str], btn_classes: list[str]) -> Availability:
        """Derive availability from the loop add-to-cart button + pre-order tag.

        The controlling signal is the add-to-cart button's class, not the
        native WooCommerce ``instock``/``outofstock`` token — the pre-order
        plugin and WooCommerce's own purchasability gate are independent (see
        the spec's availability-mapping table).

        - Orderable button (carries ``add_to_cart_button`` — a plain simple
          product adds ``ajax_add_to_cart`` too, a variable product swaps it
          for "Choix des options" but keeps ``add_to_cart_button``):
          ``pre-order`` tag -> PREORDER (open), else -> IN_STOCK.
        - Not-orderable button ("Lire la suite"):
          ``pre-order`` tag -> COMING_SOON (announced, not yet open —
          inferred, not directly observed live; see spec's ⚠️ note), else
          -> OUT_OF_STOCK.
        """
        is_preorder_tag = "pre-order" in li_classes
        # Key on ``add_to_cart_button`` alone, not ``ajax_add_to_cart``: an
        # in-stock *variable* product renders ``add_to_cart_button`` + "Choix
        # des options" *without* the ajax class, yet is orderable. The
        # non-purchasable "Lire la suite" button lacks ``add_to_cart_button``
        # entirely, so this still separates orderable from not-orderable.
        orderable = "add_to_cart_button" in btn_classes

        if orderable:
            return Availability.PREORDER if is_preorder_tag else Availability.IN_STOCK
        return Availability.COMING_SOON if is_preorder_tag else Availability.OUT_OF_STOCK

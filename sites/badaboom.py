"""Badaboom Jeux scraper.

Custom "Shop Application" storefront (not Shopify, not WooCommerce). Two
single-game category listings are fetched with the platform's own
``nb_per_page=100`` page-size query string, each returning its whole
catalogue in one request today (15 Pokémon / 14 One Piece products).

Pagination terminates on a short page, cross-checked against the listing's
own "Nombre de produits : N" header and bounded by MAX_PAGES. The platform
emits no rel="next" link and no next-page class, so there is nothing else to
key on.

The listing URLs are the "pretty" category pages, not the ``index.php?cPath=``
form — the latter is disallowed by robots.txt (a bare ``index.php?*`` rule),
while the pretty URL rewrites to the same listing and is not disallowed.

Each block carries no per-product category/type text, so ``Product.game`` is
set directly per listing (each listing is single-game by construction) *and*
``category`` is set to the game name — the tracking gate (``filters.is_target``)
only reads ``name``/``category``, never ``game``, and several product titles
here (the "Pokébox" line) carry no game keyword at all.

Availability is a strict binary on this platform: ``la_stock_yes`` /
``la_stock_no``. There is no distinguishable pre-order/coming-soon state
(see specs/badaboom.md) — do not invent one.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

log = logging.getLogger(__name__)

PRODUCT_ID_RE = re.compile(r"-(\d+)\.html$")

# The platform's real page-size cap (the `nb_per_page` <select> offers 25/50/100).
PAGE_SIZE = 100
# Bound the pagination loop like every other paginating scraper here
# (scraper/shopify.py, scraper/woocommerce.py, sites/destocktcg.py...): an
# endpoint that ignores or clamps `page` would otherwise re-serve page 1 forever.
MAX_PAGES = 10
# The listing header states its own size ("Nombre de produits : 15"), which is
# the only pagination signal this platform actually emits - there is no
# rel="next" link and no next-page class anywhere in the markup.
TOTAL_RE = re.compile(r"Nombre de produits\s*:\s*(\d+)")

# (listing URL, game, category label) — each listing is single-game, so game
# is set directly rather than derived from a per-item category (the blocks
# carry none). The pretty URL form keeps us off robots.txt's disallowed
# `index.php?*`; `nb_per_page=100` returns the whole catalogue in one request.
_LISTINGS = [
    (
        "https://www.badaboom-jeux.fr/"
        "jcc-cartes-pokemon-boosters-coffrets-etb-et-accessoires-officiels-xsl-471_445.html",
        Game.POKEMON,
        "Pokémon",
    ),
    (
        "https://www.badaboom-jeux.fr/"
        "jcc-one-piece-card-game-boosters-displays-decks-et-accessoires-officiels-xsl-471_469.html",
        Game.ONE_PIECE,
        "One Piece",
    ),
]


@register
class Badaboom(BaseScraper):
    name = "badaboom"
    base_url = "https://www.badaboom-jeux.fr"

    def fetch(self) -> Iterable[Product]:
        for list_url, game, category in _LISTINGS:
            yield from self._scrape_listing(list_url, game, category)

    def _scrape_listing(self, list_url: str, game: Game, category: str) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per block.

        Neither game needs more than one page today (15 / 14 products,
        `nb_per_page=100`); the loop is kept for when the catalogue grows.
        """
        seen: set[str] = set()
        total: int | None = None

        for page in range(1, MAX_PAGES + 1):
            sep = "&" if "?" in list_url else "?"
            url = f"{list_url}{sep}nb_per_page={PAGE_SIZE}"
            if page > 1:
                url += f"&page={page}"
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("div.liste_produits_produits_v16_article")
            if not blocks:
                break

            if total is None:
                count_tag = soup.select_one("div.page_liste_produits_nb_articles")
                m = TOTAL_RE.search(count_tag.get_text()) if count_tag else None
                if m:
                    total = int(m.group(1))

            for block in blocks:
                product = self._parse_block(block, game, category)
                # A clamped or ignored `page` param re-serves an earlier page, so
                # dedup on the id: that can never yield the same product twice.
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product

            # A short page is the last page. Checked before the total so a
            # single-page listing costs exactly one request.
            if len(blocks) < PAGE_SIZE:
                break
            if total is not None and len(seen) >= total:
                break
        else:
            log.warning(
                "[badaboom] hit MAX_PAGES=%d on %s - listing may be truncated",
                MAX_PAGES,
                list_url,
            )

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("a.titreproduitliste")
        if not title_tag:
            return None
        href = title_tag.get("href", "")

        product_id = block.get("data-pid")
        if not product_id:
            m = PRODUCT_ID_RE.search(href)
            product_id = m.group(1) if m else None
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("span.prix")
        price = price_tag.get_text(strip=True) if price_tag else None

        stock_div = block.select_one(".boxe_la_stock div")
        classes = stock_div.get("class", []) if stock_div else []
        if "la_stock_yes" in classes:
            availability = Availability.IN_STOCK
        elif "la_stock_no" in classes:
            availability = Availability.OUT_OF_STOCK
        else:
            availability = Availability.UNKNOWN

        img_tag = block.select_one("a.img_products img")
        image_url = (
            self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None
        )

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            game=game,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            category=category,
        )

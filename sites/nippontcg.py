"""Nippon TCG scraper.

Standalone PrestaShop 1.7 shop (o2switch, "child_warehouse"/IQIT theme). Both
listing URLs below are top-level category *parents* that between them cover the
whole catalogue in 2 requests (verified in recon: the per-game child categories
are a strict subset, and one is even missing 2 real products the parent lists
— see specs/nippontcg.md "Redundant listings dropped").

The listing pages are mixed-game (Pokémon, One Piece, Yu-Gi-Oh!, Dragon Ball,
Lorcana, Palworld side by side) with no ``game_hint`` — every title spells out
its own game, so the core's keyword/game detection on ``name`` does the
filtering. ``category`` here is the breadcrumb/type ("Coffrets & Éditions
Spéciales", "Displays Japonais", "Précommandes"), never the game.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

# "Affichage 1-115 de 115 article(s)" — the page's own total-count counter,
# used as a defensive check that a single request already returned everything.
SHOWING_RE = re.compile(r"de\s+(\d+)\s+article")

# Bound on the defensive fallback below, mirroring scraper/shopify.py's cap.
MAX_PAGES = 20

logger = logging.getLogger(__name__)


@register
class NipponTCG(BaseScraper):
    name = "nippontcg"
    base_url = "https://www.nippontcg.fr"

    # Both are top-level category *parents* (not the per-game children) — see
    # the spec's "Redundant listings dropped" for why the parent is the
    # correct, leaner and more complete choice. `resultsPerPage=300` gives
    # ~2.6x headroom over the current catalogue (115); deliberately not the
    # theme's own "show all" value (99999) — that exact value got
    # gentlemen_du_jeu blocked by its WAF.
    #
    # `q=1` is mandatory on every request carrying `page=`/`resultsPerPage=` —
    # a site-specific quirk: the bare param 404s, any non-empty `q=` fixes it.
    _list_urls = [
        "https://www.nippontcg.fr/coffrets-editions-speciales",
        "https://www.nippontcg.fr/displays-japonais",
    ]

    # Page size used on every request, fallback pages included.
    _PAGE_SIZE = 300

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            yield from self._scrape_listing(list_url)

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        html = self.get(f"{list_url}?q=1&resultsPerPage={self._PAGE_SIZE}")
        soup = self.soup(html)
        blocks = soup.select("article.js-product-miniature")
        seen_ids = set()
        for block in blocks:
            product = self._parse_block(block)
            if product is not None:
                seen_ids.add(product.id)
                yield product

        # Defensive fallback: the page's own counter says more products exist
        # than this single request returned (catalogue grew past the 300 cap).
        # Not exercised today (115/91 products, both well under 300).
        total = self._showing_total(soup)
        if total is not None and total > len(blocks):
            yield from self._paginate(list_url, start_page=2, seen_ids=seen_ids)

    def _paginate(self, list_url: str, start_page: int, seen_ids: set) -> Iterable[Product]:
        # `resultsPerPage` must be carried onto every fallback page too. Without
        # it the site falls back to its default ~12-per-page, so page 2 would
        # re-serve products 13-24 (all already seen) and covering a grown
        # catalogue would cost ~34 requests a run instead of one or two — at
        # 288 runs/day that is the difference this parameter makes. Verified
        # live that the two compose: `?q=1&resultsPerPage=36&page=2|3` on
        # /one-piece returns 36 + 36 + 13 = 85, the full catalogue, no overlap.
        # An exhausted page answers 200 with zero product blocks (verified
        # live: /one-piece pages 4 and 5 past its 3 real pages), which is what
        # ends this loop. MAX_PAGES is the belt-and-braces bound the platform
        # helpers all carry, so an endpoint that started ignoring `page=` and
        # re-served page 1 forever could not spin requests 288 times a day.
        for page in range(start_page, MAX_PAGES + 1):
            html = self.get(
                f"{list_url}?q=1&resultsPerPage={self._PAGE_SIZE}&page={page}"
            )
            soup = self.soup(html)
            blocks = soup.select("article.js-product-miniature")
            if not blocks:
                return
            for block in blocks:
                product = self._parse_block(block)
                if product is not None and product.id not in seen_ids:
                    seen_ids.add(product.id)
                    yield product
        logger.warning(
            "[%s] %s hit the %d-page cap; results may be truncated",
            self.name, list_url, MAX_PAGES,
        )

    @staticmethod
    def _showing_total(soup) -> int | None:
        showing = soup.select_one("span.showing")
        if not showing:
            return None
        m = SHOWING_RE.search(showing.get_text(strip=True))
        return int(m.group(1)) if m else None

    def _parse_block(self, block) -> Product | None:
        product_id = block.get("data-id-product")
        title_tag = block.select_one("h2.product-title a")
        if not product_id or not title_tag:
            return None

        name = title_tag.get_text(strip=True)
        href = title_tag.get("href", "")

        price_tag = block.select_one("span.product-price")
        price = price_tag.get_text(strip=True) if price_tag else None

        date_tag = block.select_one(".badge-warning.mb-3")
        release = date_tag.get_text(strip=True) if date_tag else None

        cat_tag = block.select_one(".product-category-name")
        category = cat_tag.get_text(strip=True) if cat_tag else ""

        # `src` is a lazy-load SVG placeholder — the real image lives in
        # `data-src`. A second `img.product-thumbnail-second` (hover image)
        # exists too; ignore it.
        img_tag = block.select_one("img.product-thumbnail-first")
        image_url = (
            self.absolute(img_tag["data-src"])
            if img_tag and img_tag.get("data-src")
            else None
        )

        availability = self._availability(block, price)

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(block, price: str | None) -> Availability:
        """Derive availability from the add-to-cart button.

        The `disabled` attribute is the sole orderability signal — never the
        button text alone. Product id 283 is a disabled button that still
        reads "Pré commander" (a withdrawn pre-order, badge "Ce produit n'est
        plus disponible à la vente."); it must map to OUT_OF_STOCK, not
        PREORDER.
        """
        if not price:
            return Availability.COMING_SOON
        btn = block.select_one("div.product-add-cart button")
        if btn is None:
            return Availability.UNKNOWN
        if btn.has_attr("disabled"):
            return Availability.OUT_OF_STOCK
        text = btn.get_text(strip=True)
        if "Pré commander" in text:
            return Availability.PREORDER
        if "Ajouter au panier" in text:
            return Availability.IN_STOCK
        return Availability.UNKNOWN

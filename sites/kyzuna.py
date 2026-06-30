"""Kyzuna pre-sale scraper.

Kyzuna is a Swiss TCG shop based in Orbe (Vaud) that sells Pokémon, One Piece,
Lorcana, and other trading-card products.  Three listing URLs are scraped for
full coverage:

- ``/boutique?preorder=1`` — all active pre-orders across every game.
- ``/boutique/pokemon`` — Pokémon catalogue (catches IN_STOCK transitions).
- ``/boutique/one-piece`` — One Piece catalogue (catches IN_STOCK transitions).

Prices are in Swiss Francs (CHF).  Game detection is handled by the engine from
product names; ``category`` is not available on listing pages.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

SLUG_RE = re.compile(r"/produit/([^/?#]+)")


@register
class Kyzuna(BaseScraper):
    name = "kyzuna"
    base_url = "https://kyzuna.store"

    # Pre-orders listing + per-game catalogues so that PREORDER → IN_STOCK
    # transitions are detected when a product graduates from one listing to another.
    _list_urls = [
        "https://kyzuna.store/boutique?preorder=1",
        "https://kyzuna.store/boutique/pokemon",
        "https://kyzuna.store/boutique/one-piece",
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            yield from self._scrape_listing(list_url)

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per card.

        Pagination follows the "Suiv." anchor href directly — the server does
        not return 404 for out-of-range page numbers, so only the absence of the
        next-page link is a reliable stop condition.
        """
        url: str | None = list_url
        while url:
            html = self.get(url)
            soup = self.soup(html)

            grid = soup.select_one("div.grid-cols-2")
            if not grid:
                break

            for block in grid.select(":scope > div"):
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Follow the "Suiv. »" link verbatim; never reconstruct the URL.
            next_a = soup.find("a", string=re.compile(r"Suiv"))
            url = self.absolute(next_a["href"]) if next_a else None

    def _parse_block(self, block) -> Product | None:
        """Parse a single product card ``<div>`` and return a Product.

        Returns ``None`` when no stable ``id`` can be derived (e.g. a
        non-product tile without a ``/produit/`` link).
        """
        href_tag = block.select_one('a[href*="/produit/"]')
        if not href_tag:
            return None
        href = href_tag.get("href", "")
        m = SLUG_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)

        name_tag = block.select_one("h3")
        if not name_tag:
            return None
        name = name_tag.get_text(strip=True)

        # span.font-display.font-bold.text-white is mandatory to avoid colliding
        # with the "Derniers" badge span that also carries font-bold and text-white
        # but lacks the font-display class.
        price_tag = block.select_one("span.font-display.font-bold.text-white")
        price = price_tag.get_text(strip=True) if price_tag else None

        img_tag = block.select_one('img[src*="/img/products/"]')
        image_url = img_tag["src"] if img_tag else None

        badge_div = block.select_one("div.absolute.top-2")
        badges = (
            [sp.get_text(strip=True) for sp in badge_div.select("span")]
            if badge_div
            else []
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            release=None,  # release dates only appear on individual product pages
            availability=self._availability(badges),
            image_url=image_url,
        )

    @staticmethod
    def _availability(badges: list[str]) -> Availability:
        """Map badge text list to an Availability value.

        "Rupture" (stock break) takes priority — it overrides "Précommande" when
        both appear together (pre-order sold out).
        """
        if "Rupture" in badges:
            return Availability.OUT_OF_STOCK
        if "Précommande" in badges:
            return Availability.PREORDER
        return Availability.IN_STOCK

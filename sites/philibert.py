"""Philibert scraper.

Two hardcoded parent-category listings (Pokémon, One Piece) — each is a strict
superset of its own subcategories (see ``specs/philibert.md``), so only the
parent URLs are fetched. Server-rendered PrestaShop HTML; no JSON API exists
at the listing level (only per product-detail page), so we parse the
category listing markup directly.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/(\d+)-")


@register
class Philibert(BaseScraper):
    name = "philibert"
    base_url = "https://www.philibertnet.com"

    # (category path, game, static category label) — both are parent categories,
    # confirmed supersets of their respective subcategories (see spec).
    _listings = [
        ("/fr/212-pokemon", Game.POKEMON, "Pokémon"),
        ("/fr/15860-one-piece-le-jeu-de-cartes", Game.ONE_PIECE, "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game, category in self._listings:
            yield from self._scrape_listing(path, game, category)

    def _scrape_listing(self, path: str, game: Game, category: str) -> Iterable[Product]:
        """Paginate through ``path`` (fixed 48/page) and yield one Product per block.

        Stops as soon as the current page is the last one, rather than fetching
        one extra page to confirm an empty result — this keeps the run at the
        budgeted 4 requests (3 Pokémon pages + 1 One Piece page) instead of 6.
        The paginator's own "next" link carries ``aria-disabled="true"`` on the
        last page (absent otherwise); the empty-blocks check is kept as a
        safety net in case that markup ever changes.
        """
        page = 1
        while True:
            html = self.get(f"{self.base_url}{path}?p={page}")
            soup = self.soup(html)

            blocks = soup.select("div.product-card")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product

            next_link = soup.select_one("a.paginator-item__next")
            if not next_link or next_link.get("aria-disabled") == "true":
                break
            page += 1

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("p.product-card__content-title a.product-card__title")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        product_id = block.get("data-pid") or self._extract_id(href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("p.product-card__price")
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(
            ".badge.bg-badge-comingsoon.badge-bottom .badge-label, "
            ".badge.bg-badge-preorder.badge-bottom .badge-label"
        )
        release = release_tag.get_text(strip=True) if release_tag else None

        img_tag = block.select_one(".product-card__thumbs img.product-card__thumb")
        image_url = self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=price,
            release=release,
            availability=self._availability(block),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(href: str) -> str | None:
        m = PRODUCT_ID_RE.search(href)
        return m.group(1) if m else None

    @staticmethod
    def _availability(block) -> Availability:
        """Derive availability from the badge, stock-label, and add-to-cart button.

        Sale/discount badges (``bg-badge-sale``, ``bg-badge-redprice``) share
        the same *position* classes as availability badges — always match the
        specific ``bg-badge-comingsoon``/``bg-badge-preorder`` class, never
        position alone, or a discounted in-stock item gets misread.

        A visible price is **not** a reliable in-stock signal: Philibert renders
        the add-to-cart control (``<a data-action="add">``) server-side only for
        orderable items, replacing it with a plain "see product page" link when
        the item is out of stock — the price stays on the card either way. So an
        item with a price but no add-to-cart button is out of stock, not in
        stock (e.g. marketplace "Vendu par Philibert" items that have sold out).
        Conversely the add-to-cart button means it is buyable now, even if the
        listing card happens not to render a price.
        """
        if block.select_one(".badge.bg-badge-comingsoon"):
            return Availability.COMING_SOON
        if block.select_one(".badge.bg-badge-preorder"):
            return Availability.PREORDER
        if block.select_one(".stock-label.out-of-stock"):
            return Availability.OUT_OF_STOCK
        if block.select_one("a[data-action='add']"):
            return Availability.IN_STOCK
        if block.select_one("p.product-card__price"):
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

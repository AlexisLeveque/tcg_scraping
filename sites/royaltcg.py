"""RoyalTCG scraper (Wix Stores "product gallery" widget, SSR'd — no JS needed).

Two category listings cover the whole catalogue: ``/onepiece`` and ``/pokemon``. Other
category pages (``/displays``, ``/starters``, ``/collector``) are verified strict
subsets of ``/onepiece`` and are deliberately NOT scraped (see specs/royaltcg.md).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PREORDER_WORD_RE = re.compile(r"pr[ée]commande|pre-?order", re.IGNORECASE)


@register
class RoyalTcg(BaseScraper):
    name = "royaltcg"
    base_url = "https://www.royaltcg.shop"

    # (listing path, game, category label) — the minimal covering set; do NOT
    # also scrape /displays, /starters, /collector: verified subsets of /onepiece.
    _listings = [
        ("/onepiece", Game.ONE_PIECE, "One Piece"),
        ("/pokemon", Game.POKEMON, "Pokémon"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game, category in self._listings:
            yield from self._scrape_listing(path, game, category)

    def _scrape_listing(self, path: str, game: Game, category: str) -> Iterable[Product]:
        page = 1
        while True:
            suffix = "" if page == 1 else f"?page={page}"
            html = self.get(f"{self.base_url}{path}{suffix}")
            soup = self.soup(html)
            blocks = soup.select('[data-hook="product-item-root"]')
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product
            # The SEO pagination link isn't reliably "next-only": on the last
            # page it can still be present but pointing *backward* (e.g. to
            # the bare listing URL with no ?page=, or the current page).
            # Only follow it if it actually targets a higher page number.
            link = soup.select_one('[data-hook="product-list-pagination-link-seo-link"]')
            if not self._is_forward_link(link, page):
                break
            page += 1

    @staticmethod
    def _is_forward_link(link, current_page: int) -> bool:
        if link is None:
            return False
        href = link.get("href") or ""
        m = re.search(r"[?&]page=(\d+)", href)
        target_page = int(m.group(1)) if m else 1
        return target_page > current_page

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        slug = block.get("data-slug")
        link = block.select_one('a[data-hook="product-item-container"]')
        if not slug or not link:
            return None
        name_tag = block.select_one('[data-hook="product-item-name"]')
        name = name_tag.get_text(strip=True) if name_tag else ""
        if not name:
            return None
        price_tag = block.select_one('[data-hook="product-item-price-to-pay"]')
        price = price_tag.get_text(strip=True) if price_tag else None
        img = block.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        btn = block.select_one('[data-hook="product-item-add-to-cart-button"]')
        availability = self._availability(btn, name)

        return Product(
            id=slug,
            name=name,
            url=self.absolute(link["href"]),
            game=game,
            category=category,
            price=price,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(btn, name: str) -> Availability:
        if btn is None:
            return Availability.UNKNOWN
        disabled = (btn.get("aria-disabled") or "").lower() == "true"
        label = (btn.get("aria-label") or "").strip()
        if disabled:
            if "précommande" in label.lower() or "precommande" in label.lower():
                return Availability.COMING_SOON
            if "rupture" in label.lower():
                return Availability.OUT_OF_STOCK
            return Availability.UNKNOWN
        # Enabled → orderable now. The site doesn't structurally separate a
        # just-opened pre-order from genuine stock (identical enabled button), so
        # the only signal is the name — the category is our own per-listing label
        # ("One Piece"/"Pokémon") and never carries pre-order wording.
        if PREORDER_WORD_RE.search(name):
            return Availability.PREORDER
        return Availability.IN_STOCK

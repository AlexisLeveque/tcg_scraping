"""Sortilèges scraper (Odoo eCommerce, server-rendered).

Two requests per run: the store maintains one dedicated category per game under
its "Cartes" hub (Pokémon = 417, One Piece = 421), and Odoo's grid page size is
overridable via ``?ppg=`` — using ``?ppg=500`` (well above the current catalogue
sizes) collapses each game's listing to a single page. A "follow the pager"
fallback is kept for robustness in case the catalogue ever grows past 500 or
``ppg`` gets capped server-side.

Availability: the store's out-of-stock ribbon (``span.o_ribbon``) is present in
the markup but has been ``d-none`` (hidden, empty text) on every product checked
at recon time, and the product detail pages carry no server-rendered stock text
either (Odoo fills those in client-side). The one per-product signal the listing
does give is the quick add-to-cart link ``a.a-submit``: Odoo renders it from
``product.template._website_show_quick_add()``, which ``website_sale_stock``
makes False when the item is out of stock and out-of-stock ordering is off — so
its *absence* on an otherwise published, priced product is this store's only
out-of-stock marker (2 of the 6 catalogue products lacked it at recon time). The
surrounding ``div.o_wsale_product_btn`` wrapper is **not** a substitute: it holds
the hidden ids and is present on every block.

There is no live pre-order example on this store to validate a
COMING_SOON -> PREORDER split against, so the mapping still reads the ribbon and
the name for the (currently unseen) rupture/precommande wording in order to
degrade safely if the store ever populates one. See specs/sortileges.md
("Availability mapping") for the full rationale and the note to re-check this
the day a real pre-order appears here.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)(?:\?|$)")

# Odoo's grid page size, overridable via ?ppg= — set well above the current
# catalogue so each game's listing fits on a single request.
PAGE_SIZE = 500

_OUT_OF_STOCK_WORDS = ("rupture", "epuise", "indisponible")
_PREORDER_WORDS = ("precommande", "preorder")


def _fold(text: str) -> str:
    """Lowercase + strip accents, so "épuisé"/"précommande" match ASCII rules."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(c for c in normalized if not unicodedata.combining(c)).lower()


@register
class Sortileges(BaseScraper):
    name = "sortileges"
    base_url = "https://www.sortileges.fr"

    _listings = [
        (f"/shop/category/cartes-pokemon-417?ppg={PAGE_SIZE}", Game.POKEMON),
        (f"/shop/category/cartes-one-piece-421?ppg={PAGE_SIZE}", Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game in self._listings:
            yield from self._scrape_listing(self.absolute(path), game)

    def _scrape_listing(self, list_url: str, game: Game) -> Iterable[Product]:
        url = list_url
        while url:
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("div.oe_product")
            for block in blocks:
                product = self._parse_block(block, game)
                if product is not None:
                    yield product

            url = self._next_page_url(soup)

    def _next_page_url(self, soup) -> str | None:
        """URL of the pager's "Suivant" link, or None on the last page.

        Only exercised if ``ppg=500`` is ever exceeded or capped. Odoo puts the
        ``title="Suivant"`` on the icon *span* inside the anchor, and renders the
        control on the last page as a disabled anchor with no href — hence the
        ``:not(.disabled)`` scope and the ``.get("href")`` guard. Pager hrefs
        carry no query string, so ``ppg`` is re-appended to keep following pages
        as lean as the first.
        """
        next_link = soup.select_one(
            'ul.pagination li.page-item:not(.disabled) a:has(span[title="Suivant"])'
        )
        href = next_link.get("href") if next_link else None
        if not href:
            return None
        separator = "&" if "?" in href else "?"
        return self.absolute(f"{href}{separator}ppg={PAGE_SIZE}")

    def _parse_block(self, block, game: Game) -> Product | None:
        a = block.select_one("h6.o_wsale_products_item_title a")
        if not a:
            return None
        href = a.get("href", "")

        # Prefer the explicit product_template_id hidden input (stable across
        # variant changes); fall back to the URL-slug's trailing numeric id.
        id_input = block.select_one('input[name="product_template_id"]')
        product_id = id_input.get("value") if id_input else None
        if not product_id:
            m = PRODUCT_ID_RE.search(href.split("?")[0])
            product_id = m.group(1) if m else None
        if not product_id:
            return None

        name = a.get_text(strip=True)

        # Prefer the span Odoo tags as the *current* price, so a future
        # discounted item can't report its struck-through base price instead.
        price_el = block.select_one(
            'div.product_price span[data-oe-expression*="price_reduce"]'
        ) or block.select_one("div.product_price span.h6")
        price = price_el.get_text(" ", strip=True) if price_el else None

        img = block.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            # The listing URL already scopes the game; setting it explicitly
            # stops a crossover name from being re-derived into the wrong one.
            game=game,
            category="Pokémon" if game == Game.POKEMON else "One Piece",
            price=price,
            availability=self._availability(block, name, price),
            image_url=image_url,
        )

    @staticmethod
    def _availability(block, name: str, price: str | None) -> Availability:
        ribbon = block.select_one("span.o_ribbon")
        ribbon_text = _fold(ribbon.get_text(strip=True)) if ribbon else ""
        if any(w in ribbon_text for w in _OUT_OF_STOCK_WORDS):
            return Availability.OUT_OF_STOCK
        if any(w in ribbon_text for w in _PREORDER_WORDS):
            return Availability.PREORDER

        if "precommande" in _fold(name):
            return Availability.PREORDER

        if not price:
            return Availability.COMING_SOON

        # The quick add-to-cart link is the store's only per-product stock
        # signal (see module docstring): priced but not addable to the cart
        # means out of stock. Deliberately not falling back to the
        # o_wsale_product_btn wrapper, which every block carries.
        if block.select_one("a.a-submit") is None:
            return Availability.OUT_OF_STOCK
        return Availability.IN_STOCK

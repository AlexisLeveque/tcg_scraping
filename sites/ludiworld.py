"""Ludiworld pre-sale scraper.

Ludiworld is a French multi-category hobby shop (Bordeaux / Aix-en-Provence / online)
running on PhenixSuite (a PrestaShop derivative).  Pokémon TCG and One Piece TCG
products are sold alongside board games, miniatures, Gunpla, and collectibles.

Three pools of listing URLs are scraped for full coverage:

- ``/nouveaux-produits?n=120`` — the rolling window of recently-added items,
  paginated.  Contains a mix of all categories; the engine's keyword filter keeps
  only Pokémon / One Piece products.
- Pokémon sealed-product sub-categories (boosters, coffrets, pokébox, starters) —
  hardcoded, stable URLs that cover the full in-stock / pre-order catalogue.
- One Piece sub-categories — starters and coffrets are hardcoded; series pages
  (OP-xx) are discovered dynamically from the One Piece parent category so that
  newly created series pages are picked up automatically.

Availability is read from the CSS class on ``span.availability span`` (not the
text, which varies).  The full availability text (which often embeds a shipping or
release date) is stored in the ``release`` field for the change-detection layer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

# Regex to extract the numeric product id from a product page URL.
# Example: "/coffrets/69889-vf-coffret-premium-mega-amphinobi-ex.html" → "69889"
PRODUCT_ID_RE = re.compile(r"/(\d+)-[^/]+\.html")

# Pokémon sealed-product sub-categories (stable; curated by hand from site nav).
POKEMON_URLS: list[str] = [
    "https://www.ludiworld.com/244-boosters-et-boites-de-boosters",
    "https://www.ludiworld.com/247-coffrets-collectors-packs-de-boosters",
    "https://www.ludiworld.com/243-pokebox",
    "https://www.ludiworld.com/245-starters-decks-",
]

# One Piece parent category — series URLs are discovered from this page at runtime.
ONE_PIECE_BASE = "https://www.ludiworld.com/873-one-piece-card-game"

# One Piece static sub-categories (starters and special packs are not series pages
# and do not match the series-URL pattern, so they are listed explicitly).
ONE_PIECE_STATIC: list[str] = [
    "https://www.ludiworld.com/900-starters-one-piece-tcg",
    "https://www.ludiworld.com/902-coffrets-packs-speciaux-one-piece-tcg",
]

# New-products listing (paginated).  ``n=120`` requests the maximum page size.
NEW_PRODUCTS_URL = "https://www.ludiworld.com/nouveaux-produits?n=120"

# Map CSS class on ``span.availability span`` → Availability enum value.
AVAIL_MAP: dict[str, Availability] = {
    "label-success": Availability.IN_STOCK,
    "label-warning": Availability.PREORDER,
    "label-danger": Availability.OUT_OF_STOCK,
}


@register
class Ludiworld(BaseScraper):
    name = "ludiworld"
    base_url = "https://www.ludiworld.com"

    def fetch(self) -> Iterable[Product]:
        # 1. New-products listing — rolling window, paginated.
        yield from self._scrape_listing(NEW_PRODUCTS_URL)

        # 2. Pokémon sealed-product sub-categories.
        for url in POKEMON_URLS:
            yield from self._scrape_listing(url)

        # 3. One Piece: dynamically discovered series pages + static sub-categories.
        for url in self._discover_one_piece_series() + ONE_PIECE_STATIC:
            yield from self._scrape_listing(url)

    def _discover_one_piece_series(self) -> list[str]:
        """Fetch the One Piece parent category and return sub-category series URLs.

        Series pages follow the slug pattern ``/\\d+-serie-op\\d+`` (e.g.
        ``/874-serie-op01-romance-dawn``).  Discovering them at runtime means newly
        created series categories (OP-15, OP-16, …) are picked up automatically
        without requiring a code change.

        Each series tile links to the same page twice (image link + title link),
        so the raw selection contains every URL 2×.  Dedupe (order-preserving) so
        each series page is fetched exactly once per run — this scraper runs every
        ~5 min, so a duplicate fetch is paid hundreds of times a day for nothing.
        """
        html = self.get(ONE_PIECE_BASE)
        soup = self.soup(html)
        urls = [
            self.absolute(a["href"])
            for a in soup.select("div#center_column a[href]")
            if re.search(r"/\d+-serie-op\d+", a.get("href", ""))
        ]
        return list(dict.fromkeys(urls))

    def _scrape_listing(self, base_url: str) -> Iterable[Product]:
        """Paginate through ``base_url`` and yield one Product per block.

        Pagination uses the ``p`` query parameter.  The stop condition is the
        absence of a child ``<a>`` inside ``li#pagination_next`` — the element is
        always rendered, but its ``<a>`` child is omitted on the last page.
        """
        page = 1
        while True:
            # Construct the page URL: append ``&p=N`` when the base already has a
            # query string (e.g. nouveaux-produits?n=120), or ``?p=N`` otherwise.
            if page == 1:
                url = base_url
            elif "?" in base_url:
                url = f"{base_url}&p={page}"
            else:
                url = f"{base_url}?p={page}"

            html = self.get(url)
            soup = self.soup(html)

            blocks = [
                b for b in soup.select("li.ajax_block_product")
                if "display-title" not in b.get("class", [])
            ]
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link.
            if not soup.select_one("#pagination_next a"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        """Parse a single ``li.ajax_block_product`` and return a Product.

        Returns ``None`` when no stable ``id`` can be derived from the product
        href — e.g. divider tiles that lack a proper product URL.
        """
        name_tag = block.select_one("a.product-name")
        if not name_tag:
            return None

        href = name_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            # No numeric id extractable from the URL — skip this block.
            return None
        product_id = m.group(1)

        # The ``title`` attribute carries the full name; ``.get_text()`` is
        # CSS-truncated and may end with "…".
        name = name_tag.get("title", "") or name_tag.get_text(strip=True)

        price_tag = block.select_one("div.content_price span.price")
        price = price_tag.get_text(strip=True) if price_tag else None

        avail_span = block.select_one("span.availability span")
        avail_cls = (avail_span.get("class") or [None])[0] if avail_span else None
        availability = AVAIL_MAP.get(avail_cls, Availability.UNKNOWN)

        # The availability text often embeds a shipping / release date
        # (e.g. "En stock. Expéditions et retraits boutiques pour le 03 juillet.").
        # Store the full string in ``release`` so the change-detection layer can
        # track date shifts over time.
        avail_text = avail_span.get_text(strip=True) if avail_span else ""
        release = avail_text or None

        img_tag = block.select_one("div.product-image-container img")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

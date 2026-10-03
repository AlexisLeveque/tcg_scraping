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
- One Piece sub-categories — starters, coffrets and the Extra/Premium booster
  shelf are hardcoded; series pages (OP-xx) are discovered dynamically from the
  One Piece parent category so that newly created series pages are picked up
  automatically.

Availability is read from the CSS class on ``span.availability span`` (not the
text, which varies).  The full availability text (which often embeds a shipping or
release date) is stored in the ``release`` field for the change-detection layer.

Accessories, figurines, tournament entries, single-card lots and board games are
dropped here, by the product's **default category** — the first path segment of
its URL (``/accessoires-pokemon/70891-….html``), matched as a whole segment against
:data:`EXCLUDED_CATEGORY_SLUGS`. Their titles name the game like any booster, so
the core cannot tell them apart; the shop's own shelf can.

``absence_means_unavailable`` is deliberately **not** set (checked live
2026-10-03). The shop lists sold-out products ("Rupture de stock", ~19 per run);
what disappears is either a product rolling out of the ``nouveaux-produits``
window (most of the "ghosts" in state: sleeves, figurines, events) or a product
the shop has *withdrawn* — its page then redirects to its category, or to
``/837-vieux-produit-attente-de-suppression`` (404). Neither is "hidden because
sold out", and with a rolling window in the mix, absence would mark products
that are still for sale as sold out.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from urllib.parse import urlparse

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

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

# One Piece static sub-categories (starters, special packs and the Extra /
# Premium booster shelf are not series pages and do not match the series-URL
# pattern, so they are listed explicitly). 973 was missing until 2026-10-03: it
# held an in-stock EB-03 booster no other listing showed.
# Not listed on purpose: /1157-anciennes-series-one-piece (44 single-card lots
# and playsets on 2026-10-03, no sealed product) and the single-card shelf.
ONE_PIECE_STATIC: list[str] = [
    "https://www.ludiworld.com/900-starters-one-piece-tcg",
    "https://www.ludiworld.com/902-coffrets-packs-speciaux-one-piece-tcg",
    "https://www.ludiworld.com/973-boosters-speciaux-extra-premium-memorial",
]

# A series page's slug: "1018-serie-op09", "1069-serie-op012", and — the one the
# first pattern missed — "1092-serie-op-13". Matched against the whole last path
# segment, so "serie-op" inside a longer slug cannot pass.
SERIES_SLUG_RE = re.compile(r"\d+-serie-op-?\d+(?:-[a-z0-9-]+)?")

# Default categories (first URL path segment) of products that are not sealed
# TCG product: accessories and accessory brands, figurines / mystery minis /
# merchandise, tournament entries, single-card lots, board games. Whole-segment
# match only.
EXCLUDED_CATEGORY_SLUGS = frozenset(
    {
        "accessoires-one-piece-tcg",
        "accessoires-pokemon",
        "boitiers-et-accessoires-de-presentation",
        "cartes-a-l-unite-one-piece-tcg",
        "figurines-jouets",
        "gachapon-mystery-minis-etc",
        "jeux-disponibles-sur-commande-fournisseur",
        "portes-clefs-pins-mugs-stickers-t-shirts",
        "sacoches-et-malettes",
        "top-loader",
        "tournois",
        "tous-nos-jeux-en-stock",
        "tout-nos-jeux-en-stock",  # the shop spells it both ways
        "ultimate-guard",
        "ultra-pro",
    }
)

# Safety cap per listing (the largest, nouveaux-produits, is ~3 pages).
MAX_PAGES = 10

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
        # 2. Pokémon sealed-product sub-categories.
        # 3. One Piece: dynamically discovered series pages + static sub-categories.
        urls = (
            [NEW_PRODUCTS_URL]
            + POKEMON_URLS
            + self._discover_one_piece_series()
            + ONE_PIECE_STATIC
        )
        for url in urls:
            for product in self._scrape_listing(url):
                if not self._is_excluded(product.url):
                    yield product

    @staticmethod
    def _is_excluded(url: str) -> bool:
        """True when the product's default category is not sealed TCG product."""
        segments = [s for s in urlparse(url).path.split("/") if s]
        return len(segments) >= 2 and segments[0] in EXCLUDED_CATEGORY_SLUGS

    @staticmethod
    def _is_series_url(href: str) -> bool:
        """True for a One Piece series category link (whole last path segment)."""
        segments = [s for s in urlparse(href).path.split("/") if s]
        return bool(segments) and SERIES_SLUG_RE.fullmatch(segments[-1]) is not None

    def _discover_one_piece_series(self) -> list[str]:
        """Fetch the One Piece parent category and return sub-category series URLs.

        Series pages follow the slug pattern :data:`SERIES_SLUG_RE` (e.g.
        ``/874-serie-op01-romance-dawn``, ``/1092-serie-op-13``).  Discovering
        them at runtime means newly created series categories (OP-15, OP-16, …)
        are picked up automatically without requiring a code change.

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
            if self._is_series_url(a.get("href", ""))
        ]
        return list(dict.fromkeys(urls))

    def _scrape_listing(self, base_url: str) -> Iterable[Product]:
        """Paginate through ``base_url`` and yield one Product per block.

        Pagination uses the ``p`` query parameter.  The stop condition is the
        absence of a child ``<a>`` inside ``li#pagination_next`` — the element is
        always rendered, but its ``<a>`` child is omitted on the last page.
        Bounded by :data:`MAX_PAGES`.
        """
        for page in range(1, MAX_PAGES + 1):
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
                return

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link.
            if not soup.select_one("#pagination_next a"):
                return
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, base_url, MAX_PAGES,
        )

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

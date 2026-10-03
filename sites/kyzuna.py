"""Kyzuna pre-sale scraper.

Kyzuna is a Swiss TCG shop based in Orbe (Vaud) that sells Pokémon, One Piece,
Lorcana, and other trading-card products.  Three listing URLs are scraped for
full coverage:

- ``/boutique?preorder=1`` — all active pre-orders across every game.
- ``/boutique/pokemon`` — Pokémon catalogue (catches IN_STOCK transitions).
- ``/boutique/one-piece`` — One Piece catalogue (catches IN_STOCK transitions).

Prices are in Swiss Francs (CHF).  ``category`` is not available on listing
pages, so it carries the **game of the listing** instead: ``"Pokémon"`` /
``"One Piece"`` for the two per-game catalogues, empty for the mixed-game
pre-order listing (whose titles are left to the engine's name detection).
Since ~2026-10-01 the shop titles its products without the game ("ETB - Chaos
Ascendant FR", "ME05 Nuit Noire - Bundle", "Display - OP-17"), so name
detection alone dropped 14 sealed products (audit 2026-10-03). The per-game
catalogues come last, so their game-carrying copy is the one the runner keeps.

Sold-out products stay listed with a "Rupture" badge (9 of the 20 Pokémon
cards on 2026-10-03), so absence is *not* the sell-out signal and
``absence_means_unavailable`` stays off: the ~100 products last seen on
2026-10-01 were deleted from the shop, not hidden.

Sleeves, magazines, single promo cards, DON!! cards and Ichiban Kuji lottery
tickets share the per-game catalogues with sealed product; :func:`is_excluded`
drops them on whole title tokens.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

SLUG_RE = re.compile(r"/produit/([^/?#]+)")

#: Bounds each listing walk; the largest listing is one page (24/page) today.
MAX_PAGES = 10

logger = logging.getLogger(__name__)

# Classes the core cannot tell from sealed product, matched on the
# accent-stripped, lowercased title as whole tokens.
_EXCLUDED_RE = re.compile(
    r"\bsleeves?\b|\bproteges?[- ]cartes?\b|\bmagazine\b"
    r"|\bcartes?\s+promo(?:tionnelles?)?\b|\bpromo(?:tional)?\s+card\b"
    r"|\bp-\d{3}\b"            # a One Piece promo card number ("P-159")
    # A DON!! card leads its title, after any bracketed tag the shop prefixes
    # ("[Précommande] DON!! Card …"); anchored so a sealed set that merely
    # names DON!! cards further on is kept.
    r"|\bichiban\s+kuji\b|^(?:\[[^\]]*\]\s*)*don!!"
)


def is_excluded(name: str) -> bool:
    """True for an accessory, magazine, single promo card or lottery ticket."""
    return bool(_EXCLUDED_RE.search(normalize(name)))


@register
class Kyzuna(BaseScraper):
    name = "kyzuna"
    base_url = "https://kyzuna.store"

    # Pre-orders listing + per-game catalogues so that PREORDER → IN_STOCK
    # transitions are detected when a product graduates from one listing to another.
    # ``(game label for category, url)`` — the pre-order listing mixes games.
    _list_urls = [
        ("", "https://kyzuna.store/boutique?preorder=1"),
        ("Pokémon", "https://kyzuna.store/boutique/pokemon"),
        ("One Piece", "https://kyzuna.store/boutique/one-piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for category, list_url in self._list_urls:
            for product in self._scrape_listing(list_url):
                if is_excluded(product.name):
                    continue
                product.category = category
                yield product

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per card.

        Pagination follows the "Suiv." anchor href directly — the server does
        not return 404 for out-of-range page numbers, so only the absence of the
        next-page link is a reliable stop condition.
        """
        url: str | None = list_url
        for _ in range(MAX_PAGES):
            if not url:
                return
            html = self.get(url)
            soup = self.soup(html)

            grid = soup.select_one("div.grid-cols-2")
            if not grid:
                return

            for block in grid.select(":scope > div"):
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Follow the "Suiv. »" link verbatim; never reconstruct the URL.
            next_a = soup.find("a", string=re.compile(r"Suiv"))
            url = self.absolute(next_a["href"]) if next_a else None
        if url:
            logger.warning(
                "[%s] %s hit the %d-page cap; results may be truncated",
                self.name, list_url, MAX_PAGES,
            )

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

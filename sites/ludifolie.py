"""Ludifolie scraper (PrestaShop, server-rendered HTML).

One listing, the shop's whole Pokémon category (it stocks no One Piece), asked
for 100 a page. Oversized page sizes are what got gentlemen_du_jeu (99999) and
blazingtail (300) blocked, so the ordinary value is kept on purpose. The page is
followed through ``link[rel=next]`` until there is none, or a page adds no new
id (logged — or raised while the size is being forced, since that means it was
dropped mid-listing and the rest is unread). Sold-out products stay listed with their price, so absence is not a
signal.

The page size is only *asked* for. Since 2026-11-30 the shop answers page 1's
``?resultsPerPage=100`` with a 302 to the bare category (24 a page) while still
honouring it on ``?page=2``; forcing 100 onto that next link skipped products
25–100 and landed past the end of the 80-product catalogue ("Aucun produit
disponible"), failing every run. So the size is forced onto the next link only
while the shop keeps it: a page that has a next link but fewer than
``PAGE_SIZE`` tiles proves it was dropped, and from then on the shop's own links
are followed as given (4 requests for 80 products instead of 1; back to 1 by
itself if the shop stops redirecting).

Only tiles inside the product list (``#js-product-list``) are read, so a
best-sellers or cross-sell module elsewhere on the page cannot leak another
game's product into this Pokémon-only listing. The price is
``.product-miniature__price`` — the price paid; a discount shows the base price
separately in ``__regular-price``.

Availability is the modifier class on ``p.product-miniature__stock``
(``ludi-availability--preorder`` / ``in_stock`` / ``last_remaining_items`` /
``unavailable``), falling back to the label text ("Précommande", "En stock",
"Rupture de stock") should the theme rename the classes. A pre-order may carry ``.product-miniature__stock-date``
("Disponible le 30/10/2026"), which becomes ``release``.

Several titles omit the game ("Booster EB11 Origine Perdue", "Toploader ..."), so
``category`` is "Pokémon" and ``game_hint`` backs it up: the listing is
Pokémon-only, and the runner's detect_game stays free to read the title.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PAGE_SIZE = 100
LISTING = f"/59-cartes-pokemon?resultsPerPage={PAGE_SIZE}"
CATEGORY = "Pokémon"

# 1 page at 100, 4 at the shop's default 24 (80 products, 2026-12); a runaway
# guard, not a target.
MAX_PAGES = 15

_AVAILABILITY = {
    "ludi-availability--preorder": Availability.PREORDER,
    "ludi-availability--in_stock": Availability.IN_STOCK,
    "ludi-availability--last_remaining_items": Availability.IN_STOCK,
    "ludi-availability--unavailable": Availability.OUT_OF_STOCK,
}

_LABELS = {
    "précommande": Availability.PREORDER,
    "en stock": Availability.IN_STOCK,
    "derniers articles": Availability.IN_STOCK,
    "rupture de stock": Availability.OUT_OF_STOCK,
}

_RELEASE_PREFIX_RE = re.compile(r"^\s*Disponible\s+le\s+", re.I)


@register
class Ludifolie(BaseScraper):
    name = "ludifolie"
    base_url = "https://www.ludifolie.com"
    game_hint = Game.POKEMON

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        url = self.absolute(LISTING)
        force_page_size = True
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            scope = soup.select_one("#js-product-list") or soup
            blocks = scope.select("article.js-product-miniature[data-id-product]")
            if not blocks:
                raise RuntimeError(
                    f"ludifolie: no products on {url}; "
                    "listing URL or markup is probably stale"
                )
            fresh = 0
            for block in blocks:
                product = self._parse_block(block)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                fresh += 1
                yield product
            if fresh == 0:
                if force_page_size:
                    # Page 1 was served at PAGE_SIZE, yet this page repeats it:
                    # the shop dropped the size *here* (e.g. redirected page 2
                    # to 24 a page), so everything past page 1 is unread.
                    # Returning would pass a partial catalogue off as healthy.
                    raise RuntimeError(
                        f"ludifolie: {url} repeats already-read products at "
                        f"{PAGE_SIZE} a page; the page size was dropped mid-listing"
                    )
                logger.warning(
                    "[%s] %s added no new product; stopping (the shop's own next "
                    "link loops back)", self.name, url,
                )
                return
            nxt = soup.select_one("link[rel=next]")
            if nxt is None or not nxt.get("href"):
                return
            # A short page that still has a next link was not served at
            # PAGE_SIZE (the shop redirected the size away): only its own links
            # walk it consistently, so stop forcing the size for good.
            if len(blocks) < PAGE_SIZE:
                force_page_size = False
            # Fragment dropped either way (never sent; keeps logged URLs alike).
            href = urlunsplit(urlsplit(self.absolute(nxt["href"]))._replace(fragment=""))
            # When the size *was* honoured, the shop's rel=next still drops it,
            # which would resume at 24 a page and re-read page 1's tail.
            url = _with_page_size(href) if force_page_size else href
        logger.warning(
            "[%s] hit the %d-page cap on %s; listing may be truncated",
            self.name, MAX_PAGES, self.absolute(LISTING),
        )

    def _parse_block(self, block) -> Product | None:
        product_id = block.get("data-id-product")
        title = block.select_one("a.product-miniature__title")
        if not product_id or title is None or not title.get("href"):
            return None
        name = " ".join(title.get_text(" ").split())
        if not name:
            return None

        price_tag = block.select_one(".product-miniature__price")
        price = " ".join(price_tag.get_text().split()) if price_tag else ""

        stock = block.select_one("p.product-miniature__stock")
        classes = stock.get("class", []) if stock else []
        availability = next(
            (a for c, a in _AVAILABILITY.items() if c in classes), None
        )
        if availability is None:
            label = block.select_one(".product-miniature__stock-label")
            text = " ".join(label.get_text().split()).lower() if label else ""
            availability = _LABELS.get(text, Availability.UNKNOWN)

        date_tag = block.select_one(".product-miniature__stock-date")
        release = None
        if date_tag:
            release = _RELEASE_PREFIX_RE.sub("", " ".join(date_tag.get_text().split())) or None

        img = block.select_one("img.product-miniature__image")
        image = (img.get("data-full-size-image-url") or img.get("src")) if img else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(title["href"]),
            price=price or None,
            release=release,
            availability=availability,
            image_url=self.absolute(image) if image else None,
            category=CATEGORY,
        )


def _with_page_size(url: str) -> str:
    """``url`` with ``resultsPerPage`` set (fragment dropped — never sent anyway)."""
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["resultsPerPage"] = str(PAGE_SIZE)
    return urlunsplit(parts._replace(query=urlencode(query), fragment=""))

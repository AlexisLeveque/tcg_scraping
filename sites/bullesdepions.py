"""Bulles de Pions scraper.

A small independent bookstore ("Bulles de Pions", Saint-Julien-en-Genevois) that
sells TCG products through its book distributor's catalogue feed. Two dedicated
category pages cover the whole catalogue for our two games — no pre-order-specific
listing exists on this platform, so both listings are scraped for full coverage
and restock detection relies on the availability mapping below rather than on a
separate pre-order feed.

The orderability signal used is the presence of an active
``<form name="add_to_cart">`` (vs. a disabled ``<div class="btn btn-default
disabled">``) — more literal than the coloured status text, which is kept only as
redundant confirmation. Sold-out items stay visible as "Non commandable" (not
hidden), so ``absence_means_unavailable`` must NOT be set here: absence is not the
signal on this site, a flipping availability is.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

log = logging.getLogger(__name__)

PRODUCT_ID_RE = re.compile(r"/product/show/([^/]+)/")

# Both catalogues fit on page 1 today (20 Pokémon / 24 One Piece); the loop is
# kept for when they grow. Bounded, like every other paginated scraper here: an
# unbounded `while True` whose only exit is an empty page never terminates if the
# paginator clamps an out-of-range page to the last one, and a hung fetch() holds
# the cron flock and silently stops the whole fleet.
MAX_PAGES = 10


@register
class BullesDePions(BaseScraper):
    name = "bullesdepions"
    base_url = "https://www.bullesdepions.fr"

    # (listing path, category label) — each listing is already scoped to one game.
    _listings = [
        ("/menu/tcg-pokemon/67", "TCG - Pokémon"),
        ("/menu/tcg-one-piece/146", "TCG - One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, category in self._listings:
            yield from self._scrape_listing(path, category)

    def _scrape_listing(self, path: str, category: str) -> Iterable[Product]:
        """Paginate through the listing at ``path`` and yield one Product per block."""
        seen: set[str] = set()

        for page in range(1, MAX_PAGES + 1):
            html = self.get(f"{self.base_url}{path}/{page}")
            soup = self.soup(html)

            blocks = soup.select("div.sub-container-list-products")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block, category)
                # A clamped or ignored page segment re-serves an earlier page,
                # so dedup on the id: that can never yield the same product
                # twice, and it is what makes the page cap a backstop rather
                # than the only thing standing between us and a runaway loop.
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product
        else:
            log.warning(
                "[%s] hit MAX_PAGES=%d on %s - listing may be truncated",
                self.name,
                MAX_PAGES,
                path,
            )

    def _parse_block(self, block, category: str) -> Product | None:
        link = block.select_one('a[href^="/product/show/"]')
        title = block.select_one("p.title-caption b")
        if not link or not title:
            return None
        href = link.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)

        # Orderability signal: an active add-to-cart form vs. a disabled div.
        # More literal than the coloured status text, which is redundant.
        #
        # Neither element present is NOT "not orderable" — it is "this markup is
        # not what we parsed for". Reporting that as a provable OUT_OF_STOCK
        # would let a renamed button class mute the whole site: every event is
        # dropped by the NOTIFY_ONLY_ORDERABLE gate while fetch() still
        # succeeds, so there is no failure, no alarm and a green status board.
        # UNKNOWN exists for exactly this and still alerts.
        active_btn = block.select_one("button.add-to-cart")
        disabled_btn = block.select_one("div.btn.disabled")
        price_el = active_btn or disabled_btn
        price = price_el.get_text(strip=True) if price_el else None

        if price_el is None:
            availability = Availability.UNKNOWN
        elif active_btn is not None:
            availability = Availability.IN_STOCK
        else:
            availability = Availability.OUT_OF_STOCK

        img = block.select_one(".product-img-container img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=product_id,
            name=title.get_text(strip=True),
            url=self.absolute(href),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

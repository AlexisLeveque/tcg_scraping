"""UltraJeux pre-sale scraper — the reference implementation.

This is the worked example every new site scraper should follow: set ``name`` /
``base_url``, implement ``fetch()`` to yield ``Product`` objects, and let the core
engine handle filtering, dedup, change detection and notification.

Both the pre-order catalogue (``preco=1``) and the new-releases catalogue
(``nouveaute=1``) are scraped so that availability transitions (PREORDER →
IN_STOCK) are detected as products graduate from one listing to the other.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"produit-(\d+)-")


@register
class UltraJeux(BaseScraper):
    name = "ultrajeux"
    base_url = "https://www.ultrajeux.com"

    # Scrape both the pre-order and new-releases catalogues for full coverage.
    # Products that graduate from PREORDER to IN_STOCK appear on the nouveaute
    # listing; the engine's dedup/diff layer detects the availability change.
    _list_urls = [
        "https://www.ultrajeux.com/cat.php?cat=0&jeu=0&preco=1",
        "https://www.ultrajeux.com/cat.php?cat=0&jeu=0&nouveaute=1",
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            yield from self._scrape_listing(list_url)

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per block."""
        page = 1
        while True:
            html = self.get(f"{list_url}&page={page}")
            soup = self.soup(html)

            blocks = soup.select("div.block_produit")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link.
            if not soup.select_one("a[title='Page Suivante']"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        title_tag = block.select_one("p.titre a")
        if not title_tag:
            # Navigation tile (e.g. game-hub page) — no product content.
            return None
        href = title_tag.get("href", "")
        product_id = self._extract_id(href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        # Category: prefer the hyperlinked label; fall back to the span's own
        # text for game-hub pages where the span has no child <a>.
        cat_a = block.select_one("span.main_bloc_article_titre a")
        cat_span = block.select_one("span.main_bloc_article_titre")
        category = (cat_a or cat_span).get_text(strip=True) if (cat_a or cat_span) else ""

        price = self._parse_price(block)

        release_tag = block.select_one("p.disponibilite b")
        release = release_tag.get_text(strip=True) if release_tag else None

        # The product scan is sometimes absent on freshly-listed items (only a
        # country flag / "new" icon is present) — guard and leave None.
        img_tag = block.select_one("img.produit_scan")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=self._availability(price, release),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(url: str) -> str | None:
        m = PRODUCT_ID_RE.search(url)
        return m.group(1) if m else None

    @staticmethod
    def _parse_price(block) -> str | None:
        """Extract the displayed (possibly discounted) price from a product block.

        Three structures are documented in the site spec:

        1. No price yet — ``span.prix`` absent; ``span.titre_pourcent`` holds
           the placeholder text ("Prix Bientôt Disponible").
        2. Normal price — ``span.prix`` holds the numeric string.
        3. Discounted price — both spans present; ``span.prix`` holds the
           after-discount price, ``span.titre_pourcent`` holds the badge
           ("Promo -10%").  **Check ``span.prix`` first** so discounted items
           return the price, not the badge.
        """
        prix_p = block.select_one("p.prix")
        if not prix_p:
            return None
        price_span = prix_p.select_one("span.prix")  # real price — check FIRST
        if price_span:
            return price_span.get_text(strip=True)
        # Fallback: "Prix Bientôt Disponible" text or whatever placeholder is there.
        tpc = prix_p.select_one("span.titre_pourcent")
        text = (tpc or prix_p).get_text(strip=True)
        return text or None

    @staticmethod
    def _availability(price: str | None, release: str | None) -> Availability:
        """Derive availability from price wording and release-date text.

        Mapping (per site spec):

        - No price, or price contains "bientôt"/"disponible"
          → ``COMING_SOON``  (placeholder "Prix Bientôt Disponible")
        - Numeric price + release text "Indisponible"
          → ``OUT_OF_STOCK``
        - Numeric price + bare release text "Disponible"
          → ``IN_STOCK``
        - Numeric price + "Sortie le …" or "Disponible le …" (with a date)
          → ``PREORDER``  (safe default on the preco=1 page)
        """
        if not price:
            return Availability.COMING_SOON
        norm = price.lower()
        if "bientôt" in norm or "bientot" in norm or "disponible" in norm:
            return Availability.COMING_SOON
        # Has a real numeric price — refine state using the release text.
        if release:
            norm_rel = release.lower()
            if norm_rel == "indisponible":
                return Availability.OUT_OF_STOCK
            if norm_rel == "disponible":
                return Availability.IN_STOCK
            # "Sortie le DD/MM/YYYY" and "Disponible le DD/MM/YYYY" → PREORDER
        return Availability.PREORDER

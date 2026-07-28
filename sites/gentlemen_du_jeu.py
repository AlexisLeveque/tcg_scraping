"""Gentlemen du Jeu (PrestaShop) scraper.

Two hardcoded category listings — Pokémon and One Piece — each fetched once
with ``?resultsPerPage=99999`` (the theme's own "Tout voir" option), so every
product in the category comes back in a single response and no pagination
handling is needed.

Availability is the interesting part of this site: PrestaShop exposes a
single badge (``div.product-availability-gdj > span``) whose *class* — not
just its wording — decides whether an announced pre-order is actually
orderable. ``product-unavailable-allow-oosp`` ("allow order out of stock")
means the pre-order is open now (PREORDER); plain ``product-unavailable``
means it isn't orderable yet, which this theme renders identically to a
genuinely sold-out product (OUT_OF_STOCK). See ``specs/gentlemen_du_jeu.md``
for the full evidence table.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

_LISTINGS = [
    ("https://lesgentlemendujeu.com/31-pokemon?resultsPerPage=99999", "Pokémon"),
    ("https://lesgentlemendujeu.com/147-one-piece?resultsPerPage=99999", "One Piece"),
]


@register
class GentlemenDuJeu(BaseScraper):
    name = "gentlemen_du_jeu"
    base_url = "https://lesgentlemendujeu.com"

    # Their CDN (`server: hcdn`) fingerprints the TLS handshake and refuses
    # urllib3 outright: from 2026-07-28 the same URL, same IP, seconds apart,
    # answered 403 to `requests` (every header set and User-Agent tried) and 200
    # to curl and to Chromium. So this is fetched with a real browser
    # fingerprint — see BaseScraper.impersonate; needs
    # requirements-impersonate.txt.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        for list_url, category in _LISTINGS:
            html = self.get(list_url)
            soup = self.soup(html)
            for block in soup.select("article.product-miniature"):
                product = self._parse_block(block, category)
                if product is not None:
                    yield product

    def _parse_block(self, block, category: str) -> Product | None:
        pid = block.get("data-id-product")
        title_tag = block.select_one("h2.product-title a")
        if not pid or not title_tag:
            return None
        href = title_tag.get("href", "")
        name = title_tag.get_text(strip=True)

        price_span = block.select_one("span.product-price")
        price = price_span.get_text(strip=True) if price_span else None

        badge = block.select_one(".product-availability-gdj span")
        badge_text = badge.get_text(strip=True) if badge else None
        badge_classes = badge.get("class", []) if badge else []

        availability = self._availability(price, badge_text, badge_classes)
        # The store prefixes many blurbs with "Précommande : <ship date>" — even
        # for in-stock and sold-out items — so only trust that line as a release
        # date when the product is actually an open pre-order. Otherwise release
        # would show a bogus "Sortie" date on products already available or gone.
        release = (
            self._extract_release(block)
            if availability == Availability.PREORDER
            else None
        )

        img_tag = block.select_one("img.product-thumbnail-first")
        image_url = (
            self.absolute(img_tag["data-src"])
            if img_tag and img_tag.get("data-src")
            else None
        )

        return Product(
            id=pid,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _extract_release(block) -> str | None:
        """Pull the ship/pickup date out of an open pre-order's blurb.

        Called only for open pre-orders (see ``_parse_block``): the store
        prefixes many blurbs with ``"Précommande : <date>"`` regardless of
        stock state, so the caller gates on availability rather than trusting
        this line to mean "pre-order". Returns ``None`` if no such line is found.
        """
        desc = block.select_one(".product-description-short")
        if not desc:
            return None
        # The source HTML uses \r\n line endings inside a single text node;
        # strip=True only trims the ends of the whole string, so strip each
        # line individually to drop stray trailing \r characters.
        lines = [
            line.strip() for line in desc.get_text("\n", strip=True).split("\n")
        ]
        for i, line in enumerate(lines):
            if line.startswith("Précommande") and i + 1 < len(lines):
                return lines[i + 1]
        return None

    @staticmethod
    def _availability(
        price: str | None, badge_text: str | None, badge_classes: list[str]
    ) -> Availability:
        """Derive availability from the price and the badge text/class combo.

        Mapping (per site spec):

        - No price at all → ``COMING_SOON`` (defensive fallback; not observed
          live, every current listing has a price).
        - Badge "Précommande" + class ``product-unavailable-allow-oosp``
          → ``PREORDER`` (backorders enabled — actually orderable now).
        - Badge "Précommande" without ``-allow-oosp``, or badge "Rupture de
          stock" → ``OUT_OF_STOCK`` (not orderable; the theme collapses
          "announced, not yet orderable" and "genuinely sold out" into the
          same wording/class shape).
        - "Derniers articles en stock" badge, or no badge at all, with a
          price → ``IN_STOCK``.
        """
        if not price:
            return Availability.COMING_SOON
        if badge_text and "précommande" in badge_text.lower():
            if "product-unavailable-allow-oosp" in badge_classes:
                return Availability.PREORDER
            return Availability.OUT_OF_STOCK
        if badge_text and "rupture" in badge_text.lower():
            return Availability.OUT_OF_STOCK
        return Availability.IN_STOCK

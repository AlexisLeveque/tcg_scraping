"""Givet-Jouer scraper (givet-jouer.com — Odoo 17/18 website_sale eCommerce).

Two hardcoded parent-category listings (Pokémon, One Piece), each with
``?ppg=100`` so the whole category fits on a single page — no pagination
needed at current catalogue sizes (see specs/givet.md).

Availability is derived from two independent per-tile signals: the
``span.o_ribbon`` badge text and the presence of the cart button
(``a[aria-label="Panier"]``), which is only rendered when the product is
actually orderable right now. A ribbon of "Précommande" without a cart button
is an *announced* pre-order (``COMING_SOON``), not yet an *open* one
(``PREORDER``) — see specs/givet.md for the full mapping table and rationale.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)(?:\?|$)")


@register
class Givet(BaseScraper):
    name = "givet"
    base_url = "https://www.givet-jouer.com"

    # Each parent category page already aggregates every sub-category (set/
    # expansion) for that game — no per-set requests needed. ppg=100 puts the
    # whole category on one page (tested working up to ppg=500, no cap hit).
    _listings = [
        (
            "https://www.givet-jouer.com/shop/category/"
            "jeux-de-cartes-a-collectionner-pokemon-20?ppg=100",
            Game.POKEMON,
        ),
        (
            "https://www.givet-jouer.com/shop/category/"
            "jeux-de-cartes-a-collectionner-one-piece-313?ppg=100",
            Game.ONE_PIECE,
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for url, game in self._listings:
            html = self.get(url)
            soup = self.soup(html)
            for block in soup.select("td.oe_product"):
                product = self._parse_block(block, game)
                if product is not None:
                    yield product

    def _parse_block(self, block, game: Game) -> Product | None:
        title_tag = block.select_one("a[itemprop=name]")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("span.oe_currency_value")
        price = f"{price_tag.get_text(strip=True)} €" if price_tag else None

        ribbon_tag = block.select_one("span.o_ribbon")
        ribbon = ribbon_tag.get_text(strip=True) if ribbon_tag else ""
        cart_present = block.select_one('a[aria-label="Panier"]') is not None

        img_tag = block.select_one("img")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category="Pokémon" if game == Game.POKEMON else "One Piece",
            price=price,
            availability=self._availability(price, ribbon, cart_present),
            image_url=image_url,
        )

    @staticmethod
    def _availability(
        price: str | None, ribbon: str, cart_present: bool
    ) -> Availability:
        """Derive availability from the ribbon badge and cart-button presence.

        Mapping (per site spec, checked in this order):

        - No price at all → ``COMING_SOON`` (defensive fallback; not observed
          live on this site, kept for parity with other sites).
        - Ribbon contains "précommande" and cart button present → ``PREORDER``
          (pre-order open — orderable now).
        - Ribbon contains "précommande" and cart button absent → ``COMING_SOON``
          (pre-order announced but not yet orderable).
        - Any other ribbon (or none) and cart button present → ``IN_STOCK``.
        - Any other ribbon (or none) and cart button absent → ``OUT_OF_STOCK``.
        """
        if not price:
            return Availability.COMING_SOON
        # Accent/case-insensitive substring match (per filters.normalize), so a
        # ribbon wording variant ("Précommandes", extra text) can't silently
        # disable PREORDER detection — the whole point of this site.
        is_preorder = "precommande" in normalize(ribbon)
        if is_preorder:
            return Availability.PREORDER if cart_present else Availability.COMING_SOON
        return Availability.IN_STOCK if cart_present else Availability.OUT_OF_STOCK

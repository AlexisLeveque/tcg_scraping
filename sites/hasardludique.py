"""HasardLudique scraper.

Two family-filtered catalogue listings (Pokémon, One Piece Card Game), each
already single-game via the ``famille=`` query param — no cross-game filtering
needed. Availability is derived from two independent per-tile signals: the
add-to-cart button text (``a.btn``) decides orderable vs not, and the
``sticker-preorder`` class then decides PREORDER vs IN_STOCK for orderable
items. See ``specs/hasardludique.md`` for the full field mapping and the
evidence behind the mapping.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/fr/produit/[^/]+/(\d+)")

# Button texts that mean "you can order this right now". Matched as an explicit
# allowlist rather than by excluding the one not-orderable wording: an unknown
# button text is far more likely to be a new *negative* state (a sold-out wording
# this site doesn't currently use) than a new way of saying "add to cart", and
# guessing IN_STOCK there would fire a false RELEASED/BACK_IN_STOCK alert and push
# an unbuyable item into the curated deal channels.
ORDERABLE_BUTTON_TEXTS = frozenset(
    {"Ajouter au Panier", "Choisir les caractéristiques"}
)
# The site's wording for "announced, not orderable yet".
COMING_SOON_BUTTON_TEXT = "Prochainement disponible"
# The site's sold-out wording. Absent at recon; by 2026-10-03 it was on 11 of the
# 12 tiles of the One Piece page 1 (17 of 29 tracked products sat in UNKNOWN,
# so they passed NOTIFY_ONLY_ORDERABLE and a restock could not fire
# BACK_IN_STOCK). Mapped explicitly, not by loosening the allowlist above.
OUT_OF_STOCK_BUTTON_TEXT = "Non disponible"


@register
class HasardLudique(BaseScraper):
    name = "hasardludique"
    base_url = "https://hasardludique.com"

    # Both family filters are already exhaustive for their game (cross-checked
    # against the broader jeux-de-cartes / collector listings — no exclusive
    # items found outside these two). The `id=` query param is required;
    # omitting it returns an empty catalogue shell.
    _listings = [
        (
            "https://hasardludique.com/fr/cataloguegrille/"
            "?famille=pokemon&id=idd99nxl94",
            Game.POKEMON,
            "Pokémon",
        ),
        (
            "https://hasardludique.com/fr/cataloguegrille/"
            "?famille=one-piece-card-game&id=1gtkkwhu80",
            Game.ONE_PIECE,
            "One Piece Card Game",
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url, game, category in self._listings:
            yield from self._scrape_listing(list_url, game, category)

    def _scrape_listing(self, list_url: str, game: Game, category: str) -> Iterable[Product]:
        """Paginate through ``list_url`` (12 products/page) and yield one Product per block."""
        page = 1
        while True:
            html = self.get(f"{list_url}&page={page}")
            soup = self.soup(html)

            blocks = soup.select("li.product")
            if not blocks:
                # An exhausted listing is normal past the last page, but an empty
                # *first* page is not: the `id=` params below are opaque tokens and
                # the site answers a stale one with HTTP 200 and an empty catalogue
                # shell rather than an error. Returning quietly would drop this
                # retailer from coverage with no exception, so no alarm, and a
                # still-green status line. Raise so the runner's debounced alarm
                # fires instead.
                if page == 1:
                    raise ValueError(
                        f"no products on the first page of {list_url} — the listing "
                        "URL or its `id=` token is probably stale"
                    )
                break

            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link — the real pagination
            # signal (page size defaults to 12 and cannot be raised via URL).
            if not soup.select_one("a.next"):
                break
            page += 1

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("h3 a")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("span.price span.amount")
        price = price_tag.get_text(strip=True) if price_tag else None

        btn = block.select_one("a.btn")
        btn_text = btn.get_text(strip=True) if btn else None

        sticker = block.select_one("div.sticker")
        is_preorder_tag = bool(sticker and "sticker-preorder" in (sticker.get("class") or []))

        # Listing tile images are static lazy-load placeholders for every
        # product (confirmed across all fixtures) — build the real image URL
        # from the id instead, no extra request needed.
        image_url = self.absolute(
            f"/ShowImage.mdwr?s_id={product_id}&imgfield=s_image1"
            "&imgwidth=300&imgheight=300"
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=price,
            availability=self._availability(btn_text, is_preorder_tag),
            image_url=image_url,
        )

    @staticmethod
    def _availability(btn_text: str | None, is_preorder_tag: bool) -> Availability:
        """Derive availability from the add-to-cart button text + preorder sticker.

        Mapping (per site spec, checked in this order):

        - No ``a.btn`` element, or an empty one → ``OUT_OF_STOCK``.
        - Text == "Non disponible" → ``OUT_OF_STOCK`` (the sold-out wording,
          first seen 2026-10-03).
        - Text == "Prochainement disponible" → ``COMING_SOON`` (announced, not
          orderable — regardless of sticker).
        - An orderable text (:data:`ORDERABLE_BUTTON_TEXTS`) + ``sticker-preorder``
          class → ``PREORDER`` (pre-order open, orderable now).
        - An orderable text, no ``sticker-preorder`` → ``IN_STOCK``.
        - Anything else → ``UNKNOWN``. A wording this scraper doesn't recognise
          must not be guessed as orderable: ``UNKNOWN`` keeps the product tracked
          and visible without asserting you can buy it, so a sold-out wording the
          site adds later can't fire a false RELEASED / BACK_IN_STOCK alert.
        """
        text = btn_text.strip() if btn_text else ""
        if not text:
            return Availability.OUT_OF_STOCK
        if text == COMING_SOON_BUTTON_TEXT:
            return Availability.COMING_SOON
        if text == OUT_OF_STOCK_BUTTON_TEXT:
            return Availability.OUT_OF_STOCK
        if text in ORDERABLE_BUTTON_TEXTS:
            return Availability.PREORDER if is_preorder_tag else Availability.IN_STOCK
        return Availability.UNKNOWN

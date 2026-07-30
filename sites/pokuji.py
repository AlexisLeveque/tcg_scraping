"""Pokuji pre-order scraper.

Plain WooCommerce (WordPress + Elementor "Loop Grid" widget), no browser-TLS
block encountered — no ``throttle_group`` / ``impersonate`` needed. A single
listing (the ``précommandes`` category) covers everything: unlike ultrajeux the
site does not retire a product from this category once its pre-order window
closes, so the COMING_SOON -> PREORDER -> IN_STOCK graduation is visible on
this one listing alone (see specs/pokuji.md).

Multi-TCG store (Pokémon, One Piece, Magic, Lorcana, Naruto Mythos, Dragon
Ball, Cyberpunk TCG, Riftbound, Yu-Gi-Oh, Topps…) — no ``game_hint`` is set;
every product name spells out its game explicitly, so the engine's central
keyword/game detection handles it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

POST_ID_RE = re.compile(r"^post-(\d+)$")
CATEGORY_NOISE = {
    "cartes-a-collectionner-tcg", "cartes", "precommandes",
    "promos", "promotions", "promos-flash", "1-boutique-pokuji",
}


@register
class Pokuji(BaseScraper):
    name = "pokuji"
    base_url = "https://pokuji.fr"          # apex — www redirects here
    list_url = "https://pokuji.fr/produits/precommandes/"

    def fetch(self) -> Iterable[Product]:
        page = 1
        while True:
            url = self.list_url if page == 1 else f"{self.list_url}page/{page}/"
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("div.e-loop-item.product")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            if not soup.select_one("a.page-numbers.next"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        classes = block.get("class", [])
        product_id = next(
            (m.group(1) for c in classes if (m := POST_ID_RE.match(c))), None
        )
        title = block.select_one("h3.product_title a")
        href = title.get("href", "").strip() if title else ""
        if not product_id or not title or not href:
            # No stable id, no title, or no link — skip rather than emit junk
            # (an empty href would otherwise resolve to the store root).
            return None

        name = title.get_text(strip=True)

        price_tag = block.select_one("p.price .woocommerce-Price-amount bdi")
        price = price_tag.get_text(" ", strip=True) if price_tag else None

        img = block.select_one("img")
        image_url = None
        if img:
            # WP Rocket lazy-loads most images (real URL in data-lazy-src, src
            # is a blank SVG placeholder) but not all — some ship a plain
            # eager src with no lazy attrs at all. Try data-lazy-src first.
            src = img.get("data-lazy-src") or img.get("src")
            image_url = self.absolute(src) if src else None

        category = ", ".join(
            c[len("product_cat-"):] for c in classes
            if c.startswith("product_cat-")
            and c[len("product_cat-"):] not in CATEGORY_NOISE
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            availability=self._availability(block, classes),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(block, classes) -> Availability:
        stock_p = block.select_one("p.stock")
        stock_classes = stock_p.get("class", []) if stock_p else []

        # preorder-soon (pre-order announced but not yet open — a price alone,
        # see id 47167 in the spec, does not make it orderable) is the
        # authoritative signal regardless of the container's instock/outofstock
        # class, so check it before either branch.
        if "preorder-soon" in stock_classes:
            return Availability.COMING_SOON

        if "outofstock" in classes:
            return Availability.OUT_OF_STOCK
        if "instock" in classes:
            btn = block.select_one("a.add_to_cart_button")
            btn_text = btn.get_text(strip=True) if btn else ""
            if "Précommander" in btn_text:
                return Availability.PREORDER
            # Substring, not equality: tolerate label decoration (trailing
            # space, emoji) so a genuinely released item isn't mislabeled.
            if "Ajouter au panier" in btn_text:
                return Availability.IN_STOCK
            # "Voir le produit" or no button: a variant/option pick is
            # required (e.g. language choice) before add-to-cart — still an
            # open, orderable pre-order.
            return Availability.PREORDER
        return Availability.UNKNOWN

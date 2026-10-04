"""La Crypte du Jeu scraper (lacryptedujeu.fr) — PrestaShop 1.6, server-rendered HTML.

One listing: the Pokémon category (``/fr/47-pokemon``). The shop stocks no One
Piece. PrestaShop 1.6 serves a fixed 12 per page (``n=`` is ignored and
robots-disallowed). This theme writes no ``link[rel=next]``, so pagination
follows PS 1.6's ``li#pagination_next a`` (rel=next as a fallback), capped, and
the "Il y a N produits" counter is checked against what was collected so a
missed page is logged rather than silent. Sold-out products stay listed with
their price, so no ``absence_means_unavailable``.

Availability. A "précommande" label wins over everything, because PS 1.6 writes
the schema.org ``InStock`` link for any product that accepts orders, pre-orders
included:

- "précommande" label + enabled ``a.ajax_add_to_cart_button`` → ``PREORDER``,
  with the cart disabled → ``COMING_SOON``
- schema ``InStock`` / ``LimitedAvailability``, or "Disponible" + enabled cart
  → ``IN_STOCK``
- schema ``OutOfStock`` / "Rupture de stock" / a disabled cart → ``OUT_OF_STOCK``
- a listed product with no availability, no label and no cart (PS 1.6's
  ``available_for_order`` off) → ``COMING_SOON``, so the moment it turns
  orderable fires RELEASED
- anything else → ``UNKNOWN``

The visible link text is truncated by the theme; the full name is the link's
``title`` attribute. An empty listing page — or one whose tiles all fail to
parse — fails the run (the category is never legitimately empty).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from urllib.parse import urlparse

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

LISTING_PATH = "/fr/47-pokemon"

# Safety cap on pages followed through link[rel=next].
MAX_PAGES = 5

ID_RE = re.compile(r"/(\d+)-[^/]*\.html$")
COUNTER_RE = re.compile(r"(\d+)\s+produit")


@register
class LaCrypteDuJeu(BaseScraper):
    name = "lacryptedujeu"
    base_url = "https://www.lacryptedujeu.fr"
    game_hint = Game.POKEMON

    def fetch(self) -> Iterable[Product]:
        listing = self.absolute(LISTING_PATH)
        url = listing
        seen: set[str] = set()
        expected: int | None = None
        for page in range(1, MAX_PAGES + 1):
            soup = self.soup(self.get(url))
            blocks = soup.select("ul.product_list > li.ajax_block_product")
            if not blocks:
                raise RuntimeError(
                    f"{self.name}: no products on {url} "
                    "(selector stale or anti-bot page?)"
                )
            if page == 1:
                counter = soup.select_one(".heading-counter")
                m = COUNTER_RE.search(counter.get_text(" ")) if counter else None
                expected = int(m.group(1)) if m else None
            parsed = [p for li in blocks if (p := self._parse_block(li)) is not None]
            if not parsed:
                raise RuntimeError(
                    f"{self.name}: {len(blocks)} tiles on {url} but none parsed "
                    "(product-name link or its title attribute changed?)"
                )
            new = 0
            for product in parsed:
                if product.id in seen:
                    continue
                seen.add(product.id)
                new += 1
                yield product
            if not new:
                logger.warning("[%s] %s repeated a page; stopping", self.name, url)
                break
            nxt = soup.select_one(
                "li#pagination_next a[href], li#pagination_next_bottom a[href]"
            ) or soup.select_one("link[rel=next][href]")
            if nxt is None:
                break
            url = self.absolute(nxt["href"])
        else:
            logger.warning(
                "[%s] %s hit the %d-page cap; listing may be truncated",
                self.name, listing, MAX_PAGES,
            )
        if expected is not None and len(seen) < expected:
            logger.warning(
                "[%s] %s lists %d products but %d were read; pagination missed some",
                self.name, listing, expected, len(seen),
            )

    def _parse_block(self, li) -> Product | None:
        link = li.select_one("a.product-name")
        if link is None or not link.get("href"):
            return None
        href = link["href"]
        path = urlparse(href).path
        m = ID_RE.search(path)
        if not m:
            return None

        name = " ".join((link.get("title") or "").split())
        if not name:
            return None

        price_tag = li.select_one(".right-block .price")
        price = " ".join(price_tag.get_text().split()) if price_tag else None

        img = li.select_one(".product-image-container img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        # The segment just before "<id>-slug.html" is the shop's own shelf
        # (/fr/<shelf>/<id>-slug.html), whatever the language prefix.
        segments = [seg for seg in path.split("/") if seg]
        category = "Pokémon"
        if len(segments) >= 2 and segments[-2] not in ("fr", "en"):
            category = f"Pokémon {segments[-2]}"

        return Product(
            id=m.group(1),
            name=name,
            url=self.absolute(href),
            price=price or None,
            availability=self._availability(li),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(li) -> Availability:
        label = li.select_one("span.availability span")
        classes = label.get("class", []) if label else []
        text = " ".join(label.get_text().split()).lower() if label else ""
        cart = li.select_one(".ajax_add_to_cart_button")
        cart_enabled = (
            cart is not None
            and cart.name == "a"
            and "disabled" not in cart.get("class", [])
        )
        # Before the schema link: PS 1.6 marks a pre-order schema InStock.
        if "précommande" in text or "precommande" in text:
            return Availability.PREORDER if cart_enabled else Availability.COMING_SOON

        schema = li.select_one("link[itemprop=availability]")
        href = (schema.get("href") or "") if schema else ""
        if href.endswith(("/InStock", "/LimitedAvailability")):
            return Availability.IN_STOCK
        if href.endswith("/OutOfStock"):
            return Availability.OUT_OF_STOCK

        if not schema and not label and cart is None:
            # Listed but not orderable at all: announced, not sold out.
            return Availability.COMING_SOON
        if "label-success" in classes or text == "disponible":
            return Availability.IN_STOCK if cart_enabled else Availability.UNKNOWN
        if "label-danger" in classes or "rupture" in text:
            return Availability.OUT_OF_STOCK
        if cart is not None and not cart_enabled and not text:
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

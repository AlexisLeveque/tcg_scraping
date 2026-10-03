"""Troll2Jeux scraper (troll2jeux.com) — PrestaShop, server-rendered HTML.

One category per game (Pokémon, One Piece), each fetched at ``resultsPerPage=100``
(both fit in one page today; ``link[rel=next]`` is followed, capped, should one
outgrow it). Sold-out products stay listed with their price, so no
``absence_means_unavailable``.

Availability is read off the call-to-action in ``.act_box_cart``:

- ``a.ajax_add_to_cart_button.preorder`` ("Précommander") → ``PREORDER``
- ``a.ajax_add_to_cart_button`` ("Ajouter au panier")     → ``IN_STOCK``
- ``a.view_button`` ("Afficher plus", no cart)            → ``OUT_OF_STOCK``
- anything else                                           → ``UNKNOWN``

"Afficher plus" is only proof of a sell-out for a simple product
(``data-id-product-attribute="0"``): PrestaShop shows the same button on an
in-stock product with combinations, which stays ``UNKNOWN`` rather than being
silenced as sold out.

An empty listing fails the run, page 1 included: with two listings, one game
going dark would otherwise leave the other's products holding the catalogue
non-empty, so the runner's EmptyCatalogue guard never fires.

The Pokémon category also holds merchandise (plush, sleeves, binders); it is
yielded as-is and the core decides what is tracked.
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

# (listing path, game, the game word put in ``category``).
LISTINGS: list[tuple[str, Game, str]] = [
    ("/10000057-pokemon?resultsPerPage=100", Game.POKEMON, "Pokémon"),
    ("/10002430-one-piece?resultsPerPage=100", Game.ONE_PIECE, "One Piece"),
]

# Safety cap on pages followed through link[rel=next] per listing.
MAX_PAGES = 5

ID_RE = re.compile(r"/(\d+)-")


@register
class Troll2Jeux(BaseScraper):
    name = "troll2jeux"
    base_url = "https://troll2jeux.com"

    def fetch(self) -> Iterable[Product]:
        for path, game, game_word in LISTINGS:
            yield from self._scrape_listing(self.absolute(path), game, game_word)

    def _scrape_listing(
        self, url: str, game: Game, game_word: str
    ) -> Iterable[Product]:
        listing = url
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            articles = soup.select("article.js-product-miniature")
            if not articles:
                raise RuntimeError(f"{self.name}: no products on {url}")
            new = 0
            for art in articles:
                product = self._parse_block(art, game, game_word)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                new += 1
                yield product
            if not new:
                # A next link that dropped resultsPerPage serves pages we
                # already have; stop instead of walking them to the cap.
                logger.warning("[%s] %s repeated a page; stopping", self.name, url)
                return
            nxt = soup.select_one("link[rel=next]")
            if not nxt or not nxt.get("href"):
                return
            url = self.absolute(nxt["href"])
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, listing, MAX_PAGES,
        )

    def _parse_block(self, art, game: Game, game_word: str) -> Product | None:
        link = art.select_one("h3 a")
        if link is None or not link.get("href"):
            return None
        href = link["href"]
        product_id = art.get("data-id-product")
        if not product_id:
            m = ID_RE.search(href)
            product_id = m.group(1) if m else None
        if not product_id:
            return None

        name = " ".join(link.get_text(" ").split()) or link.get("title", "").strip()
        if not name:
            return None

        price_tag = art.select_one("span.price")
        price = " ".join(price_tag.get_text().split()) if price_tag else None

        img = art.select_one("img.front-image")
        image_url = (
            self.absolute(img["data-src"]) if img and img.get("data-src") else None
        )

        # The URL's first path segment is the shop's own sub-category.
        segments = [s for s in urlparse(href).path.split("/") if s]
        category = game_word
        if len(segments) > 1:
            category = f"{game_word} {segments[0]}"

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            price=price or None,
            availability=self._availability(art),
            image_url=image_url,
            category=category,
            game=game,
        )

    @staticmethod
    def _availability(art) -> Availability:
        box = art.select_one(".act_box_cart")
        if box is None:
            return Availability.UNKNOWN
        cart = box.select_one("a.ajax_add_to_cart_button")
        if cart is not None:
            if "preorder" in cart.get("class", []):
                return Availability.PREORDER
            return Availability.IN_STOCK
        if box.select_one("a.view_button") is not None:
            if art.get("data-id-product-attribute", "0") == "0":
                return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

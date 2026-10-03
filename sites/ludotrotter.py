"""Ludotrotter scraper (ludotrotter.fr) — WordPress + WooCommerce, server-rendered HTML.

The Store API answers 401, so this is an HTML scraper like ``ultrajeux``. One
parent category per game (it already contains every sub-category: boosters,
displays, ETB, coffrets, pre-orders, accessories…), 12 tiles a page — the only
page size there is — paged with ``<listing>page/N/`` by following the
``a.next`` link, which the last page does not carry: no request is wasted past
it, and a catalogue that shrinks mid-run cannot send us to a page that 404s.

Availability is read off the tile's own controls — ``div.out-of-stock`` /
"Produit épuisé" versus "Ajouter au panier" — never the ``instock`` class on
the ``li``, which is wrong on six live products. A pre-order is the
``precommandes-generale`` / ``precommande-op`` category class (the
``precommande-poke`` one is stale and ignored): tagged and orderable is
``PREORDER``, tagged and sold out is ``COMING_SOON`` (announced, cart closed).

The language is the dash-delimited tag in the title (``– FR –``, ``– EN –``),
which the core already reads; it is deliberately not set here, so the alert
path and history.db cannot disagree about a listing's language.

``category`` is the game word plus every ``product_cat-*`` term that names
what the product *is* (``boite-de-booster-pokemon``, ``elite-trainer-box``…);
merchandising tags (pre-order shelves, "nouveautés", best-sellers, the game
term itself) are dropped, since they say nothing about the type and come and go.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

POST_ID_RE = re.compile(r"\bpost-(\d+)\b")
# Safety cap per listing (Pokémon is 6 pages today).
MAX_PAGES = 15

# (listing path, game, the game word put in ``category`` — titles may omit it).
LISTINGS: list[tuple[str, Game, str]] = [
    ("/categorie-produit/magasin/cartes/pokemon/", Game.POKEMON, "Pokémon"),
    ("/categorie-produit/magasin/cartes/one-piece/", Game.ONE_PIECE, "One Piece"),
]

# ``precommande-poke`` is deliberately absent: it is stale (still on released
# products).
PREORDER_CLASSES = frozenset(
    {"product_cat-precommandes-generale", "product_cat-precommande-op"}
)

# Category terms that are shelves, not product types.
CATEGORY_NOISE_PREFIXES = ("precommande", "nouveaute", "meilleures-ventes")
CATEGORY_NOISE = frozenset({"pokemon", "one-piece"})


@register
class Ludotrotter(BaseScraper):
    name = "ludotrotter"
    base_url = "https://ludotrotter.fr"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for path, game, game_word in LISTINGS:
            for product in self._scrape_listing(path, game, game_word):
                # A product inserted between two page fetches shifts the
                # tiles and can repeat one across a page boundary.
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _scrape_listing(self, path: str, game: Game, game_word: str) -> Iterable[Product]:
        """Follow one category's ``a.next`` links and yield one Product per tile."""
        url = self.absolute(path)
        for page in range(1, MAX_PAGES + 1):
            soup = self.soup(self.get(url))

            blocks = soup.select("li.product")
            if not blocks:
                if page == 1:
                    # An emptied category is not a broken site: the other game
                    # still scrapes, and a site that returns nothing at all is
                    # the runner's EmptyCatalogue.
                    logger.warning("[%s] no products on %s", self.name, url)
                    return
                # A page the previous one linked to, holding nothing, is a
                # markup change or a block page: fail loudly rather than hand
                # the diff a truncated catalogue.
                raise RuntimeError(f"[{self.name}] no li.product on {url}")

            for block in blocks:
                product = self._parse_block(block, game, game_word)
                if product is not None:
                    yield product

            nxt = soup.select_one("nav.woocommerce-pagination a.next")
            if not nxt or not nxt.get("href"):
                return
            url = self.absolute(nxt["href"])
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, listing, MAX_PAGES,
        )

    def _parse_block(self, block, game: Game, game_word: str) -> Product | None:
        classes = block.get("class") or []
        m = POST_ID_RE.search(" ".join(classes))
        if not m:
            return None
        link = block.select_one("a.woocommerce-LoopProduct-link")
        title = block.select_one("h2.woocommerce-loop-product__title")
        if not link or not link.get("href") or not title:
            return None

        name = title.get_text(strip=True)
        cats = [
            term
            for c in classes
            if c.startswith("product_cat-")
            and (term := c[len("product_cat-"):]) not in CATEGORY_NOISE
            and not term.startswith(CATEGORY_NOISE_PREFIXES)
        ]
        category = " / ".join([game_word, *cats])

        img = block.select_one("img.lazyload")
        src = img.get("data-src") if img else None
        if not src:
            noscript = block.select_one("noscript img")
            src = noscript.get("src") if noscript else None

        return Product(
            id=m.group(1),
            name=name,
            url=self.absolute(link["href"]),
            game=game,
            category=category,
            price=self._parse_price(block),
            availability=self._availability(block, classes),
            image_url=self.absolute(src) if src else None,
        )

    @staticmethod
    def _parse_price(block) -> str | None:
        """The displayed price: the ``ins`` amount when on sale, else the amount.

        Some pre-orders show no ``span.price`` at all — ``None``.
        """
        price = block.select_one("span.price")
        if not price:
            return None
        amount = price.select_one("ins .amount") or price.select_one(".amount")
        text = amount.get_text(strip=True) if amount else ""
        # The shop prints "214,00€"; normalise to the "214,00 €" the rest use.
        return re.sub(r"\s*€", " €", text) or None

    @staticmethod
    def _availability(block, classes) -> Availability:
        """See the module docstring; the cart button decides orderability."""
        orderable = (
            block.select_one("a.add_to_cart_button") is not None
            and block.select_one("div.out-of-stock") is None
        )
        if PREORDER_CLASSES.intersection(classes):
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK

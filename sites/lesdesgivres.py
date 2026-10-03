"""Les Dés Givres scraper (les-des-givres.fr) — Wizishop-style server-rendered HTML.

No JSON API. Two category listings (Pokémon, One Piece), 20 tiles a page,
followed through ``link[rel=next]`` (one page each today). The tile carries no
stock signal — a sold-out product still shows "Ajouter au panier" — so every
listed product's own page is fetched and its schema.org offer read: ``InStock``
→ IN_STOCK, ``OutOfStock`` / ``SoldOut`` → OUT_OF_STOCK, ``PreOrder`` →
PREORDER. A failed product-page fetch raises (the run goes red) rather than
yielding a product with a guessed availability — except a 404, which is a dead
link the listing still shows: that product is skipped with a warning (it keeps
its previous snapshot) so one stale tile cannot hold the whole site red.

Pre-orders: the shop sells them as ordinary ``InStock`` products whose page
says "réception le DD/MM/YYYY". That date is the release, and an orderable
product whose release is still ahead is a PREORDER.

The game comes from the listing, not the title (titles may omit it), and is put
in ``category`` so the core's ``filters.is_target`` sees it.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import date, datetime

import requests

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# listing path -> (game, word put in ``category``)
LISTINGS: dict[str, tuple[Game, str]] = {
    "/cartes-jcc/pokemon/": (Game.POKEMON, "Pokemon"),
    "/cartes-jcc/one-piece/": (Game.ONE_PIECE, "One Piece"),
}

# Safety cap on pagination (each listing fits one page today).
MAX_PAGES = 5

RELEASE_RE = re.compile(r"r[ée]ception le (\d{2}/\d{2}/\d{4})", re.I)


def _today() -> date:
    """Indirection so tests can pin the clock."""
    return date.today()


@register
class LesDesGivres(BaseScraper):
    name = "lesdesgivres"
    base_url = "https://www.les-des-givres.fr"

    def fetch(self) -> Iterable[Product]:
        cards: dict[str, Product] = {}
        for path, (game, label) in LISTINGS.items():
            for product in self._scrape_listing(self.absolute(path), game, label):
                cards.setdefault(product.id, product)  # dedupe across listings

        for product in cards.values():
            # One request per product: stock lives only on the product page.
            # A failure propagates on purpose, bar a 404 (see module docstring).
            try:
                html = self.get(product.url)
            except requests.HTTPError as exc:
                if getattr(exc.response, "status_code", None) != 404:
                    raise
                logger.warning("[%s] %s is a 404, skipped", self.name, product.url)
                continue
            self._apply_detail(product, self.soup(html))
            yield product

    def _scrape_listing(self, url: str, game: Game, label: str) -> Iterable[Product]:
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            for block in soup.select("article.prod__article"):
                product = self._parse_block(block, game, label)
                if product is not None:
                    yield product
            nxt = soup.select_one("link[rel=next]")
            if not nxt or not nxt.get("href"):
                return
            url = self.absolute(nxt["href"])
        logger.warning("[%s] %s hit the %d-page cap", self.name, url, MAX_PAGES)

    def _parse_block(self, block, game: Game, label: str) -> Product | None:
        id_input = block.select_one("input[name=id_prod]")
        link = block.select_one("a.prod__link")
        if not id_input or not id_input.get("value") or not link or not link.get("href"):
            return None
        title = block.select_one(".prod__name__title")
        name = (title.get_text(strip=True) if title else link.get("title", "")).strip()
        if not name:
            return None
        href = link["href"]

        price = None
        strong = block.select_one(".prod__price__cur strong")
        if strong:
            amount = (strong.find(string=True, recursive=False) or "").strip()
            if amount:
                price = f"{amount} €"

        img = block.select_one("picture img.prod__img")
        image_url = img.get("data-src") if img else None

        return Product(
            id=id_input["value"],
            name=name,
            url=self.absolute(href),
            game=game,
            category=label,
            price=price,
            image_url=image_url,
        )

    @staticmethod
    def _ld_product(soup) -> dict | None:
        """The schema.org ``Product`` node of the page's ld+json, if any."""
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or "")
            except ValueError:
                continue
            nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
            for node in nodes if isinstance(nodes, list) else []:
                if isinstance(node, dict) and node.get("@type") == "Product":
                    return node
        return None

    def _apply_detail(self, product: Product, soup) -> None:
        node = self._ld_product(soup)
        offers = (node or {}).get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        availability = self._availability(
            offers.get("availability", ""), soup.select_one("#prod-stock")
        )
        # The date is in the page body (.prod-infos__anim), not the ld+json
        # summary; read the description block, falling back to the whole page.
        body = soup.select_one(".prod-infos__anim") or soup
        m = RELEASE_RE.search(body.get_text(" "))
        if m:
            product.release = m.group(1)
            release = datetime.strptime(m.group(1), "%d/%m/%Y").date()
            if availability == Availability.IN_STOCK and release > _today():
                availability = Availability.PREORDER
        product.availability = availability

    @staticmethod
    def _availability(schema: str, stock_tag) -> Availability:
        """ld+json offer availability first; ``#prod-stock`` class as fallback."""
        value = (schema or "").rsplit("/", 1)[-1].lower()
        if value in ("instock", "limitedavailability", "onlineonly"):
            return Availability.IN_STOCK
        if value in ("outofstock", "soldout", "discontinued", "instoreonly"):
            return Availability.OUT_OF_STOCK
        if value in ("preorder", "presale", "backorder"):
            return Availability.PREORDER
        classes = stock_tag.get("class", []) if stock_tag else []
        if "stock-ko" in classes:
            return Availability.OUT_OF_STOCK
        if "stock-ok" in classes:
            return Availability.IN_STOCK
        return Availability.UNKNOWN

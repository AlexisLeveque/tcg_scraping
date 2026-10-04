"""PokemonCarte scraper (PrestaShop 1.6, server-rendered HTML, plain requests).

A Pokémon-only French shop: four category grids hold the sealed product
(boosters, coffrets, pokéboxes, starters). Singles live under ``/12-…`` and are
never fetched; accessories (portfolios, figurines) are not listed either.

Each grid is fetched sorted in-stock first (``orderby=quantity&orderway=desc``)
at the largest page size the site honours (60). The sold-out tail behind the
in-stock block is ~1,000 static archive listings, so page 2 is followed only
while the *last* block of the current page is still in stock. Today every
listing is one page: 4 requests a run.

``absence_means_unavailable`` is set, and that is deliberate: because the
sold-out tail is never read, a product that sells out sorts behind the in-stock
block and, once more than 60 items are in stock, can fall off the fetched
window entirely. Without the flag the runner would carry its stale IN_STOCK
snapshot for ever and its restock could never alert.

The flag's contract is that every *orderable* product is returned every run,
and the window is only that if the sort is honoured — the shop silently ignores
query values it does not support (``n=100`` falls back to 12). So the window
is checked, and any doubt raises rather than yielding fewer products:

- the sort itself: an orderable tile after a sold-out one on the same page
  means ``orderby=quantity`` was not applied;
- pagination continues until the last tile is sold out, and running into the
  page cap with orderable tiles still coming raises;
- an empty page, or tiles none of which parse, raises.

Known limit: a pre-order sold with stock 0 (PrestaShop backorders) would sort
into the unread archive tail. The shop sells no pre-orders today; if it starts,
this scraper needs a different window.

Availability is read off the tile: ``span.availability .label-danger`` ("En
rupture de stock") and a disabled add-to-cart mean OUT_OF_STOCK; an enabled
add-to-cart with no label means IN_STOCK. The schema.org ``InStock`` meta is
always InStock, even for sold-out items, and is never read. No pre-order state
exists on the shop today; a "précommande" wording is mapped defensively (see the
known limit above).

The specific grids are read before the booster grid: the grids overlap, the
first one a product is seen in names its type in ``category``, and the booster
shelf also carries coffrets and toys.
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

PRODUCT_ID_RE = re.compile(r"/(\d+)-[^/]*\.html$")

QUERY = "?n=60&orderby=quantity&orderway=desc"

# (listing path, the type word appended to the category).
# Most specific first: the first grid a product appears in names its type.
LISTINGS: list[tuple[str, str]] = [
    ("/13-pokebox-pokemon", "Pokébox"),
    ("/15-starter-pokemon", "Starter"),
    ("/14-coffret-pokemon", "Coffret"),
    ("/34-booster-pokemon", "Booster"),
]

ORDERABLE = (Availability.IN_STOCK, Availability.PREORDER)

# Safety cap per listing; a run normally needs 1 page.
MAX_PAGES = 4


@register
class PokemonCarte(BaseScraper):
    name = "pokemoncarte"
    base_url = "https://www.pokemoncarte.com"
    game_hint = Game.POKEMON
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        # The grids overlap (a pokébox is also a coffret and a booster-shelf
        # item); yield each product once.
        seen: set[str] = set()
        for path, type_word in LISTINGS:
            for product in self._scrape_listing(path, type_word):
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _scrape_listing(self, path: str, type_word: str) -> Iterable[Product]:
        url = f"{self.base_url}{path}{QUERY}"
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            blocks = soup.select("div.product_list > div.ajax_block_product")
            if not blocks:
                # A 502 page or a template change: fail rather than let
                # absence_means_unavailable mark the catalogue sold out.
                raise RuntimeError(f"[{self.name}] no product blocks on {url}")
            parsed = [
                p for b in blocks if (p := self._parse_block(b, type_word)) is not None
            ]
            if not parsed:
                raise RuntimeError(
                    f"[{self.name}] {len(blocks)} tiles on {url} but none parsed "
                    "(product-name link changed?)"
                )
            seen_sold_out = False
            for product in parsed:
                if product.availability == Availability.OUT_OF_STOCK:
                    seen_sold_out = True
                elif seen_sold_out and product.availability in ORDERABLE:
                    raise RuntimeError(
                        f"[{self.name}] {url} lists an orderable product after a "
                        "sold-out one: the stock sort was not applied, so the "
                        "fetched window cannot be trusted"
                    )
            yield from parsed

            # Sorted orderable-first: once the last tile is sold out, the rest
            # is the static archive.
            if parsed[-1].availability == Availability.OUT_OF_STOCK:
                return
            nxt = soup.select_one(
                "li#pagination_next a[href], li#pagination_next_bottom a[href]"
            ) or soup.select_one("link[rel=next][href]")
            if nxt is None:
                return
            url = self.absolute(nxt["href"])
        raise RuntimeError(
            f"[{self.name}] {path} hit the {MAX_PAGES}-page cap with orderable "
            "products still coming; raise MAX_PAGES (a truncated window would be "
            "marked sold out)"
        )

    def _parse_block(self, block, type_word: str = "") -> Product | None:
        link = block.select_one("a.product-name")
        if not link:
            return None
        href = link.get("href", "")
        m = PRODUCT_ID_RE.search(urlparse(href).path)
        if not m:
            return None
        # The visible text is truncated with "..."; the title is the full name.
        name = (link.get("title") or link.get_text(strip=True)).strip()
        if not name:
            return None

        price_tag = block.select_one("span.price.product-price")
        price = price_tag.get_text(strip=True) if price_tag else None

        img = block.select_one("img.product-item__img")
        image_url = (
            self.absolute(img["src"]) if img is not None and img.get("src") else None
        )

        category = f"Pokémon {type_word}".strip()
        return Product(
            id=m.group(1),
            name=name,
            url=self.absolute(href),
            price=price or None,
            availability=self._availability(block),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(block) -> Availability:
        """Map the tile's stock markers (the schema.org meta is never read).

        - "En rupture de stock" label or a disabled add-to-cart → OUT_OF_STOCK
        - "précommande" wording → PREORDER (cart enabled) / COMING_SOON
        - enabled add-to-cart, no label → IN_STOCK
        - no add-to-cart control at all → UNKNOWN
        """
        cart = block.select_one(".ajax_add_to_cart_button")
        label = block.select_one("span.availability")
        label_text = " ".join(label.get_text().lower().split()) if label else ""
        cart_enabled = (
            cart is not None and "disabled" not in (cart.get("class") or [])
        )
        if "rupture" in label_text or (label and label.select_one(".label-danger")):
            return Availability.OUT_OF_STOCK
        if "précommande" in label_text or "pre-order" in label_text:
            return Availability.PREORDER if cart_enabled else Availability.COMING_SOON
        if cart is None:
            return Availability.UNKNOWN
        if not cart_enabled:
            return Availability.OUT_OF_STOCK
        return Availability.IN_STOCK

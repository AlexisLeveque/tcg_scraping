"""PokemonCarte scraper (PrestaShop 1.7 "ajax" listing, JSON, plain requests).

A Pokémon-only French shop: four category grids hold the sealed product
(boosters, coffrets, pokéboxes, starters). Singles live under ``/12-…`` and are
never fetched; accessories (portfolios, figurines) are not listed either.

The theme moved from PrestaShop 1.6 to 1.7 on 2026-12 (the old ``n`` /
``orderby`` / ``orderway`` / ``p`` parameters are now ignored). Each grid is
fetched as JSON — the same URL with ``Accept: application/json`` and
``X-Requested-With: XMLHttpRequest`` — at the largest page size the site
offers (``resultsPerPage=60``), sorted in-stock first with the hidden but
working ``order=product.quantity.desc``. The sold-out tail behind the in-stock
block is ~1,000 static archive listings, so the next page is followed only
while the *last* product of the current page is still orderable. Today every
grid is one page: 4 requests a run.

``absence_means_unavailable`` is set, and that is deliberate: because the
sold-out tail is never read, a product that sells out sorts behind the in-stock
block and, once more than 60 items are in stock, can fall off the fetched
window entirely. Without the flag the runner would carry its stale IN_STOCK
snapshot for ever and its restock could never alert.

The flag's contract is that every *orderable* product is returned every run,
and the window is only that if the sort is honoured — ``quantity`` is not in
the sort dropdown, so the shop may whitelist it away one day. So the window is
checked, and any doubt raises rather than yielding fewer products:

- the response must be a JSON object with ``products`` and ``pagination``
  (an HTML 502 / challenge page is not);
- the sort itself: an orderable product after a sold-out one on the same page
  means ``order=product.quantity.desc`` was not applied;
- pagination continues until the last product is sold out, and running into
  the page cap with orderable products still coming raises (``pagination.pages``
  is an object on page 1 and a list from page 2 — both are read);
- an empty page, or products none of which parse, raises;
- a product without the ``add_to_cart_url`` key, a page without
  ``rendered_products``, or no orderable product in any of the four grids
  raises: each means the availability signal changed, and reading on would
  write the catalogue sold out.

Known limit: a pre-order sold with stock 0 (PrestaShop backorders) would sort
into the unread archive tail. The shop sells no pre-orders today; if it starts,
this scraper needs a different window.

Availability is ``add_to_cart_url``: a URL means IN_STOCK. ``null`` means
OUT_OF_STOCK only when the product's tile in ``rendered_products`` carries the
"Rupture de stock" flag (the two agreed on every tile checked); PrestaShop also
withholds the URL from an in-stock product with combinations or customisation,
so a null URL on an unflagged tile is UNKNOWN. ``quantity`` and ``availability`` are absent from the
listing and never read. The product page is read from ``link``: the spec
describes ``url`` as the tokenised add-to-cart link (on the captured fixture
the two are equal, but ``link`` is the field PrestaShop defines as the product
page). There is no release date.

The specific grids are read before the booster grid: the grids overlap, the
first one a product is seen in names its type in ``category``, and the booster
shelf also carries coffrets and toys.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

QUERY = "?resultsPerPage=60&order=product.quantity.desc"
HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}

# (listing path, the type word appended to the category).
# Most specific first: the first grid a product appears in names its type.
LISTINGS: list[tuple[str, str]] = [
    ("/13-pokebox-pokemon", "Pokébox"),
    ("/15-starter-pokemon", "Starter"),
    ("/14-coffret-pokemon", "Coffret"),
    ("/34-booster-pokemon", "Booster"),
]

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
        orderable = 0
        for path, type_word in LISTINGS:
            for product in self._scrape_listing(path, type_word):
                if product.id in seen:
                    continue
                seen.add(product.id)
                orderable += product.availability != Availability.OUT_OF_STOCK
                yield product
        if not orderable:
            # Four grids of a live shop all sold out is a broken availability
            # signal, not a fact: fail before absence_means_unavailable writes
            # the catalogue OUT_OF_STOCK (and alerts it all back in stock once
            # the signal returns). Per grid would false-alarm: the pokébox grid
            # holds a handful of orderable items and can sell out for real.
            raise RuntimeError(
                f"[{self.name}] no orderable product in any grid: the "
                "availability signal (add_to_cart_url / stock flag) has changed"
            )

    def _scrape_listing(self, path: str, type_word: str) -> Iterable[Product]:
        url = f"{self.base_url}{path}{QUERY}"
        for _ in range(MAX_PAGES):
            data = self.get_json(url, headers=HEADERS)
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("products"), list)
                or not isinstance(data.get("pagination"), dict)
            ):
                raise RuntimeError(
                    f"[{self.name}] {url} did not return the JSON listing "
                    "(products/pagination missing)"
                )
            rows = data["products"]
            if not rows:
                # A 502 page or a template change: fail rather than let
                # absence_means_unavailable mark the catalogue sold out.
                raise RuntimeError(f"[{self.name}] no products on {url}")
            flagged = self._flagged_out_of_stock(data)
            parsed = [
                p
                for r in rows
                if (p := self._parse_block(r, type_word, flagged)) is not None
            ]
            if not parsed:
                raise RuntimeError(
                    f"[{self.name}] {len(rows)} products on {url} but none parsed "
                    "(id_product/link/name changed?)"
                )
            seen_sold_out = False
            for product in parsed:
                if product.availability == Availability.OUT_OF_STOCK:
                    seen_sold_out = True
                elif seen_sold_out and product.availability == Availability.IN_STOCK:
                    raise RuntimeError(
                        f"[{self.name}] {url} lists an orderable product after a "
                        "sold-out one: the stock sort was not applied, so the "
                        "fetched window cannot be trusted"
                    )
            yield from parsed

            # Sorted orderable-first: once the last product is sold out, the
            # rest is the static archive.
            if parsed[-1].availability == Availability.OUT_OF_STOCK:
                return
            pages = data["pagination"].get("pages")
            # PHP json_encode: page 1 drops key 0 ("previous") so the array is
            # sparse and encodes as an object; from page 2 on it is a list.
            if isinstance(pages, dict):
                pages = list(pages.values())
            elif not isinstance(pages, list):
                raise RuntimeError(
                    f"[{self.name}] {url}: pagination.pages is neither an object "
                    "nor a list; cannot tell whether a next page exists"
                )
            nxt = next(
                (
                    v["url"]
                    for v in pages
                    if isinstance(v, dict)
                    and v.get("type") == "next"
                    and v.get("clickable")
                    and v.get("url")
                ),
                None,
            )
            if nxt is None:
                return
            url = self.absolute(nxt)
        raise RuntimeError(
            f"[{self.name}] {path} hit the {MAX_PAGES}-page cap with orderable "
            "products still coming; raise MAX_PAGES (a truncated window would be "
            "marked sold out)"
        )

    def _flagged_out_of_stock(self, data: dict) -> set[str]:
        """Ids whose rendered tile carries the "Rupture de stock" flag.

        ``rendered_products`` is the HTML grid the theme would have shown; its
        ``li.out_of_stock`` flag is the stock signal independent of the cart.
        """
        html = data.get("rendered_products")
        if not isinstance(html, str) or not html.strip():
            raise RuntimeError(
                f"[{self.name}] the JSON listing has no rendered_products, so "
                "sold-out products cannot be told apart"
            )
        return {
            a["data-id-product"]
            for a in self.soup(html).select("article[data-id-product]")
            if a.select_one(".product-flags .out_of_stock")
        }

    def _parse_block(
        self, row: dict, type_word: str, flagged_oos: set[str]
    ) -> Product | None:
        pid = row.get("id_product")
        name = (row.get("name") or "").strip()
        link = row.get("link")  # NOT "url": that one is the add-to-cart link
        if not pid or not name or not link:
            return None
        if "add_to_cart_url" not in row:
            # A theme/module change: without the key every product would read
            # sold out and the run would still look healthy.
            raise RuntimeError(
                f"[{self.name}] product {pid} has no add_to_cart_url key; the "
                "availability signal has changed"
            )

        price = row.get("price")
        price = " ".join(price.split()) if isinstance(price, str) else None  # NBSP

        try:
            image = row["cover"]["bySize"]["home_default"]["url"]
        except (KeyError, TypeError):
            image = None

        return Product(
            id=str(pid),
            name=name,
            url=self.absolute(link),
            price=price or None,
            availability=self._availability(row, str(pid), flagged_oos),
            image_url=self.absolute(image) if image else None,
            category=f"Pokémon {type_word}".strip(),
        )

    @staticmethod
    def _availability(row: dict, pid: str, flagged_oos: set[str]) -> Availability:
        """Cart URL first, the tile's stock flag to read a missing one.

        PrestaShop also withholds ``add_to_cart_url`` from an in-stock product
        that has combinations or needs customising, so a null URL alone does
        not prove sold out: only with the "Rupture de stock" flag. Without it
        the state is UNKNOWN — orderable as far as alerting goes, and ignored
        by the sort check, which compares IN_STOCK against OUT_OF_STOCK only.
        """
        if row.get("add_to_cart_url"):
            return Availability.IN_STOCK
        if pid in flagged_oos:
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN

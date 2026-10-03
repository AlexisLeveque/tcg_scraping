"""MasterYeti (WooCommerce) scraper — Store API for the catalogue, HTML for pre-orders.

The two game catalogues come from the public WooCommerce **Store API**
(``/wp-json/wc/store/v1/products?category=<id>``), via :mod:`scraper.woocommerce`
— Pokémon (term 86) and One Piece TCG (term 241), each *complete*. The
site-wide ``précommandes`` catch-all is still read as HTML, for the one thing
the Store API does not expose: the pre-order plugin's release text
(``.wpro-pre-order-shop-page`` — "Précommande, sortie prévue mi-Septembre").

2026-10-03: the first version read the Pokémon category as HTML, capped at
its 2 newest pages (36 of 388 products) to keep the request count down. That
left 338 Pokémon products — 16 of them in stock, among them JP displays — never
seen, and no older Pokémon product could ever fire BACK_IN_STOCK. The Store
API covers all 388 in 4 requests at ``per_page=100``, and One Piece's 67 in 1
(the HTML listing paid 4 at 18 a page), so full coverage now costs **6
requests/run** (1 précommandes + 4 + 1) against the 7 the capped version
paid.

Ids are unchanged: the HTML read ``data-product_id``, which is the same
WooCommerce post id the Store API returns as ``id`` (parent id for a variable
product, in both), so the existing state lines up product for product.

Availability. The shop runs the "PRENA – Product Pre-Orders for WooCommerce"
plugin. Its tell on the HTML loop is a ``pre-order`` class on the ``li``; on
the Store API its ``add_to_cart.text`` reads "Précommander dès maintenant".
Either mark makes the product a pre-order — never mere membership of the
``precommandes`` term or listing, which a shop forgets to clear after release;
``is_in_stock`` then decides whether it can be
ordered *now* (PREORDER) or is only announced (COMING_SOON) — the same split
the HTML loop button makes, since WooCommerce renders "Lire la suite" exactly
when the product is not purchasable-and-in-stock (measured 2026-10-03: 395/395
``is_in_stock: false`` items say "Lire la suite", 60/60 ``true`` items "Ajouter
au panier"). Sold-out products stay listed, so no ``absence_means_unavailable``.

Not Shopify: no ``throttle_group``/``impersonate`` — plain ``requests`` is
fine, no anti-bot challenge observed (see spec gotchas #7/#8).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

log = logging.getLogger(__name__)

IMG_URL_RE = re.compile(r"url\((.*?)\)")
PAGE_SIZE = 18  # the HTML loop's page size (précommandes listing)
# The précommandes catch-all held 12 products (1 page) at recon; 5 pages is
# 90 pre-orders, far beyond anything this shop has listed.
PRECOMMANDES_MAX_PAGES = 5

# `add_to_cart` is not in woocommerce.FIELDS; it carries the pre-order plugin's
# button label, so it is read as item["add_to_cart"] (never .get) — a dropped
# field must fail the site, not silently grade every pre-order as stock.
API_URL = (
    "https://masteryeti.fr/wp-json/wc/store/v1/products"
    "?category={category}&orderby=id&order=asc"
    "&per_page={page_size}&page={page}&_fields=" + FIELDS + ",add_to_cart"
)

# (Store API category term id, Game, category label). Term ids rather than
# slugs because those are what the 2026-10-03 audit verified (388 / 67
# products). The game is a property of the *request* — never re-read from the
# product's own categories (see the woocommerce-store-api-query-shape notes).
_API_LISTINGS = [
    (86, Game.POKEMON, "Pokémon"),
    (241, Game.ONE_PIECE, "One Piece TCG"),
]

# li class -> label, for the cross-game précommandes HTML listing.
CATEGORY_LABELS = {
    "product_cat-pokemon": "Pokémon",
    "product_cat-one-piece-tcg": "One Piece TCG",
}


@register
class MasterYeti(BaseScraper):
    name = "masteryeti"
    base_url = "https://masteryeti.fr"  # bare domain — www redirects here (gotcha #1)

    def fetch(self) -> Iterable[Product]:
        # Local to this call — no module-level mutable state (ADDING_A_SITE.md).
        preorders = {
            p.id: p
            for p in self._scrape_listing(
                f"{self.base_url}/categorie-produit/precommandes/",
                max_pages=PRECOMMANDES_MAX_PAGES,
            )
        }
        seen: set[str] = set()

        for category_id, game, label in _API_LISTINGS:
            for item in iter_products(
                self,
                API_URL,
                params={"category": category_id},
                strict=True,
                allow_empty=False,
                what=f"category={category_id}",
            ):
                product = self._parse_item(item, game, label, preorders)
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product

        # Pre-orders outside both game terms: other games (dropped by the
        # core's keyword gate), or a Pokémon/One Piece product the shop filed
        # under précommandes alone — which is why the listing stays cross-game.
        for pid, product in preorders.items():
            if pid not in seen:
                yield product

    # --- Store API ------------------------------------------------------------

    def _parse_item(
        self,
        item: dict,
        game: Game,
        label: str,
        preorders: dict[str, Product],
    ) -> Product | None:
        fields = parse_common_fields(item, self)
        if fields is None:
            return None
        listed = preorders.get(fields.id)
        # The pre-order plugin's own marks only — its tile class (read off the
        # précommandes listing) or its button label. Membership of the
        # précommandes listing or term is *not* one: a shop routinely forgets
        # to take a released product out of that category, and keying on it
        # would hold the product at PREORDER for good (RELEASED never fires).
        is_preorder = (
            listed is not None
            and listed.availability in (Availability.PREORDER, Availability.COMING_SOON)
        ) or "precommand" in normalize(item["add_to_cart"].get("text") or "")
        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            # The game label first: the shop's own term is spelled "Pokemon",
            # and the type words that follow ("Cartes à Collectionner",
            # "Classeur / Binder") are what deal typing reads.
            category=f"{label}, {fields.category}" if fields.category else label,
            price=fields.price,
            release=listed.release if listed is not None else None,
            availability=self._api_availability(item, is_preorder),
            image_url=fields.image_url,
        )

    @staticmethod
    def _api_availability(item: dict, is_preorder: bool) -> Availability:
        """Pre-order mark first, then ``is_in_stock`` decides orderability.

        A pre-order also reports ``is_in_stock: True`` while it can be
        ordered, so checking stock first would grade every open pre-order as
        IN_STOCK and PREORDER_OPEN could never fire.
        """
        orderable = bool(item["is_in_stock"])
        if is_preorder:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK

    # --- HTML (précommandes catch-all) -----------------------------------------

    def _scrape_listing(self, base_url: str, *, max_pages: int) -> Iterable[Product]:
        """Paginate through ``base_url`` and yield one Product per block.

        Page 1 has no ``/page/1/`` segment (bare listing URL); page N (N>=2)
        appends ``page/N/``. An empty listing is legitimate here — the shop can
        be between pre-orders.
        """
        for page in range(1, max_pages + 1):
            url = base_url if page == 1 else f"{base_url}page/{page}/"
            soup = self.soup(self.get(url))

            blocks = soup.select("li.product")
            if not blocks:
                return

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when a short page or no "next page" link (belt-and-suspenders).
            if len(blocks) < PAGE_SIZE or not soup.select_one("a.next.page-numbers"):
                return
        log.warning(
            "[%s] %s: page cap (%d) reached, listing truncated", self.name, base_url, max_pages
        )

    def _parse_block(self, block) -> Product | None:
        btn = block.select_one("div.bottom-product a.button")
        product_id = btn.get("data-product_id") if btn else None
        if not product_id:
            return None

        link = block.select_one("a.woocommerce-LoopProduct-link")
        title = block.select_one("h2.woocommerce-loop-product__title")
        if link is None or not link.get("href") or title is None:
            return None

        li_classes = block.get("class", [])
        btn_classes = btn.get("class", [])

        price_tag = block.select_one(
            "span.price ins .woocommerce-Price-amount"
        ) or block.select_one("span.price > .woocommerce-Price-amount")
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(".wpro-pre-order-shop-page")
        release = release_tag.get_text(strip=True) if release_tag else None

        image_url = None
        thumb = block.select_one("div.thumb-product")
        if thumb and thumb.get("style"):
            m = IMG_URL_RE.search(thumb["style"])
            if m:
                image_url = m.group(1).strip("'\"")

        category = next(
            (label for cls, label in CATEGORY_LABELS.items() if cls in li_classes), ""
        )

        return Product(
            id=str(product_id),
            name=title.get_text(strip=True),
            url=self.absolute(link["href"]),
            category=category,
            price=price,
            release=release,
            availability=self._availability(li_classes, btn_classes),
            image_url=image_url,
        )

    @staticmethod
    def _availability(li_classes: list[str], btn_classes: list[str]) -> Availability:
        """Derive availability from the loop add-to-cart button + pre-order tag.

        The controlling signal is the add-to-cart button's class, not the
        native WooCommerce ``instock``/``outofstock`` token — the pre-order
        plugin and WooCommerce's own purchasability gate are independent (see
        the spec's availability-mapping table).

        - Orderable button (carries ``add_to_cart_button`` — a plain simple
          product adds ``ajax_add_to_cart`` too, a variable product swaps it
          for "Choix des options" but keeps ``add_to_cart_button``):
          ``pre-order`` tag -> PREORDER (open), else -> IN_STOCK.
        - Not-orderable button ("Lire la suite"):
          ``pre-order`` tag -> COMING_SOON (announced, not yet open —
          inferred, not directly observed live; see spec's ⚠️ note), else
          -> OUT_OF_STOCK.
        """
        is_preorder_tag = "pre-order" in li_classes
        # Key on ``add_to_cart_button`` alone, not ``ajax_add_to_cart``: an
        # in-stock *variable* product renders ``add_to_cart_button`` + "Choix
        # des options" *without* the ajax class, yet is orderable. The
        # non-purchasable "Lire la suite" button lacks ``add_to_cart_button``
        # entirely, so this still separates orderable from not-orderable.
        orderable = "add_to_cart_button" in btn_classes

        if orderable:
            return Availability.PREORDER if is_preorder_tag else Availability.IN_STOCK
        return Availability.COMING_SOON if is_preorder_tag else Availability.OUT_OF_STOCK

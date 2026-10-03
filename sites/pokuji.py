"""Pokuji scraper — pre-orders plus the Pokémon / One Piece catalogue.

Plain WooCommerce (WordPress + Elementor "Loop Grid" widget), no browser-TLS
block encountered — no ``throttle_group`` / ``impersonate`` needed. HTML only:
the Store API answers, but ``robots.txt`` disallows ``/wp-json/``.

Three listings, deduplicated on the product id (first one wins):

1. **``/produits/precommandes/``** — the pre-order shelf, multi-TCG. Read
   first because it is where the pre-order *states* are legible: a
   ``preorder-soon`` stock line (announced, not open), a "Précommander"
   button, or a "Voir le produit" button that on this shelf is an open
   pre-order needing a variant pick.
2. **The Pokémon and One Piece archives**
   (``/produits/cartes-a-collectionner-tcg/{pokemon,one-piece}/``) — added
   2026-10-03. Until then only the pre-order shelf was read, which missed the
   whole in-stock catalogue (63 products, ~39 of them JP displays) and,
   contrary to what this docstring used to claim, the shop **does** retire a
   product from ``precommandes`` once it ships: on 2026-08-27 nine left it,
   five of them then in stock, frozen on their last pre-order snapshot — so
   the PREORDER -> IN_STOCK step (``RELEASED``) was never observable. On an
   archive "Voir le produit" means a variant pick on an ordinary product, so a
   product there is a pre-order only when it still carries the
   ``precommandes`` term.

**Reading only the orderable part of the archives.** The archives are sorted
*in stock first* (verified 2026-10-03: Pokémon page 1 all in stock, page 5
all sold out; One Piece page 1 switches to sold-out at item 18) and served
20 to a ~1 MB page — the full Pokémon archive is 14 pages, ~20 MB a run. So an
archive is read up to and including the first page that shows a sold-out
product: that page proves every orderable product has been served. Two
consequences, both deliberate:

- ``absence_means_unavailable`` is set: a product that sold out and slid past
  that page is not seen again, and must read ``OUT_OF_STOCK`` rather than keep
  its stale in-stock snapshot (which would also silence its restock). The
  contract that flag demands — complete or raise — is held: an archive page
  without products before any sold-out one has appeared raises, as does the
  page cap.
- The stock-first order is **checked, not assumed**: if an orderable product
  ever follows a sold-out one, the shop's sort has changed and the archive is
  read to its end instead (bounded by ``MAX_PAGES``).

The Elementor pagination bar is not used to find the end: it stops at page 5
("Suivant" greyed out) while page 6 still serves products. A page shorter
than the first one, or an empty one, is the end.

Multi-TCG store — no ``game_hint``; every Pokémon / One Piece title spells
its game out, and the category slugs folded into ``category`` repeat it.
Loose single cards ("Carte promo One Piece Luffy ST-30 – Japonais", the
``cartes-pokemon-a-lunite`` term) are dropped at the source.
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

PREORDER_LIST = "https://pokuji.fr/produits/precommandes/"
ARCHIVES = (
    "https://pokuji.fr/produits/cartes-a-collectionner-tcg/pokemon/",
    "https://pokuji.fr/produits/cartes-a-collectionner-tcg/one-piece/",
)

# Bound on pages per listing. The biggest, the Pokémon archive, is 14 pages
# read end to end (only in the sort-changed fallback); 3 in the normal case.
MAX_PAGES = 20

# Language terms → Product.language, so an import whose title does not say so
# ("Pokémon SV2D Clay Burst") is not read as French. Indonesian is not in the
# central heuristic's vocabulary at all.
_LANGUAGE_TERMS = {
    "pokemon-japonais": "jp", "one-piece-japonais": "jp",
    "pokemon-chinois": "cn", "pokemon-indonesien": "id",
    "one-piece-anglais": "en",
}

# A single card: a title that *starts* with the word "Carte" (singular) —
# "Carte promo One Piece Luffy ST-30", "Carte Promo One Piece Weekly Shonen
# Jump P-159". Not "Cartes Promos … Cardset" (a sealed set), not "Booster
# Promo Round 1 … – Carte promo …" (a pack), not "Display … + Carte promo".
_SINGLE_TITLE_RE = re.compile(r"^\s*carte\s", re.IGNORECASE)
_SINGLES_TERM = "cartes-pokemon-a-lunite"


@register
class Pokuji(BaseScraper):
    name = "pokuji"
    base_url = "https://pokuji.fr"          # apex — www redirects here
    # The archives are read only up to their first sold-out page (see module
    # docstring), so absence means "no longer orderable".
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for block in self._preorder_blocks():
            product = self._parse_block(block, preorder_shelf=True)
            if product is not None and product.id not in seen:
                seen.add(product.id)
                yield product
        for archive in ARCHIVES:
            for block in self._archive_blocks(archive):
                product = self._parse_block(block, preorder_shelf=False)
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product

    def _page(self, list_url: str, page: int) -> list:
        url = list_url if page == 1 else f"{list_url}page/{page}/"
        return self.soup(self.get(url)).select("div.e-loop-item.product")

    def _preorder_blocks(self) -> Iterable:
        """Every block on the pre-order shelf. It may legitimately be empty (a
        shop between releases): its pre-orders that are orderable also sit in
        an archive, so an empty shelf cannot mark them sold out."""
        first_size = None
        for page in range(1, MAX_PAGES + 1):
            blocks = self._page(PREORDER_LIST, page)
            yield from blocks
            if first_size is None:
                first_size = len(blocks)
            if not blocks or len(blocks) < first_size:
                return
        raise ValueError(f"{self.name}: {PREORDER_LIST} hit the {MAX_PAGES}-page cap")

    def _archive_blocks(self, list_url: str) -> Iterable:
        """An archive's blocks, up to the first page showing a sold-out product
        — or to the end if the in-stock-first order does not hold.

        Raises rather than return a partial list (``absence_means_unavailable``):
        an empty page before any sold-out product has appeared is a WAF page or
        a broken listing, never the end of a catalogue that always ends in
        sold-out products.
        """
        first_size = None
        seen_out_of_stock = False
        sorted_by_stock = True
        for page in range(1, MAX_PAGES + 1):
            blocks = self._page(list_url, page)
            if not blocks:
                if not seen_out_of_stock:
                    raise ValueError(
                        f"{self.name}: no products on page {page} of {list_url} "
                        "before any sold-out one"
                    )
                return
            for block in blocks:
                out = "outofstock" in block.get("class", [])
                if seen_out_of_stock and not out:
                    sorted_by_stock = False
                seen_out_of_stock = seen_out_of_stock or out
            yield from blocks
            if first_size is None:
                first_size = len(blocks)
            if len(blocks) < first_size:
                return
            if seen_out_of_stock and sorted_by_stock:
                return
        raise ValueError(f"{self.name}: {list_url} hit the {MAX_PAGES}-page cap")

    def _parse_block(self, block, preorder_shelf: bool = True) -> Product | None:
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
        terms = {
            c[len("product_cat-"):] for c in classes if c.startswith("product_cat-")
        }
        if _SINGLE_TITLE_RE.match(name) or _SINGLES_TERM in terms:
            return None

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

        languages = {_LANGUAGE_TERMS[t] for t in terms if t in _LANGUAGE_TERMS}

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            availability=self._availability(
                block, classes, preorder_shelf or "precommandes" in terms
            ),
            image_url=image_url,
            category=category,
            language=languages.pop() if len(languages) == 1 else None,
        )

    @staticmethod
    def _availability(block, classes, is_preorder_product: bool = True) -> Availability:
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
        if "instock" in classes or "onbackorder" in classes:
            btn = block.select_one("a.add_to_cart_button")
            btn_text = btn.get_text(strip=True) if btn else ""
            if "Précommander" in btn_text:
                return Availability.PREORDER
            # Substring, not equality: tolerate label decoration (trailing
            # space, emoji) so a genuinely released item isn't mislabeled.
            if "Ajouter au panier" in btn_text:
                return Availability.IN_STOCK
            # "Voir le produit" or no button: a variant/option pick is
            # required (e.g. language choice) before add-to-cart. On a
            # pre-order product that is still an open, orderable pre-order;
            # on an ordinary one (a JP display picked by language) it is
            # plain stock.
            if is_preorder_product:
                return Availability.PREORDER
            return Availability.IN_STOCK
        return Availability.UNKNOWN

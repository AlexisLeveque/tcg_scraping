"""FantasySphere scraper.

Two per-game category listings (Pokémon, One Piece), six sealed sub-categories
of the separate "Produits & Cartes en Japonais" tree, plus the site-wide
``/preorder`` listing. The category listings render an *identical*
``outofstock``/``rupture`` badge for two different situations — a plain
sold-out item and a pre-order that hasn't opened yet (or has re-closed) — so
the ``/preorder`` listing is fetched first to build the set of known pre-order
slugs, and every ``outofstock`` badge on a category page is classified against
that set: in the set -> ``COMING_SOON``, not in the set -> ``OUT_OF_STOCK``.

The ``/preorder`` page is fetched exactly once per run and its parsed blocks
are reused both to build that set and to yield its own products, keeping the
per-run request count at 15 (5 Pokémon pages + 3 One Piece pages + 6
Japanese sub-category pages + 1 ``/preorder`` page) rather than 16.

**The Japanese tree** (added 2026-10-03). ``/produits-cartes-en-japonais/`` is
not a child of either per-game listing, so its boxes were invisible: the
2026-10-03 audit found 25 Pokémon JP booster boxes (M4, M3, M1L orderable) and
11 One Piece JP ones (OP16 orderable) never tracked. Only its *sealed*
sub-categories are read — boxes, boosters, coffrets and decks for Pokémon,
boxes and boosters for One Piece — never the parents, whose binders, deck
boxes, playmats and sleeves are exactly the excess below. Every product from it
carries ``language="jp"`` (the tree *is* the language) and the game label of
its branch.

**Excluded classes** (also 2026-10-03). The two per-game listings mix sealed
product with ~120 graded cards and accessories (sleeves, portfolios, binders,
deck boxes, playmats). The listing block carries no category, so the title is
the only signal; :func:`is_excluded` matches whole tokens, and an accessory
word is overruled by a sealed-container word in the same title (a "Coffret
Collection Classeur" holds boosters). That scopes out a *class* the core cannot
tell apart — it is not a keyword gate, which stays ``filters.is_target``'s job.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

#: Bounds every listing walk. The largest listing (Pokémon) is 5 pages today;
#: the stop signal is a ``<link rel="next">`` the site could start emitting on
#: every page, and an out-of-range ``?page=`` silently re-serves page 1, so
#: without a cap that would loop for ever.
MAX_PAGES = 15

# Graded single cards: "[PSA 10 - Gem Mint] - Carte Gradée - …".
_GRADED_RE = re.compile(r"\bcartes? gradees?\b|\[\s*(?:psa|bgs|cgc|pca)\b")
# Accessories the shop shelves beside sealed product. Matched on the
# accent-stripped, lowercased title, whole tokens only.
_ACCESSORY_RE = re.compile(
    r"\b(?:proteges?[- ]cartes?|sleeves?|portfolios?|classeurs?|binders?"
    r"|pro[- ]?binders?|deck[- ]?box(?:es)?|playmats?|tapis de jeu"
    r"|sound loader|ultra pro)\b"
)
# A sealed-container word wins over an accessory word: "Coffret Collection
# Classeur" is a box of boosters that happens to ship with a binder.
_SEALED_RE = re.compile(
    r"\b(?:boosters?|coffrets?|coffre|displays?|etb|bundles?|tripacks?|blisters?|pokebox)\b"
)


def is_excluded(name: str) -> bool:
    """True for a graded card or an accessory — never a sealed product."""
    text = normalize(name)
    if _GRADED_RE.search(text):
        return True
    return bool(_ACCESSORY_RE.search(text)) and not _SEALED_RE.search(text)


@register
class FantasySphere(BaseScraper):
    name = "fantasysphere"
    base_url = "https://www.fantasysphere.net"

    _POKEMON_URL = "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/pokemon/"
    _ONE_PIECE_URL = (
        "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/one-piece-tcg/"
    )
    _PREORDER_URL = "https://www.fantasysphere.net/preorder"

    # The sealed sub-categories of the Japanese tree — see the module
    # docstring. ``(game label, url)``; every product here is Japanese.
    _JP_ROOT = "https://www.fantasysphere.net/produits-cartes-en-japonais"
    _JAPANESE_URLS: tuple[tuple[str, str], ...] = (
        ("Pokémon", f"{_JP_ROOT}/produits-pokemon-japonais/boites-de-booster-pokemon-japonaises/"),
        ("Pokémon", f"{_JP_ROOT}/produits-pokemon-japonais/booster-pokemon-japonais/"),
        ("Pokémon", f"{_JP_ROOT}/produits-pokemon-japonais/coffrets-pokemon-japonais/"),
        ("Pokémon", f"{_JP_ROOT}/produits-pokemon-japonais/deck-pokemon-japonais/"),
        ("One Piece", f"{_JP_ROOT}/one-piece-cg-japonais/one-piece-cg-japonais-boite-de-booster/"),
        ("One Piece", f"{_JP_ROOT}/one-piece-cg-japonais/one-piece-cg-japonais-booster/"),
    )

    def fetch(self) -> Iterable[Product]:
        # 1. Fetch /preorder ONCE and keep the parsed blocks — reused below both
        #    to build the pre-order slug set (for classifying category-page
        #    "outofstock" badges) and to yield its own products.
        preorder_items = list(self._paginate_blocks(self._PREORDER_URL))
        preorder_slugs = {slug for _, _, slug, _ in preorder_items}

        # 2. Yield /preorder's own products FIRST. A Pokémon/One Piece pre-order
        #    appears in both /preorder (category="", mixed games) and its per-game
        #    category listing. The runner dedupes by id keeping the *last*
        #    occurrence, so the category-listing pass below must run last for its
        #    richer representation to win — correct per-game category, plus the
        #    category page's authoritative stock badge (a re-stocked item still
        #    shows "outofstock" on /preorder but IN_STOCK on its category page).
        for block, a, slug, badge in preorder_items:
            yield from self._keep(
                self._parse_block(block, a, slug, badge, preorder_slugs, category_label=None)
            )

        # 3. Walk each per-game category listing, classifying with that set,
        #    then the Japanese tree's sealed sub-categories.
        listings = [
            ("Pokémon", self._POKEMON_URL, None),
            ("One Piece", self._ONE_PIECE_URL, None),
        ] + [(label, url, "jp") for label, url in self._JAPANESE_URLS]
        for category_label, url, language in listings:
            for block, a, slug, badge in self._paginate_blocks(url):
                yield from self._keep(
                    self._parse_block(
                        block, a, slug, badge, preorder_slugs, category_label, language
                    )
                )

    @staticmethod
    def _keep(product: Product) -> Iterable[Product]:
        """Yield ``product`` unless it is a graded card or an accessory."""
        if not is_excluded(product.name):
            yield product

    def _paginate_blocks(self, list_url: str):
        """Paginate ``list_url``, yielding ``(block, a, slug, badge)`` per product.

        ``a`` is the resolved product-name anchor, passed through so
        ``_parse_block`` queries the DOM once per product. Stops after a page with
        no ``<link rel="next">`` — requesting a page past the real last page
        silently re-serves page 1, so an empty-page or page-count heuristic would
        loop forever.
        """
        for page in range(1, MAX_PAGES + 1):
            url = list_url if page == 1 else f"{list_url}?page={page}"
            html = self.get(url)
            soup = self.soup(html)
            for block in soup.select("article.product-item-list"):
                extracted = self._extract(block)
                if extracted is not None:
                    yield extracted
            if not soup.select_one('link[rel="next"]'):
                return
        logger.warning(
            "[%s] %s hit the %d-page cap; results may be truncated",
            self.name, list_url, MAX_PAGES,
        )

    @staticmethod
    def _extract(block):
        """Pull ``(block, a, slug, badge)`` from a product block, or ``None``.

        Returns ``None`` to skip a block with no name anchor or no derivable
        slug. ``badge`` is the listing label's *last* class
        (``outofstock``/``preorder``/``new``/``promo``), or ``None`` when there
        is no label. Kept static and pure so the offline tests can drive the real
        extraction against a fixture without an HTTP client.
        """
        a = block.select_one(".product-item-name a")
        href = a.get("href") if a else None
        if not href:
            return None
        slug = href.rstrip("/").rsplit("/", 1)[-1]
        if not slug:
            return None
        label = block.select_one(".product-item-label")
        # A present-but-empty class="" yields [] (not the get() default), so
        # guard with `or None` rather than indexing a possibly-empty list.
        classes = (label.get("class") if label else None) or None
        badge = classes[-1] if classes else None
        return block, a, slug, badge

    def _parse_block(
        self,
        block,
        a,
        slug: str,
        badge: str | None,
        preorder_slugs: set[str],
        category_label: str | None,
        language: str | None = None,
    ) -> Product:
        # The visible link text is hard-truncated (~64 chars); the `title`
        # attribute always carries the untruncated name.
        name = a.get("title") or a.get_text(strip=True)
        href = a["href"]

        price_tag = block.select_one(
            ".product-item-prices-wrapper .product-item-price.promo"
        ) or block.select_one(".product-item-prices-wrapper .product-item-price")
        price = price_tag.get_text(strip=True) if price_tag else None

        img = block.select_one("img.product-image")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        availability = self._availability(badge, slug, preorder_slugs)

        return Product(
            id=slug,
            name=name,
            url=self.absolute(href),
            price=price,
            availability=availability,
            image_url=image_url,
            category=category_label or "",
            language=language,
        )

    @staticmethod
    def _availability(
        badge: str | None, slug: str, preorder_slugs: set[str]
    ) -> Availability:
        """Map a listing badge to Availability, disambiguating "outofstock".

        - `preorder` ("précommande") anywhere -> PREORDER (open, orderable now).
        - `outofstock` ("rupture") for a slug also seen on /preorder -> COMING_SOON
          (pre-order announced, not yet orderable).
        - `outofstock` for any other slug -> OUT_OF_STOCK (plain sold-out item).
        - no badge (or `new`/`promo`) -> IN_STOCK.
        """
        if badge == "preorder":
            return Availability.PREORDER
        if badge == "outofstock":
            return Availability.COMING_SOON if slug in preorder_slugs else Availability.OUT_OF_STOCK
        return Availability.IN_STOCK

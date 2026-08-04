"""FantasySphere scraper.

Two per-game category listings (Pokémon, One Piece) plus the site-wide
``/preorder`` listing. The category listings render an *identical*
``outofstock``/``rupture`` badge for two different situations — a plain
sold-out item and a pre-order that hasn't opened yet (or has re-closed) — so
the ``/preorder`` listing is fetched first to build the set of known pre-order
slugs, and every ``outofstock`` badge on a category page is classified against
that set: in the set -> ``COMING_SOON``, not in the set -> ``OUT_OF_STOCK``.

The ``/preorder`` page is fetched exactly once per run and its parsed blocks
are reused both to build that set and to yield its own products, keeping the
per-run request count at 9 (5 Pokémon pages + 3 One Piece pages + 1
``/preorder`` page) rather than 10.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class FantasySphere(BaseScraper):
    name = "fantasysphere"
    base_url = "https://www.fantasysphere.net"

    _POKEMON_URL = "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/pokemon/"
    _ONE_PIECE_URL = (
        "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/one-piece-tcg/"
    )
    _PREORDER_URL = "https://www.fantasysphere.net/preorder"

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
            yield self._parse_block(block, a, slug, badge, preorder_slugs, category_label=None)

        # 3. Walk each per-game category listing, classifying with that set.
        for category_label, url in (
            ("Pokémon", self._POKEMON_URL),
            ("One Piece", self._ONE_PIECE_URL),
        ):
            for block, a, slug, badge in self._paginate_blocks(url):
                yield self._parse_block(block, a, slug, badge, preorder_slugs, category_label)

    def _paginate_blocks(self, list_url: str):
        """Paginate ``list_url``, yielding ``(block, a, slug, badge)`` per product.

        ``a`` is the resolved product-name anchor, passed through so
        ``_parse_block`` queries the DOM once per product. Stops after a page with
        no ``<link rel="next">`` — requesting a page past the real last page
        silently re-serves page 1, so an empty-page or page-count heuristic would
        loop forever.
        """
        page = 1
        while True:
            url = list_url if page == 1 else f"{list_url}?page={page}"
            html = self.get(url)
            soup = self.soup(html)
            for block in soup.select("article.product-item-list"):
                extracted = self._extract(block)
                if extracted is not None:
                    yield extracted
            if not soup.select_one('link[rel="next"]'):
                break
            page += 1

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

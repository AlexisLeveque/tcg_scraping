"""Givet-Jouer scraper (givet-jouer.com — Odoo 18 website_sale eCommerce).

Two hardcoded parent-category listings (Pokémon, One Piece), each paginated
through Odoo's ``/page/N`` path until the pager stops offering a next page
(capped at ``MAX_PAGES``).

2026-10-03: the shop moved to the Odoo 18 theme, which silently broke every
selector the first version relied on (``td.oe_product`` became
``div.oe_product``, ``a[itemprop=name]`` and ``span.o_ribbon`` disappeared,
the cart link became a ``button``) *and* stopped honouring ``?ppg=100`` — a
category is now 20 tiles a page. The scraper yielded nothing, without a single
warning, for at least six weeks. Hence the guard in :meth:`_scrape_listing`:
an empty *first* page raises, so the next redesign alarms instead.

Availability is derived from two independent per-tile signals: the
``span.o_ribbons`` badge text and the presence of the "Ajouter au panier"
button, which is only rendered when the product is actually orderable right
now. A ribbon of "Précommande" without a cart button is an *announced*
pre-order (``COMING_SOON``), not yet an *open* one (``PREORDER``) — see
specs/givet.md for the full mapping table and rationale.

The product id is the Odoo ``product.template`` id that ends the product URL
(``/shop/<category>/<slug>-7604``). The old theme's URLs ended the same way
(``/shop/<slug>-7604?category=20``), so ids are unchanged across the redesign
and the existing state still lines up product for product.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)(?:\?|$)")

# Odoo serves 20 tiles a page and ignores ``ppg``; on 2026-10-03 Pokémon was 3
# pages (55 products) and One Piece 2. Ten pages is ~4x headroom — enough that
# hitting it means something is looping, not that the shop grew.
MAX_PAGES = 10

logger = logging.getLogger(__name__)


@register
class Givet(BaseScraper):
    name = "givet"
    base_url = "https://www.givet-jouer.com"

    # Each parent category page already aggregates every sub-category (set/
    # expansion) for that game — no per-set requests needed.
    _listings = [
        (
            "/shop/category/jeux-de-cartes-a-collectionner-pokemon-20",
            Game.POKEMON,
        ),
        (
            "/shop/category/jeux-de-cartes-a-collectionner-one-piece-313",
            Game.ONE_PIECE,
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game in self._listings:
            yield from self._scrape_listing(path, game)

    def _scrape_listing(self, path: str, game: Game) -> Iterable[Product]:
        """Walk ``path``, ``path/page/2``… until the pager has no next page."""
        for page in range(1, MAX_PAGES + 1):
            page_path = path if page == 1 else f"{path}/page/{page}"
            soup = self.soup(self.get(self.absolute(page_path)))

            blocks = soup.select("div.oe_product")
            if not blocks:
                # An empty first page is a redesign or a renamed category, not
                # an empty shop — the 2026 theme change returned 0 products for
                # six weeks without anyone noticing. Raise so it alarms.
                if page == 1:
                    raise ValueError(
                        f"no products on the first page of {page_path} — the "
                        "category URL or the product-tile markup is probably stale"
                    )
                return

            for block in blocks:
                product = self._parse_block(block, game)
                if product is not None:
                    yield product

            if not self._has_page(soup, path, page + 1):
                return
        logger.warning(
            "[%s] hit the %d-page cap on %s; results may be truncated",
            self.name, MAX_PAGES, path,
        )

    @staticmethod
    def _has_page(soup, path: str, page: int) -> bool:
        """Does the pager link to ``path/page/<page>``?

        Read off the pager's hrefs rather than the "Suivant" label, which on
        the last page is still rendered — just without an ``href``.
        """
        target = f"{path}/page/{page}"
        return any(
            a.get("href", "").split("?", 1)[0] == target
            for a in soup.select("ul.pagination a[href]")
        )

    def _parse_block(self, block, game: Game) -> Product | None:
        title_tag = block.select_one("h2.o_wsale_products_item_title a")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = title_tag.get_text(" ", strip=True)

        price_tag = block.select_one("span.oe_currency_value")
        price = f"{price_tag.get_text(strip=True)} €" if price_tag else None

        ribbon_tag = block.select_one("span.o_ribbons")
        ribbon = ribbon_tag.get_text(strip=True) if ribbon_tag else ""
        # The wishlist heart is always rendered; the cart button only when the
        # product can be added to the cart right now.
        cart_present = (
            block.select_one('.o_wsale_product_btn [aria-label="Ajouter au panier"]')
            is not None
        )

        img_tag = block.select_one("img.oe_product_image_img") or block.select_one("img")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category="Pokémon" if game == Game.POKEMON else "One Piece",
            price=price,
            availability=self._availability(price, ribbon, cart_present),
            image_url=image_url,
        )

    @staticmethod
    def _availability(
        price: str | None, ribbon: str, cart_present: bool
    ) -> Availability:
        """Derive availability from the ribbon badge and cart-button presence.

        Mapping (per site spec, checked in this order):

        - No price at all → ``COMING_SOON`` (defensive fallback; not observed
          live on this site, kept for parity with other sites).
        - Ribbon contains "précommande" and cart button present → ``PREORDER``
          (pre-order open — orderable now).
        - Ribbon contains "précommande" and cart button absent → ``COMING_SOON``
          (pre-order announced but not yet orderable).
        - Any other ribbon (or none) and cart button present → ``IN_STOCK``.
        - Any other ribbon (or none) and cart button absent → ``OUT_OF_STOCK``.
        """
        if not price:
            return Availability.COMING_SOON
        # Accent/case-insensitive substring match (per filters.normalize), so a
        # ribbon wording variant ("Précommandes", extra text) can't silently
        # disable PREORDER detection — the whole point of this site.
        is_preorder = "precommande" in normalize(ribbon)
        if is_preorder:
            return Availability.PREORDER if cart_present else Availability.COMING_SOON
        return Availability.IN_STOCK if cart_present else Availability.OUT_OF_STOCK

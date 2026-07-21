"""DestockTCG scraper.

Two dedicated, single-game category listings (``.../pokemon/`` and
``.../one-piece-card-game/``) already aggregate every sub-category for their
game (boosters, displays, ETBs, coffrets, decks, accessories, imports…), so
no per-sub-category page or the site-wide ``/preorder`` feed needs to be
fetched separately — see specs/destocktcg.md "Request budget" for the full
justification.

The listing markup carries no per-block category/breadcrumb text, and many
product names (generic sleeve/protector accessories) don't mention
"pokemon"/"one piece" at all, so ``category`` is hardcoded per listing URL
rather than derived from the name — otherwise those accessory items would be
silently dropped by the engine's keyword filter (mirrors the
masterset/konobacards/hitndrop pattern).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PRODUCT_ID_RE = re.compile(r"-(\d+)$")

# Hard ceiling on pages. The Pokémon listing is 6 pages today (265 products at
# a fixed 52/page) so this is generous headroom — but it is a *correctness*
# guard, not just belt-and-braces: this site clamps an out-of-range page rather
# than erroring. `?page=99` answers 200 with page 1's 52 products AND still
# renders the "Page suivante" link, so neither of the loop's stop conditions
# (no blocks / no next link) can fire past the end. The only reason the loop
# terminates today is that the last page happens to be partial; a catalogue
# that lands on an exact multiple of 52 would spin forever, re-fetching page 1
# every 5 minutes under cron. Same guard, same reason, as scraper/shopify.py.
MAX_PAGES = 15


@register
class DestockTCG(BaseScraper):
    name = "destocktcg"
    base_url = "https://www.destocktcg.fr"

    _listings = [
        ("Pokémon", "https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/pokemon/"),
        (
            "One Piece",
            "https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/one-piece-card-game/",
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for category, list_url in self._listings:
            yield from self._scrape_listing(category, list_url)

    def _scrape_listing(self, category: str, list_url: str) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per block."""
        for page in range(1, MAX_PAGES + 1):
            url = list_url if page == 1 else f"{list_url}?page={page}"
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("article.product-item-list")
            if not blocks:
                # Running past the last page is normal; an empty *first* page is
                # not. A renamed category URL redirects to a 200 catalogue shell
                # rather than 404ing, so returning quietly here would drop this
                # retailer from coverage with no exception — no alarm, and a
                # still-green status line. Raise so the runner's debounced alarm
                # fires instead (mirrors sites/hasardludique.py).
                if page == 1:
                    raise ValueError(
                        f"no products on the first page of {list_url} — the listing "
                        "URL or the product-block markup is probably stale"
                    )
                return

            for block in blocks:
                product = self._parse_block(block, category)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link (note the lowercase
            # "suivante" here, unlike UltraJeux's "Page Suivante").
            if not soup.select_one('a[title="Page suivante"]'):
                return
        logger.warning(
            "[%s] hit the %d-page cap on %s; results may be truncated",
            self.name, MAX_PAGES, list_url,
        )

    def _parse_block(self, block, category: str) -> Product | None:
        info = block.select_one("div.product-item-info")
        if info is None:
            return None
        name_a = info.select_one("div.product-item-name a")
        if not name_a:
            return None
        href = name_a.get("href", "")

        # The stable id lives on the wishlist button's data-product-id, with
        # the URL's trailing "-<id>" segment as a fallback. Do NOT use the
        # info div's own "product-item-info_N" id — that's a per-page
        # positional counter (1..52) that resets every page, not the product
        # id (two different products on two different pages can share it).
        wishlist_btn = info.select_one("button.btn-wishlist[data-product-id]")
        product_id = (
            wishlist_btn["data-product-id"] if wishlist_btn else self._extract_id(href)
        )
        if not product_id:
            return None

        name = name_a.get_text(strip=True)

        label = info.select_one("span.product-item-label")
        label_class = (
            next((c for c in (label.get("class") or []) if c != "product-item-label"), None)
            if label
            else None
        )

        # Availability is derived from the *raw* price — the "0 €" placeholder is
        # this site's not-yet-orderable signal — but the placeholder must not
        # travel on as if it were a price: scraper/diff.py's `_has_price` accepts
        # "0 €" as real, so emitting it would (a) show "Prix : 0 €" in the Discord
        # embed and (b) turn the moment a pre-order gets its price into a
        # PRICE_CHANGED that `is_non_drop_price_change` then suppresses as a rise,
        # instead of the PRICE_APPEARED that should alert. None restores that.
        raw_price = self._parse_price(info)
        availability = self._availability(label_class, raw_price)
        price = None if self._is_zero_price(raw_price) else raw_price

        img = info.select_one("img.product-image")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=None,  # only present on the product detail page, not scraped
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(url: str) -> str | None:
        m = PRODUCT_ID_RE.search(url)
        return m.group(1) if m else None

    @staticmethod
    def _parse_price(info) -> str | None:
        """Extract the displayed (possibly discounted) price from a product block.

        Two structures are documented in the site spec:

        1. One plain ``span.product-item-price`` (no extra class) — its text
           *is* the price (including the "0 €" not-yet-orderable placeholder).
        2. Discounted: ``span.product-item-price.promo`` (after-discount,
           payable price) and ``span.product-item-price.base`` (crossed-out
           original — ignored). Check ``.promo`` first.
        """
        promo = info.select_one("span.product-item-price.promo")
        if promo:
            return promo.get_text(strip=True)
        plain = info.select_one("span.product-item-price:not(.base)")
        return plain.get_text(strip=True) if plain else None

    @staticmethod
    def _is_zero_price(price: str | None) -> bool:
        """True when ``price`` is missing or the "0 €" not-yet-orderable placeholder.

        The price element is always present on this site (unlike UltraJeux,
        where the placeholder replaces the price span entirely) — the check
        is on the *text*, stripped of everything but digits.
        """
        if not price:
            return True
        digits = re.sub(r"[^\d]", "", price)
        return digits == "" or int(digits) == 0

    @classmethod
    def _availability(cls, label_class: str | None, price: str | None) -> Availability:
        """Derive availability from the stock badge and the price value.

        - ``outofstock`` badge ("en réassort") → OUT_OF_STOCK
        - ``preorder`` badge ("précommande") + price is exactly "0 €"
          → COMING_SOON (announced, not orderable yet — a notify-me button,
          no add-to-cart, on the product detail page)
        - ``preorder`` badge + a real, non-zero price → PREORDER (orderable
          now; forward-looking — no current Pokémon/One Piece product is in
          this state, but the next one that opens should flip COMING_SOON ->
          PREORDER and fire the PREORDER_OPEN event)
        - No badge (or the unrelated ``promo`` discount badge) + real price
          → IN_STOCK
        - No badge + "0 €" (not observed, treated defensively) → COMING_SOON
        """
        if label_class == "outofstock":
            return Availability.OUT_OF_STOCK
        if label_class == "preorder":
            return Availability.COMING_SOON if cls._is_zero_price(price) else Availability.PREORDER
        return Availability.COMING_SOON if cls._is_zero_price(price) else Availability.IN_STOCK

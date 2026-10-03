"""PlazaTCG scraper (PrestaShop, server-rendered HTML).

One category listing per game, 12 products a page (``resultsPerPage`` / ``n``
are ignored by the shop), followed until the page no longer carries a
``rel="next"`` link. Sold-out products stay listed, so absence is not a signal.

The visible tile title is truncated at ~64 characters and loses the trailing
language ("- Français" / "- Japonais"), so the name is read from the thumbnail's
``alt``, which holds it whole.

Availability: ``li.product-flag.out_of_stock`` means sold out; otherwise the
add-to-cart button means orderable. The Advance Preorder module adds a hidden
``input.pre_order_time_limit`` (value = release datetime): with the button it
is a ``PREORDER``, sold out (or behind the "INDISPONIBLE" ``a.btn.unavailable``
button) it is ``COMING_SOON`` (so the flip to orderable fires PREORDER_OPEN).
A limit already in the past is ignored, so a released product can fire
RELEASED rather than stay a pre-order for ever. The Pokémon / One Piece
variant of that markup was inferred from a Riftbound pre-order at recon time,
not observed.

``category`` is the game word plus the URL's shelf segment (``display``,
``etb``, ``coffret``…), which names the type — except the shelves that name
none or two: ``tripack-duopack`` would make every Duopack read as 3 boosters
(deals.pack_count checks "tripack" first) and flag a false 🔥 deal.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import datetime

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# (game, display word put in ``category``, listing path)
LISTINGS: list[tuple[Game, str, str]] = [
    (Game.POKEMON, "Pokémon", "/3-pokemon"),
    (Game.ONE_PIECE, "One Piece", "/5-one-piece"),
]

# 6 pages today for Pokémon; a runaway guard, not a target.
MAX_PAGES = 15

# A dash-separated title segment that names a single card marks a promo
# single ("Carte - One Piece – Luffy …", "One Piece - Carte Promo - …",
# "… - Promo Card - …"). Whole segment only: "Display 36 Cartes" or "Coffret
# Carte Promo" inside a sealed title does not match.
_SEGMENT_SPLIT_RE = re.compile(r"\s+[-–—]\s+")
_PROMO_SEGMENT_RE = re.compile(r"^(?:cartes?(?:\s+promo)?|promo\s+cards?)$", re.I)

# URL shelf segments that name no single product type.
CATEGORY_NOISE = frozenset(
    {"tripack-duopack", "autre", "accueil", "pokemon", "one-piece"}
)


def _now() -> datetime:
    """Indirection so tests can pin the clock."""
    return datetime.now()


@register
class PlazaTcg(BaseScraper):
    name = "plazatcg"
    base_url = "https://plazatcg.com"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for game, label, path in LISTINGS:
            for page in range(1, MAX_PAGES + 1):
                url = self.base_url + path + ("" if page == 1 else f"?page={page}")
                soup = self.soup(self.get(url))
                blocks = soup.select("article.product-miniature")
                has_next = (
                    soup.select_one("a.next.js-search-link:not(.disabled)") is not None
                )
                if not blocks:
                    if page == 1:
                        # An emptied category is not a broken site: the other
                        # game still scrapes, and a site returning nothing at
                        # all is the runner's EmptyCatalogue.
                        logger.warning("[%s] no products on %s", self.name, url)
                        break
                    # An empty page the previous one linked to: a truncated
                    # catalogue must not be read as a complete one.
                    raise RuntimeError(f"plazatcg: no products on {url}")
                for block in blocks:
                    product = self._parse_block(block, game, label)
                    if product is None or product.id in seen:
                        continue
                    seen.add(product.id)
                    yield product
                if not has_next:
                    break
            else:
                logger.warning(
                    "[%s] %s hit the %d-page cap; listing may be truncated",
                    self.name, path, MAX_PAGES,
                )

    def _parse_block(self, block, game: Game, label: str) -> Product | None:
        product_id = block.get("data-id-product")
        thumb = block.select_one("a.product-thumbnail")
        if not product_id or thumb is None or not thumb.get("href"):
            return None
        img = thumb.select_one("img")
        title_a = block.select_one(".product-title a")
        name = (img.get("alt") or "").strip() if img else ""
        if not name and title_a:
            name = title_a.get_text(strip=True)
        if not name or self._is_promo_card(name):
            return None

        url = self.absolute(thumb["href"])
        segments = url.split("/")
        segment = segments[3] if len(segments) > 4 else ""
        category = label if not segment or segment in CATEGORY_NOISE else f"{label} {segment}"

        price_tag = block.select_one(".product-price-and-shipping .price")
        price = " ".join(price_tag.get_text().split()) if price_tag else None

        pre = block.select_one("input.pre_order_time_limit")
        release = (pre.get("value") or "").strip() or None if pre else None
        preorder = pre is not None and not self._limit_passed(release)
        sold_out = (
            block.select_one(".product-flag.out_of_stock") is not None
            or block.select_one("a.btn.unavailable") is not None
        )
        has_cart = block.select_one("button.add-to-cart") is not None

        return Product(
            id=product_id,
            name=name,
            url=url,
            price=price or None,
            release=release,
            availability=self._availability(preorder, sold_out, has_cart),
            image_url=self.absolute(img["src"]) if img and img.get("src") else None,
            category=category,
            game=game,
        )

    @staticmethod
    def _limit_passed(value: str | None) -> bool:
        """True when the pre-order limit is a parseable datetime in the past."""
        try:
            return datetime.strptime(value or "", "%Y-%m-%d %H:%M:%S") <= _now()
        except ValueError:
            return False

    @staticmethod
    def _is_promo_card(name: str) -> bool:
        return any(
            _PROMO_SEGMENT_RE.match(s.strip()) for s in _SEGMENT_SPLIT_RE.split(name)
        )

    @staticmethod
    def _availability(preorder: bool, sold_out: bool, has_cart: bool) -> Availability:
        if sold_out:
            return Availability.COMING_SOON if preorder else Availability.OUT_OF_STOCK
        if has_cart:
            return Availability.PREORDER if preorder else Availability.IN_STOCK
        # Neither flag nor button: a markup change, not a proven sell-out.
        return Availability.UNKNOWN

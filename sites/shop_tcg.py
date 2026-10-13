"""Shop-TCG scraper (shop-tcg.fr) — WiziShop server-rendered HTML.

The shop moved from WooCommerce to WiziShop on 2026-10-12 (same family as
``lesdesgivres``). Three requests per run, no detail pages — unlike
lesdesgivres, the listing tile carries the stock: its button is
``prod__btn--addCart`` ("Ajouter au panier") or ``prod__btn--disabled``
("Stock épuisé").

* ``/pokemon/`` and ``/one-piece/`` are yielded; the game comes from the
  listing, not the title, and is put in ``category``. Parent categories already
  include their children, so subcategories are not fetched.
* ``/precommandes/`` is fetched only to build the set of pre-order ids and is
  never yielded (its tiles are mostly other games). A pre-order id with an
  orderable button is PREORDER, a disabled one COMING_SOON; any other tile is
  IN_STOCK / OUT_OF_STOCK. Sold-out products stay listed, so
  ``absence_means_unavailable`` is off.

Ids are prefixed ``w``: the replatform reused small integers, and the old
WooCommerce ids still sit in ``history.db`` under this site.

Single promo cards (``/one-piece/`` carries three) are dropped as a class —
the core cannot tell them from sealed product, and the scope is sealed only.
The shop titles every one "Carte promo …", so the gate is a title that *leads*
with "Carte"/"Single" — sealed titles lead with their container.
``filters.is_card_product`` is not used: it also drops the sealed "Set promo"
boxes and the Chopper's 1 Collector ("avec carte promo").
Each listing is followed through ``link[rel=next]`` up to a hard page cap.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# listing path -> word put in ``category`` (carries the game)
LISTINGS: dict[str, str] = {
    "/pokemon/": "Pokemon",
    "/one-piece/": "One Piece",
}
PREORDER_PATH = "/precommandes/"

# Safety cap on pagination (each listing fits one page today).
MAX_PAGES = 10

RELEASE_RE = re.compile(r"Sortie (\d{4}-\d{2}-\d{2})")

# A single promo card: the shop's own title convention for the class.
SINGLE_CARD_RE = re.compile(r"^(?:carte|single)\b", re.IGNORECASE)


@register
class ShopTcg(BaseScraper):
    name = "shop-tcg"
    base_url = "https://www.shop-tcg.fr"

    def fetch(self) -> Iterable[Product]:
        preorder_ids = {id_ for id_, _ in self._tiles(self.absolute(PREORDER_PATH))}
        if not preorder_ids:
            # Legitimate only if the shop has no pre-order at all (it lists
            # every game's there, 16 today) — otherwise each pre-order reads
            # as plain stock this run, so leave a trace.
            logger.warning("[%s] %s parsed to 0 tiles", self.name, PREORDER_PATH)
        seen: set[str] = set()
        for path, label in LISTINGS.items():
            tiles = list(self._tiles(self.absolute(path)))
            if not tiles:
                # The empty-catalogue guard only sees the site's total, so a
                # whole game going blank (renamed category, wrong page) would
                # otherwise freeze its snapshots without a red board.
                raise RuntimeError(f"{path} parsed to 0 tiles")
            for id_, block in tiles:
                if id_ in seen:
                    continue
                product = self._parse_block(block, id_, label, id_ in preorder_ids)
                if product is None:
                    continue
                seen.add(id_)
                yield product

    def _tiles(self, url: str) -> Iterable[tuple[str, object]]:
        """Yield ``(raw id_prod, tile)`` over every page of one listing."""
        listing = url
        for _ in range(MAX_PAGES):
            soup = self.soup(self.get(url))
            for block in soup.select("article.prod__article"):
                id_input = block.select_one("input[name=id_prod]")
                if id_input and id_input.get("value"):
                    yield id_input["value"], block
            nxt = soup.select_one("link[rel=next]")
            if not nxt or not nxt.get("href"):
                return
            url = self.absolute(nxt["href"])
        logger.warning("[%s] %s hit the %d-page cap", self.name, listing, MAX_PAGES)

    def _parse_block(
        self, block, raw_id: str, label: str, in_preorders: bool
    ) -> Product | None:
        link = block.select_one("a.prod__link")
        if not link or not link.get("href"):
            return None
        title = block.select_one(".prod__name__title")
        name = (title.get_text(strip=True) if title else link.get("title", "")).strip()
        if not name or SINGLE_CARD_RE.match(name):
            return None

        price = None
        strong = block.select_one(".prod__price__cur strong")
        if strong:
            amount = (strong.find(string=True, recursive=False) or "").strip()
            if amount:
                price = f"{amount} €"

        img = block.select_one("img.prod__img")
        # data-pin-media is the full image regardless of lazy-loading; a
        # data: placeholder in src is never a URL worth recording.
        image_url = None
        if img:
            for attr in ("data-pin-media", "data-src", "src"):
                value = img.get(attr)
                if value and not value.startswith("data:"):
                    image_url = value
                    break

        m = RELEASE_RE.search(name)
        return Product(
            id=f"w{raw_id}",
            name=name,
            url=self.absolute(link["href"]),
            category=label,
            price=price,
            release=m.group(1) if m else None,
            availability=self._availability(block, in_preorders),
            image_url=image_url,
        )

    @staticmethod
    def _availability(block, in_preorders: bool) -> Availability:
        if block.select_one("button.prod__btn--addCart"):
            orderable = True
        elif block.select_one("button.prod__btn--disabled"):
            orderable = False
        else:
            return Availability.UNKNOWN
        if in_preorders:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK

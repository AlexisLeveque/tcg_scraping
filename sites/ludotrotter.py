"""Ludotrotter scraper (ludotrotter.com) — PrestaShop (theme "ludobird"), server-rendered HTML.

Replaces the WooCommerce ``ludotrotter.fr`` scraper (the shop replatformed). One
category per game, so the listing decides the game; ``article.product-miniature``
tiles, 12 a page, paged with ``<listing>?page=N``. An out-of-range page is an empty
200, so the loop stops on the "Affichage a-b de T article(s)" counter (``b >= T``),
never on an empty page (a missing counter falls back on the page size, and a page
the counter promised that comes back bare raises). ``resultsPerPage`` is not sent.

Replatform: before the first run on this code, the old ``state/ludotrotter.json``
(WooCommerce ids) must be moved aside so the run seeds silently.

Ids are prefixed ``ps``: the old WooCommerce ids were bare integers that can collide
with PrestaShop's in history.db.

Availability is read off the tile: the add-to-cart button means orderable; a
"Rupture de stock" badge (``li.badge.out_of_stock``) without the button is
``OUT_OF_STOCK``; with the button it is a backorder, read as ``PREORDER``. A tile
with neither (a product with combinations, "Voir détails") stays orderable. Sold-out products
stay listed, so no ``absence_means_unavailable``.

UNVERIFIED: no pre-order was listed at recon time (2026-12-13). The rule below — a
"précommande" badge/tile text (accent-insensitive), cart ⇒ ``PREORDER``, no cart ⇒
``COMING_SOON`` — is a guess from PrestaShop conventions; re-check on the next set.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# Safety cap per listing (each is one page today).
MAX_PAGES = 5
# Tiles per page (PrestaShop default here); only used when the counter is missing.
PAGE_SIZE = 12
COUNTER_RE = re.compile(r"Affichage\s+(\d+)\s*-\s*(\d+)\s+de\s+(\d+)")
PRICE_RE = re.compile(r"\d[\d\s.]*,\d{2}\s*€")

# (listing path, game, game word put in ``category``).
LISTINGS: list[tuple[str, Game, str]] = [
    ("/20-cartes-a-collectionner-pokemon", Game.POKEMON, "Pokémon"),
    ("/19-cartes-a-collectionner-one-piece-card-game", Game.ONE_PIECE, "One Piece"),
]


def _amount(price: str) -> float:
    """``"1 234,50 €"`` -> 1234.5, for picking the lowest displayed amount."""
    return float(re.sub(r"[^\d,]", "", price).replace(",", "."))


def _fold(text: str) -> str:
    """Lower-case and strip accents, for the pre-order wording check."""
    nfd = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in nfd if not unicodedata.combining(c))


@register
class Ludotrotter(BaseScraper):
    name = "ludotrotter"
    base_url = "https://ludotrotter.com"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for path, game, game_word in LISTINGS:
            for product in self._scrape_listing(path, game, game_word):
                # A product inserted mid-run can repeat across a page boundary.
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _scrape_listing(self, path: str, game: Game, game_word: str) -> Iterable[Product]:
        listing = self.absolute(path)
        expect_more = False  # the previous page's counter said b < T
        for page in range(1, MAX_PAGES + 1):
            url = listing if page == 1 else f"{listing}?page={page}"
            soup = self.soup(self.get(url))

            blocks = soup.select("article.product-miniature")
            if not blocks and (page == 1 or expect_more):
                # Block page or markup change: fail loudly. With two listings, one
                # going dark would otherwise hide behind the other's products; and
                # a page the counter promised but that came back bare is a
                # truncation, not the end of the catalogue.
                raise RuntimeError(
                    f"[{self.name}] no article.product-miniature on {url} — the "
                    "listing URL or tile markup is probably stale, or this is a block page"
                )
            for block in blocks:
                product = self._parse_block(block, game, game_word)
                if product is not None:
                    yield product
            if not blocks:
                return

            counter = soup.select_one("div.pagination__number")
            m = COUNTER_RE.search(counter.get_text(" ", strip=True)) if counter else None
            if m:
                if int(m.group(2)) >= int(m.group(3)):
                    return
                expect_more = True
            else:
                # Counter gone or reworded: fall back on the page size rather than
                # silently stopping after page 1 (Pokémon is exactly one full page).
                logger.warning(
                    "[%s] no 'Affichage a-b de T' counter on %s; paging by page size",
                    self.name, url,
                )
                if len(blocks) < PAGE_SIZE:
                    return
                expect_more = False
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, listing, MAX_PAGES,
        )

    def _parse_block(self, block, game: Game, game_word: str) -> Product | None:
        pid = (block.get("data-id-product") or "").strip()
        link = block.select_one("a.product-miniature__title")
        if not pid.isdigit() or not link or not link.get("href"):
            return None
        name = link.get_text(strip=True)
        if not name:
            return None

        # Where a sale price goes was never observed (``__discount-price`` is empty
        # in the fixtures): take the lowest amount across the whole price block,
        # which is the price charged whether the theme swaps ``__price`` or fills
        # ``__discount-price`` (the struck-through one is always the higher).
        prices_el = block.select_one("div.product-miniature__prices")
        amounts = [
            re.sub(r"\s+", " ", a).strip()
            for a in PRICE_RE.findall(
                prices_el.get_text(" ", strip=True).replace("\xa0", " ") if prices_el else ""
            )
        ]
        price = min(amounts, key=_amount) if amounts else None

        img = block.select_one("img.product-miniature__image")
        src = img.get("src") if img else None

        return Product(
            id=f"ps{pid}",
            name=name,
            url=self.absolute(link["href"]),
            game=game,
            category=game_word,
            price=price,
            availability=self._availability(block),
            image_url=self.absolute(src) if src else None,
        )

    @staticmethod
    def _availability(block) -> Availability:
        orderable = block.select_one('button[data-button-action="add-to-cart"]') is not None
        sold_out = block.select_one("li.badge.out_of_stock") is not None
        # Unverified guess, see the module docstring. Whole tile text, with
        # hyphens/spaces dropped, so "Pré-commande" / "Pre commande" match too.
        text = re.sub(r"[\s-]", "", _fold(block.get_text(" ", strip=True)))
        if "precommande" in text:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        if orderable:
            # A cart button on a "Rupture de stock" tile is PrestaShop's
            # order-out-of-stock (backorder) mode, the usual way a pre-order runs.
            return Availability.PREORDER if sold_out else Availability.IN_STOCK
        if sold_out:
            return Availability.OUT_OF_STOCK
        # No cart button and no sold-out flag: a product with combinations
        # ("Voir détails" only). Orderable on its page, so don't silence it.
        return Availability.IN_STOCK

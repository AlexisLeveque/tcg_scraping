"""L'Antre Temps (Thionville) scraper — custom PHP CMS, server-rendered HTML.

One category listing per game (Pokémon, One Piece), 60 products a page
(``?numPage=N``; the long breadcrumb path silently ignores it, so the short
``-cNNN.html`` path is used). The page count comes from
``span.total-products-count`` on page 1, so a run costs ceil(96/60) +
ceil(339/60) = 8 requests; a page with no new product also stops the loop.

The shop shows sold-out items, so ``absence_means_unavailable`` stays off.
The Pokémon category also holds accessories (playmats, binders, sleeves);
they are yielded and left to the core to filter and type.

Pre-order: a ``Précommande`` label on the tile. With stock showing ("En stock",
or an ``enstock`` variant) it is ``PREORDER``; label + sold out is
``COMING_SOON``. Only the first was ever observed (a board game on the home
page); the second is inferred, and an unreadable stock state is logged.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# (listing path, category carrying the game — the only game attribution).
LISTINGS: list[tuple[str, str]] = [
    ("/jeux-de-cartes/pokemon-c649.html", "Cartes Pokémon"),
    ("/jeux-de-cartes/one-piece-c899.html", "Cartes One Piece"),
]

PAGE_SIZE = 60
MAX_PAGES = 10  # safety cap; the largest listing is 6 pages
RELEASE_RE = re.compile(r"\d{2}/\d{2}/\d{4}")


@register
class Antretemps(BaseScraper):
    name = "antretemps"
    base_url = "https://www.antretemps.com"

    def fetch(self) -> Iterable[Product]:
        for path, category in LISTINGS:
            yield from self._scrape_listing(self.absolute(path), category)

    def _scrape_listing(self, list_url: str, category: str) -> Iterable[Product]:
        seen: set[str] = set()
        total: int | None = None
        for page in range(1, MAX_PAGES + 1):
            # Page 1 is asked for explicitly: on 2026-12-29 all 25 of the day's
            # 429s hit the bare listing URLs, none a ``numPage`` one.
            url = f"{list_url}?numPage={page}"
            soup = self.soup(self.get(url))
            blocks = soup.select("div.product_box")
            if page == 1 and not blocks:
                # A game going dark must fail the run, not hide behind the other.
                raise RuntimeError(f"{self.name}: no products on {url}")
            if total is None:
                count = soup.select_one("span.total-products-count")
                digits = re.sub(r"\D", "", count.get_text()) if count else ""
                total = int(digits) if digits else None

            parsed = [p for b in blocks if (p := self._parse_block(b, category))]
            if blocks and not parsed:
                # Tiles but no parse (markup change): same reasoning.
                raise RuntimeError(
                    f"{self.name}: {len(blocks)} tiles on {url} but none parsed"
                )
            fresh = 0
            for product in parsed:
                if product.id in seen:
                    continue
                seen.add(product.id)
                fresh += 1
                yield product

            if not fresh:
                # Stopped short of the advertised count: an empty page, or
                # numPage ignored and page 1 served again (the long path does that).
                if total is not None and len(seen) < total:
                    raise RuntimeError(
                        f"{self.name}: {list_url} stopped at page {page} with "
                        f"{len(seen)} of {total} products"
                    )
                return
            if total is not None and page >= math.ceil(total / PAGE_SIZE):
                return
        logger.warning(
            "[%s] %s hit the %d-page cap; listing may be truncated",
            self.name, list_url, MAX_PAGES,
        )

    def _parse_block(self, block, category: str | None = None) -> Product | None:
        bp = block.select_one("div.bp[idproduit]")
        title_tag = block.select_one("h3.bp_designation a")
        if bp is None or title_tag is None or not title_tag.get("href"):
            return None
        product_id = (bp.get("idproduit") or "").strip()
        if not product_id:
            return None

        name = re.sub(r"\s+", " ", title_tag.get_text()).strip()

        price = None
        prix = block.select_one("div.bp_prix")
        if prix is not None:
            for old in prix.select("span.barrer_prix"):
                old.decompose()  # struck old price on a promo
            price = re.sub(r"\s+", " ", prix.get_text()).strip() or None

        release = None
        preco = block.select_one("div.bp_precommande")
        if preco is not None and _is_preorder(block):  # the block also holds cart rules
            m = RELEASE_RE.search(preco.get_text())
            if m:
                release = m.group(0)

        img = block.select_one("div.bp_image img")
        image_url = self.absolute(img["src"]) if img is not None and img.get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(title_tag["href"]),
            category=category,
            price=price,
            release=release,
            availability=self._availability(block, product_id),
            image_url=image_url,
        )

    def _availability(self, block, product_id: str = "") -> Availability:
        stock = block.select_one("div.bp_stock")
        if stock is None:
            orderable: bool | None = None
        elif stock.select_one("span.articleDispo"):
            orderable = True
        elif stock.select_one("span.articleRupture"):
            orderable = False
        else:
            # Multi-variant product: one <li> per variant, "enstock" or "rupture".
            # Only those two classes were observed; anything else is unknown.
            classes = [li.get("class") or [] for li in stock.select("ul.dispoArticle li")]
            if any("enstock" in c for c in classes):
                orderable = True
            elif classes and all("rupture" in c for c in classes):
                orderable = False
            else:
                orderable = None

        if _is_preorder(block):
            # A multi-variant tile never carries "Achat rapide" (its cart says
            # "Voir le produit"), so the stock state alone decides.
            if orderable is True:
                return Availability.PREORDER
            if orderable is False:
                return Availability.COMING_SOON
            logger.warning(
                "[%s] unexpected pre-order state for %s (stock unreadable)",
                self.name, product_id,
            )
            return Availability.UNKNOWN

        if orderable is True:
            return Availability.IN_STOCK
        if orderable is False:
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN


def _is_preorder(block) -> bool:
    label = block.select_one("div.bp_etiquette_preco")
    return label is not None and "précommande" in label.get_text().lower()

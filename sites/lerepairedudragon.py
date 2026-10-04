"""Le Repaire du Dragon scraper (PrestaShop 1.6, server-rendered HTML).

One parent-category listing per game (each already contains its child
categories), 24 products a page (``?n=`` is disallowed by robots.txt, so the
default is kept). Pagination follows the ``rel="next"`` link; an out-of-range
``?p=N`` silently returns page 1 again, so a page that adds no new id also
ends the listing. Sold-out products stay listed, so absence is not a signal.

The visible ``a.product-name`` text is truncated, so the name is its ``title``.
Prices read ``229.90€``; a space is put before the euro sign.

Availability (the cart button decides orderability):

* no cart button / ``out-of-stock`` span -> ``OUT_OF_STOCK``, or
  ``COMING_SOON`` when the text or title says "précommande" (announced only);
* cart button and "Précommande…" text -> ``PREORDER``;
* cart button and "Disponible à partir du DD/MM/YY" -> ``PREORDER`` while that
  date is in the future, else ``IN_STOCK`` (the date is also the ``release``);
* cart button and "précommande" in the text or the title -> ``PREORDER``;
* cart button otherwise -> ``IN_STOCK``.

The Pokémon / One Piece wording of the pre-order text was inferred from the
Yu-Gi-Oh! / board-game pre-orders live at recon time, not observed.

The One Piece listing also carries tournament entries ("Tournoi One Piece
construit hebdomadaire"); they are yielded like everything else and left to the
core's "tournoi" exclusion.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from urllib.parse import urlparse
from datetime import date

from scraper import dates_fr
from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# (game, display word put in ``category``, listing path)
LISTINGS: list[tuple[Game, str, str]] = [
    (Game.POKEMON, "Pokémon", "/1920-pokemon"),
    (Game.ONE_PIECE, "One Piece", "/2093-one-piece-card-game"),
]

# 2 pages for Pokémon today; a runaway guard, not a target.
MAX_PAGES = 10

_ID_RE = re.compile(r"/(\d+)-[^/]*\.html$")
# Both captures are shapes ``scraper.dates_fr`` parses ("1er" included).
_FROM_DATE_RE = re.compile(r"à partir du\s+(\d{1,2}/\d{1,2}/\d{2,4})", re.I)
_TEXT_DATE_RE = re.compile(r"\b(\d{1,2}(?:er)?\s+[^\W\d_]+\s+20\d\d)\b", re.I)
_PREORDER_RE = re.compile(r"pr[ée]commande", re.I)

# Default-category URL segments that name nothing beyond the game.
CATEGORY_NOISE = frozenset({"pokemon", "one-piece-card-game"})


def _numeric_date(raw: str) -> date | None:
    m = dates_fr.NUMERIC_DATE_RE.match(raw)
    if not m:
        return None
    day, month, year = (int(g) for g in m.groups())
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:  # a typo like 31/06/26
        return None


@register
class LeRepaireDuDragon(BaseScraper):
    name = "lerepairedudragon"
    base_url = "https://www.lerepairedudragon.fr"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for game, label, path in LISTINGS:
            url: str = self.base_url + path
            for _ in range(MAX_PAGES):
                soup = self.soup(self.get(url))
                blocks = soup.select("ul.product_list > li.ajax_block_product")
                if not blocks:
                    # Page 1 or a page the previous one linked to: either way a
                    # game going dark must fail the run, not hide behind the other.
                    raise RuntimeError(f"{self.name}: no products on {url}")
                parsed = [p for b in blocks if (p := self._parse_block(b, game, label))]
                if not parsed:
                    # Tiles but no parse (URL or markup change): same reasoning.
                    raise RuntimeError(
                        f"{self.name}: {len(blocks)} tiles on {url} but none parsed"
                    )
                added = 0
                for product in parsed:
                    if product.id in seen:
                        continue
                    seen.add(product.id)
                    added += 1
                    yield product
                nxt = soup.select_one("ul.pagination li.pagination_next:not(.disabled) a")
                if nxt is None or not nxt.get("href") or added == 0:
                    break
                url = self.absolute(nxt["href"])
            else:
                logger.warning(
                    "[%s] %s hit the %d-page cap; listing may be truncated",
                    self.name, url, MAX_PAGES,
                )

    def _parse_block(self, block, game: Game, label: str) -> Product | None:
        link = block.select_one(".right-block a.product-name") or block.select_one("a.product-name")
        if link is None or not link.get("href"):
            return None
        url = self.absolute(link["href"])
        m = _ID_RE.search(urlparse(url).path)
        # The visible link text is truncated ("Display Méga-Évolution :..."), so
        # only full-name attributes are used; a tile without one is skipped.
        img_link = block.select_one("a.product_img_link")
        img = block.select_one("a.product_img_link img")
        raw_name = (
            link.get("title")
            or (img_link.get("title") if img_link else None)
            or (img.get("alt") if img else None)
            or ""
        )
        name = " ".join(raw_name.split())
        if not m or not name:
            return None

        avail_tag = block.select_one(".right-block span.availability")
        text = " ".join(avail_tag.get_text(" ").split()) if avail_tag else ""

        segments = url.split("/")
        segment = segments[3] if len(segments) > 4 else ""
        category = label if not segment or segment in CATEGORY_NOISE else f"{label} {segment}"

        price_tag = block.select_one(".right-block .content_price .price")
        price = None
        if price_tag:
            price = re.sub(r"\s*€", " €", " ".join(price_tag.get_text(" ").split())) or None

        has_cart = block.select_one("a.ajax_add_to_cart_button") is not None
        sold_out = (
            avail_tag is not None and avail_tag.select_one(".out-of-stock") is not None
        ) or not has_cart
        availability, release = self._availability(name, text, sold_out)

        return Product(
            id=m.group(1),
            name=name,
            url=url,
            price=price,
            release=release,
            availability=availability,
            image_url=self.absolute(img["src"]) if img and img.get("src") else None,
            category=category,
            game=game,
        )

    @staticmethod
    def _availability(name: str, text: str, sold_out: bool) -> tuple[Availability, str | None]:
        preorder_word = bool(_PREORDER_RE.search(text) or _PREORDER_RE.search(name))
        if sold_out:
            if preorder_word:
                return Availability.COMING_SOON, None
            return Availability.OUT_OF_STOCK, None
        m = _FROM_DATE_RE.search(text)
        when = _numeric_date(m.group(1)) if m else None
        if when is not None:
            # A past date wins over a stale "précommande" left in the title.
            return (
                Availability.PREORDER if dates_fr.is_future(m.group(1)) else Availability.IN_STOCK,
                when.isoformat(),
            )
        if preorder_word:
            d = _TEXT_DATE_RE.search(text)
            return Availability.PREORDER, d.group(1) if d else None
        return Availability.IN_STOCK, None

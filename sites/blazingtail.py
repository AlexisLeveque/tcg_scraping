"""BlazingTail scraper.

Scrapes the site's own curated "Nouveautés et Précommandes" (new releases &
pre-orders) category, which already mixes Pokémon and One Piece products — see
``specs/blazingtail.md`` for why the broader per-type catalogue categories are
deliberately NOT scraped (mostly long-released, out-of-stock items, and a
5-40x request multiplier for no coverage gain).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)


@register
class BlazingTail(BaseScraper):
    name = "blazingtail"
    base_url = "https://www.blazingtail.fr"

    # The site's own curated "Nouveautés et Précommandes" category — already
    # mixes Pokémon + One Piece, and is the minimal covering set for this
    # scraper's purpose (see spec's Request budget).
    _list_url = "https://www.blazingtail.fr/2060-nouveautes"
    # The shop's own default page size. Do not raise it: since ~2026-09-07 the
    # origin answers 403 to ``resultsPerPage=300`` (it accepts 12/36 and the bare
    # URL), which failed every run for 3.5 days — see spec "Pagination".
    _page_size = 32
    # Bounds the loop. At 300/page it could never leave page 1; at 32 it will
    # once the list grows, so a runaway pagination must not spin requests.
    # 10 × 32 is ~20× the ~16 items the curated listing holds.
    _max_pages = 10

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for page in range(1, self._max_pages + 1):
            html = self.get(
                f"{self._list_url}?resultsPerPage={self._page_size}&page={page}"
            )
            soup = self.soup(html)

            blocks = soup.select("article.product-miniature")
            if not blocks:
                return

            full_names = self._full_names(soup)
            new = 0
            for block in blocks:
                product = self._parse_block(block, full_names)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                new += 1
                yield product

            # A page that isn't full is the last one — with ~16 items that is
            # always page 1 (1 request/run). A page that adds nothing new is the
            # shop answering an out-of-range page with the last one again; stop
            # there rather than re-request it until the page cap.
            if len(blocks) < self._page_size or new == 0:
                return
        logger.warning(
            "[%s] hit max_pages=%d on %s - listing may be truncated",
            self.name,
            self._max_pages,
            self._list_url,
        )

    def _full_names(self, soup) -> dict[str, str]:
        """Map product URL -> full product name, from the page's JSON-LD.

        The grid's own ``p.product-miniature__title`` is **truncated** by the
        theme at ~64 characters ("... – Promo Card -..."), which silently drops
        the trailing language tag ("en Japonais") that
        :func:`scraper.filters.is_french_product` needs — a Japanese import
        would otherwise read as French and reach the French-only deal channels.
        The same response already embeds a schema.org ``ItemList`` carrying the
        untruncated names, so this costs no extra request.
        """
        names: dict[str, str] = {}
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or "")
            except (ValueError, TypeError):
                continue  # unrelated/malformed block — never break the run
            if not isinstance(data, dict) or data.get("@type") != "ItemList":
                continue
            for item in data.get("itemListElement") or []:
                if not isinstance(item, dict):
                    continue
                url, name = item.get("url"), item.get("name")
                if url and name:
                    names[self.absolute(url)] = name.strip()
        if not names:
            logger.warning("%s: no JSON-LD ItemList found, names may be truncated", self.name)
        return names

    def _parse_block(self, block, full_names: dict[str, str] | None = None) -> Product | None:
        product_id = block.get("data-id-product")
        if not product_id:
            return None

        title_tag = block.select_one("p.product-miniature__title")
        link_tag = block.select_one("a.product-miniature__link")
        if not title_tag or not link_tag or not link_tag.get("href"):
            return None

        url = self.absolute(link_tag["href"])
        # Prefer the untruncated JSON-LD name; fall back to the (possibly
        # truncated) grid title if the ItemList is missing or doesn't list it.
        name = (full_names or {}).get(url) or title_tag.get_text(strip=True)

        price_tag = block.select_one("span.product-miniature__price")
        price = price_tag.get_text(strip=True) if price_tag else None

        img_tag = block.select_one("img.product-miniature__image")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        alt = (img_tag.get("alt") or "") if img_tag else ""
        category = self._category(name, alt)

        # A block can carry several flags (e.g. a "pack" bundle label next to a
        # stock badge), so collect every flag's classes *and* its label.
        flags = [
            (tuple(li.get("class", [])), normalize(li.get_text(strip=True)))
            for li in block.select("ul.product-flags li")
        ]

        return Product(
            id=product_id,
            name=name,
            url=url,
            category=category,
            price=price,
            release=None,
            availability=self._availability(price, flags),
            image_url=image_url,
        )

    #: Product-type labels, most specific first. The grid has no category text,
    #: so the type is recovered from the name plus the product image's ``alt``
    #: — the alt often names a type the (shorter) title omits, e.g. the OP17
    #: display whose name is just "One Piece - The World's Strongest Warriors".
    #: Kept to a short label because ``category`` is user-visible: both
    #: notifiers render it as the product's type field.
    _CATEGORIES: tuple[str, ...] = (
        "display",
        "etb",
        "upc",
        "tripack",
        "duopack",
        "booster",
        "blister",
        "bundle",
        "coffret",
        "portfolio",
        "pack",
        "carte",
    )

    @classmethod
    def _category(cls, name: str, alt: str) -> str:
        """Product-type label from the name, falling back to the image alt.

        The name is checked **first and on its own**: the alt is marketing copy
        that often mentions a different type in passing ("… 8 boosters"), which
        would otherwise label a Coffret or a Blister as a "Booster".
        """
        for source in (name, alt):
            norm = normalize(source)
            for label in cls._CATEGORIES:
                if label in norm:
                    return (
                        label.upper()
                        if label in ("etb", "upc")
                        else label.capitalize()
                    )
        return ""

    @staticmethod
    def _availability(
        price: str | None, flags: list[tuple[tuple[str, ...], str]]
    ) -> Availability:
        """Derive availability from the ``product-flags`` badges and price.

        ``flags`` is one ``(css classes, normalised label)`` pair per badge.

        Mapping (per site spec):

        - any badge class "out_of_stock" -> OUT_OF_STOCK.
        - no price at all -> COMING_SOON (defensive fallback; not observed
          live at recon time, but every other site spec keeps this branch).
        - a "new" badge **labelled "Précommande"** -> PREORDER (confirmed
          open/orderable via product-page schema.org BackOrder + active
          add-to-cart — see spec).
        - otherwise (no badge, price present) -> IN_STOCK.

        The label is checked as well as the class because ``new`` is
        PrestaShop's built-in *new product* flag, whose visible text is a
        shop-configurable string that this shop happens to have relabelled
        "Précommande". Keying on the class alone would turn a plain "Nouveau"
        badge on an in-stock item into a false "Précommande ouverte" alert
        (and a spurious RELEASED once it flipped back).
        """
        if any("out_of_stock" in classes for classes, _ in flags):
            return Availability.OUT_OF_STOCK
        if not price:
            return Availability.COMING_SOON
        if any("new" in classes and "precommande" in label for classes, label in flags):
            return Availability.PREORDER
        return Availability.IN_STOCK

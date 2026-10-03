"""BlazingTail scraper.

Scrapes the site's own curated "Nouveautés et Précommandes" (new releases &
pre-orders) category, which mixes Pokémon and One Piece products, **plus** the
shop's per-type sealed categories (Pokémon boosters/blisters, ETB, tripacks,
displays, UPC, coffrets, Pokébox, Japanese and Chinese sealed, decks; One
Piece displays).

The per-type categories were deliberately left out at recon (spec "Redundant
listings dropped": mostly released, sold-out items, for a request multiplier).
The 2026-10-03 audit showed what that costs: a product that leaves
"Nouveautés" is never fetched again, so its last snapshot is frozen — three
were stuck ``in_stock`` — and its restock can never alert; and displays that
never passed through it (OP17 JP, EV02, ME03, CSV1-3C, SV7, SV5M) were never
tracked at all. Catching the restock of a sold-out item *is* the job.

Every listing keeps the shop's own page size (32) — the origin started
answering 403 to ``resultsPerPage=300`` on ~2026-09-07 — and the URL shape
already in use, so the only thing that changes is the category id. ~24
requests/run (was 1), most of them the 8 pages of old boosters/blisters.
Single cards and portfolios are dropped on title tokens (:func:`is_excluded`).
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# Classes the core cannot tell from sealed product, on the accent-stripped,
# lowercased title as whole tokens: single cards ("Carte Pokémon Japonaise
# Mew 1/18 …", "Carte One Piece Luffy Pastèque", "… Magazine Promo Card") and
# portfolios. The single-card titles all *start* with "Carte", which is what
# keeps "Coffret … + carte promo" out of it.
_EXCLUDED_RE = re.compile(r"^cartes?\b|\bpromo card\b|\bportfolios?\b")


def is_excluded(name: str) -> bool:
    """True for a single card or a portfolio."""
    return bool(_EXCLUDED_RE.search(normalize(name).strip()))


@register
class BlazingTail(BaseScraper):
    name = "blazingtail"
    base_url = "https://www.blazingtail.fr"

    # ``(game label, url, page cap)``. The curated "Nouveautés et
    # Précommandes" feed first: it mixes games, so it carries no label and the
    # title decides. The per-type sealed categories after it, each labelled
    # with its game, so attribution does not hang on the shop putting the game
    # in every title (other shops have stopped). The deck category is not
    # labelled: it sits in the Pokémon menu, but nothing on the page says it
    # is Pokémon-only.
    #
    # ``1325-cartes-pokemon-japonaises`` ("Scellés Japonais" in the menu) is
    # **21,598 products**, almost all Japanese single cards. The shop lists
    # in-stock products first, and the handful of in-stock sealed JP items
    # (SV7, SV5M, SV6A… displays on 2026-10-03) sit on page 1, ahead of the
    # sold-out singles — so that page, and only that page, is read. The cost
    # is known and accepted: a JP sealed item that sells out sinks among the
    # singles and stops being seen (its last snapshot is carried), so its
    # sell-out and a later restock are not observed. Still strictly better
    # than not seeing it orderable at all.
    _base = "https://www.blazingtail.fr"
    _listings: tuple[tuple[str, str, int], ...] = (
        ("", f"{_base}/2060-nouveautes", 10),
        ("Pokémon", f"{_base}/1318-booster-pokemon", 10),
        ("Pokémon", f"{_base}/1319-etb-pokemon", 10),
        ("Pokémon", f"{_base}/1320-tripack-pokemon", 10),
        ("Pokémon", f"{_base}/1321-display-pokemon", 10),
        ("Pokémon", f"{_base}/1323-upc-pokemon", 10),
        ("Pokémon", f"{_base}/1324-coffret-pokemon", 10),
        ("Pokémon", f"{_base}/1344-pokebox-pokemon", 10),
        ("Pokémon", f"{_base}/1325-cartes-pokemon-japonaises", 1),
        ("Pokémon", f"{_base}/1326-cartes-pokemon-chinoises", 10),
        ("", f"{_base}/1337-deck", 10),
        ("One Piece", f"{_base}/2059-display-one-piece", 10),
    )
    # The shop's own default page size. Do not raise it: since ~2026-09-07 the
    # origin answers 403 to ``resultsPerPage=300`` (it accepts 12/36 and the bare
    # URL), which failed every run for 3.5 days — see spec "Pagination".
    _page_size = 32
    # The page cap above bounds each listing's loop, so a runaway pagination
    # must not spin requests. 10 × 32 is ~6× the largest sealed category
    # (display, 47 items).

    def fetch(self) -> Iterable[Product]:
        # One entry per id, the *last* listing's copy winning — the same rule
        # the runner applies — so a product that is both new and in its
        # category keeps the category's game label.
        products: dict[str, Product] = {}
        for game, list_url, max_pages in self._listings:
            for product in self._scrape_listing(list_url, max_pages):
                if is_excluded(product.name):
                    continue
                if game:
                    product.category = " ".join(filter(None, (product.category, game)))
                products[product.id] = product
        yield from products.values()

    def _scrape_listing(self, list_url: str, max_pages: int) -> Iterable[Product]:
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            body = self.get(
                f"{list_url}?resultsPerPage={self._page_size}&page={page}"
            )
            soup = self.soup(body)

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

            # A page that isn't full is the last one. A page that adds nothing
            # new is the shop answering an out-of-range page with the last one
            # again; stop there rather than re-request it until the page cap.
            if len(blocks) < self._page_size or new == 0:
                return
        if max_pages > 1:  # a one-page listing is capped by design
            logger.warning(
                "[%s] hit max_pages=%d on %s - listing may be truncated",
                self.name,
                max_pages,
                list_url,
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
                    # The ItemList arrives HTML-escaped ("D&#039;Azur").
                    names[self.absolute(url)] = html.unescape(name).strip()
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

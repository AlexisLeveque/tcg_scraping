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

**One request per listing, never a ``page=`` parameter.** Since 2026-12-26
~21:05 Cloudflare challenges every URL carrying ``page=`` (``page=1``
included), whatever the client, while the same listing without it answers 200.
The page size therefore has to hold the whole listing: 96 does (the largest,
coffrets, has 76), and 100 is refused — see ``_page_size``. 12 requests/run.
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

    # ``(game label, url, page size)``. The curated "Nouveautés et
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
    # sold-out singles — so its first 32, and only those, are read. The cost
    # is known and accepted: a JP sealed item that sells out sinks among the
    # singles and stops being seen (its last snapshot is carried), so its
    # sell-out and a later restock are not observed. Still strictly better
    # than not seeing it orderable at all.
    #
    # ``1326-cartes-pokemon-chinoises`` went the same way (13,776 products on
    # 2026-12-29: 19 in-stock sealed items first, then only sold-out singles),
    # so only its first items are read too, at the same known cost.
    _base = "https://www.blazingtail.fr"
    # Do not raise it: the shop refuses 100 (2026-12-27) as it did 300
    # (2026-09-07), which failed every run for 3.5 days — see spec "Pagination".
    _page_size = 96
    _listings: tuple[tuple[str, str, int], ...] = (
        ("", f"{_base}/2060-nouveautes", _page_size),
        ("Pokémon", f"{_base}/1318-booster-pokemon", _page_size),
        ("Pokémon", f"{_base}/1319-etb-pokemon", _page_size),
        ("Pokémon", f"{_base}/1320-tripack-pokemon", _page_size),
        ("Pokémon", f"{_base}/1321-display-pokemon", _page_size),
        ("Pokémon", f"{_base}/1323-upc-pokemon", _page_size),
        ("Pokémon", f"{_base}/1324-coffret-pokemon", _page_size),
        ("Pokémon", f"{_base}/1344-pokebox-pokemon", _page_size),
        ("Pokémon", f"{_base}/1325-cartes-pokemon-japonaises", 32),
        ("Pokémon", f"{_base}/1326-cartes-pokemon-chinoises", _page_size),
        ("", f"{_base}/1337-deck", _page_size),
        ("One Piece", f"{_base}/2059-display-one-piece", _page_size),
    )

    # Listings cut off by design (see above): what is beyond the cut is sold-out
    # singles, so they warn only if the cut falls among in-stock products.
    _partial: frozenset[str] = frozenset({
        f"{_base}/1325-cartes-pokemon-japonaises",
        f"{_base}/1326-cartes-pokemon-chinoises",
    })

    def fetch(self) -> Iterable[Product]:
        # One entry per id, the *last* listing's copy winning — the same rule
        # the runner applies — so a product that is both new and in its
        # category keeps the category's game label.
        products: dict[str, Product] = {}
        for game, list_url, size in self._listings:
            for product in self._scrape_listing(list_url, size):
                if is_excluded(product.name):
                    continue
                if game:
                    product.category = " ".join(filter(None, (product.category, game)))
                products[product.id] = product
        yield from products.values()

    def _scrape_listing(self, list_url: str, size: int) -> Iterable[Product]:
        soup = self.soup(self.get(f"{list_url}?resultsPerPage={size}"))
        blocks = soup.select("article.product-miniature")
        full_names = self._full_names(soup) if blocks else {}
        product = None
        for block in blocks:
            product = self._parse_block(block, full_names)
            if product is not None:
                yield product

        # There is no page 2 to ask for, so a cut-off listing must be loud. The
        # shop's own total is what tells: it also catches a page size the shop
        # stopped honouring. In-stock products come first, so what is cut off is
        # sold-out stock, whose restock would go unseen. A ``_partial``
        # listing is always cut off: there, only an in-stock last product (the
        # cut hides orderable stock) is worth a warning.
        total_tag = soup.select_one("div.total-products")
        digits = re.search(r"\d+", total_tag.get_text()) if total_tag else None
        truncated = int(digits[0]) > len(blocks) if digits else len(blocks) >= size
        if list_url in self._partial:
            truncated = truncated and (
                product is None or product.availability != Availability.OUT_OF_STOCK
            )
        if truncated:
            logger.warning(
                "[%s] %s shows %d of %s products - listing may be truncated",
                self.name,
                list_url,
                len(blocks),
                digits[0] if digits else "?",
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

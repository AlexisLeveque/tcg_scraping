"""ecardstore.fr scraper — WooCommerce Store API plus one HTML page.

E-Card Store is a WooCommerce shop (custom theme, ``product-pre-orders-for-woo``
plugin) selling Pokémon, One Piece and half a dozen other games. Plain browser
headers get a 200 through its Cloudflare front (no ``impersonate``); not Shopify,
so no ``throttle_group``.

Five requests per run
---------------------
The **whole** catalogue is fetched (4 pages of 100, newest first, ``strict``), not a
category per game: the shop forgets the game category on some sealed products
(EV7 Couronne Stellaire display, the Nuit Noire ETB, the 30e Anniversaire
coffrets), and a category query never returns uncategorised items. The game is
attributed per product instead (`_game_label`). Sold-out products stay listed
(206 of 387), so **no** ``absence_means_unavailable``.

The Store API carries no pre-order flag and no release date. Both exist only on
``/precommandes/`` (one request, `_preorders`), fetched **first**: if it fails,
every open pre-order would silently downgrade to IN_STOCK, so a non-200 or a page
that is no longer the pre-order page raises. Zero listings there is legitimate
(between campaigns). The ``Précommande`` category is *not* a tell — it sits on
long-dead 2023-24 listings.
"""

from __future__ import annotations

import re

import config
from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.filters import is_card_product, normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

LIST_URL = (
    "https://ecardstore.fr/wp-json/wc/store/v1/products"
    "?orderby=id&order=desc&per_page={page_size}&page={page}"
    f"&_fields={FIELDS}"
)
PREORDER_URL = "https://ecardstore.fr/precommandes/"

# Singles and graded slabs: a class the core cannot tell apart by title.
_SINGLE_SLUGS = {
    "cartes-gradees",
    "cartes-a-lunite",
    "cartes-a-lunite-2",
    "cartes-pokemon-a-lunite",
}
# Set slugs, anywhere in the slug ("me05-…", "regne-delta-me06", "op16-…",
# "one-piece-op12"). ``eb`` is deliberately absent: it is Pokémon's Épée &
# Bouclier *and* One Piece's Extra Booster ("eb05-heroines-edition" is One Piece).
_POKEMON_SET_SLUG = re.compile(r"(?:^|-)(?:me|ev|sv)-?\d")
_ONE_PIECE_SET_SLUG = re.compile(r"(?:^|-)(?:op|prb|st)-?\d")

# Category slug -> language, the backup when the title says nothing.
_SLUG_LANGUAGE = {
    "display-us": "en",
    "display-francaise": "fr",
    "display-japonaise": "jp",
    "edition-japonaise": "jp",
    "display-edition-japonaise": "jp",
    "coffrets-edition-japonaise": "jp",
    "edition-coreenne": "kr",
    "display-edition-coreenne": "kr",
    "produits-chinois": "cn",
    "display-produits-chinois": "cn",
    "coffrets-produits-chinois": "cn",
}
@register
class EcardStore(BaseScraper):
    name = "ecardstore"
    base_url = "https://ecardstore.fr"
    # Multi-game shop: no game_hint.

    def fetch(self):
        # First on purpose: a failure here must abort before anything is yielded.
        pre = self._preorders()
        for item in iter_products(
            self, LIST_URL, strict=True, allow_empty=False, what="all"
        ):
            product = self._parse_item(item, pre)
            if product is not None:
                yield product

    def _preorders(self) -> dict[str, str | None]:
        """``{product id: release text}`` for every open pre-order campaign.

        Raises when the page is not the pre-order page (challenge, redesign);
        an empty grid is fine.
        """
        soup = self.soup(self.get(PREORDER_URL))
        if soup.select_one("main.ecard-preorder-page") is None:
            raise ValueError(f"{self.name}: {PREORDER_URL} is not the pre-order page")
        if soup.select_one("main.ecard-preorder-page .woocommerce-pagination a.next"):
            # Only page 1 is read: a second page would silently grade its
            # pre-orders IN_STOCK/OUT_OF_STOCK. Fail loudly instead.
            raise ValueError(f"{self.name}: {PREORDER_URL} is paginated")
        out: dict[str, str | None] = {}
        for li in soup.select("ul.ecard-preorder-grid > li.product"):
            m = re.search(r"\bpost-(\d+)\b", " ".join(li.get("class", [])))
            if not m:
                continue
            date = li.select_one(".ecard-preorder-release__date")
            out[m.group(1)] = date.get_text(" ", strip=True) if date else None
        return out

    def _parse_item(self, item: dict, pre: dict[str, str | None]) -> Product | None:
        f = parse_common_fields(item, self)
        if f is None or f.slugs & _SINGLE_SLUGS:
            return None
        label = _game_label(f.slugs, f.name)
        already = label and normalize(label) in normalize(f.category or "")
        category = f"{label}, {f.category}" if label and not already else f.category
        product = Product(
            id=f.id,
            name=f.name,
            url=f.url,
            price=f.price,
            release=pre.get(f.id),
            availability=_availability(item, f.id in pre),
            image_url=f.image_url,
            category=category,
            language=_language(f.name, f.slugs),
        )
        # Scope out singles the slugs missed (a class the core can't distinguish).
        if label and not is_card_product(product, config.CARD_KEYWORDS):
            return None
        return product


def _availability(item: dict, on_preorder_page: bool) -> Availability:
    """Pre-order page membership says "pre-order"; ``is_in_stock`` says "open"."""
    in_stock = bool(item.get("is_in_stock"))
    if on_preorder_page:
        return Availability.PREORDER if in_stock else Availability.COMING_SOON
    if item.get("is_on_backorder"):
        return Availability.PREORDER
    return Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK


def _game_label(slugs: set[str], name: str) -> str | None:
    """The game word the shop leaves out of some titles, so the core can see it.

    One Piece is checked first: its slugs and titles are the ones that collide
    with a Pokémon reading ("EB-02"), never the other way round.
    """
    text = normalize(name)
    if any("one-piece" in s for s in slugs) or "one piece" in text:
        return "One Piece"
    if any("pokemon" in s for s in slugs) or "pokemon" in text:
        return "Pokémon"
    if any(_ONE_PIECE_SET_SLUG.search(s) for s in slugs):
        return "One Piece"
    if any(_POKEMON_SET_SLUG.search(s) for s in slugs):
        return "Pokémon"
    return None


def _language(name: str, slugs: set[str]) -> str | None:
    """The title's own tag (the project's one vocabulary), then the category slug."""
    lang = extract_language(name)
    if lang:
        return lang
    for slug in sorted(slugs):
        if slug in _SLUG_LANGUAGE:
            return _SLUG_LANGUAGE[slug]
    return None

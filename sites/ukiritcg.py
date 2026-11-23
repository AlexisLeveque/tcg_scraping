"""ukiritcg.com scraper — WooCommerce Store API.

UkiriTCG is a small WordPress/WooCommerce shop selling Pokémon only: French,
Japanese and Chinese sealed product, plus singles and graded slabs. Plain
browser headers get through (no ``impersonate``); not Shopify, so no
``throttle_group``.

One request per run: the **whole** catalogue (~65 products) fits one Store API
page of 100, ascending id order, ``strict``. No category filter — about twenty
sealed displays have no category at all, and a category query never returns
uncategorised items. Sold-out products stay listed (19 of 65), so **no**
``absence_means_unavailable``.

The Store API carries no pre-order signal here (no backorder flag, no button
text, no tag; the one "Précommande" description is a stale 2025 event on an
orderable product), so availability is stock-only: ``IN_STOCK`` /
``OUT_OF_STOCK``. A pre-order opening cannot be detected on this shop.

Titles often omit the game ("BLISTER MEGA EVOLUTION", "BOOSTER 151C VOLUME 3 –
CN") and the shop's categories name neither game nor type, so ``game_hint`` is
Pokémon and ``category`` is built from the title's own type word, which is what
``filters.is_target`` and the pack-count typing read.
"""

from __future__ import annotations

import re

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

LIST_URL = (
    "https://www.ukiritcg.com/wp-json/wc/store/v1/products"
    "?orderby=id&order=asc&per_page={page_size}&page={page}"
    f"&_fields={FIELDS}"
)

# Singles and graded slabs: a class the core cannot tell apart by title.
# Slugs, not display names (a rename or an escaped apostrophe would silently
# turn a name match off). These two categories catch every single in the
# catalogue; anything else is yielded and the core decides.
_SINGLE_SLUGS = {"cartes-a-lunite", "cartes-gradees-pokemon"}
# The shop files a sealed promo booster ("BOOSTER SCELLE PROMO MCDO 2025") under
# the singles category; the title's own "scellé" outranks the category.
_SEALED_RE = re.compile(r"\bscell[ée]e?s?\b", re.I)
# A set of singles ("MASTER SET AR COMPLET ..."), not sealed product.
_SINGLE_SET_RE = re.compile(r"\bmaster set\b.*\bcomplet\b", re.I)

# Type word the title carries, first match wins (most specific first).
_TYPES = [
    ("Art Set", r"art set"),
    ("Display", r"display"),
    ("Tripack", r"tri-?pack"),
    ("Blister", r"blister"),
    ("ETB", r"etb|trainer box"),
    ("Coffret", r"coffret|gift box|pack promo"),
    ("Booster", r"booster"),
    ("Classeur", r"classeur|card file"),
]

# An un-tagged Japanese set code ("… STELLAR MIRACLE – SV7", "M2a"): upper-case
# only, and never a decimal subset ("SV4.5" is how a French title writes the
# international code). Only consulted when neither the title nor the shop's
# language category said anything.
_JP_CODE_RE = re.compile(r"\b(?:SV\d+[a-z]?|M\d+[a-z]?)\b(?!\.\d)")
_FR_MARKER_RE = re.compile(r"\b(?:FR|EV\d+(?:\.\d+)?|EB\d+|fran[cç]ais\w*)\b", re.I)
_ONE_PIECE_RE = re.compile(r"\bone\s?piece\b")


@register
class UkiriTCG(BaseScraper):
    name = "ukiritcg"
    base_url = "https://www.ukiritcg.com"
    game_hint = Game.POKEMON  # Pokémon-only shop

    def fetch(self):
        for item in iter_products(
            self, LIST_URL, strict=True, allow_empty=False, what="all"
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        f = parse_common_fields(item, self)
        if f is None:
            return None
        if _SINGLE_SET_RE.search(f.name):
            return None
        if f.slugs & _SINGLE_SLUGS and not _SEALED_RE.search(f.name):
            return None
        return Product(
            id=f.id,
            name=f.name,
            url=f.url,
            price=f.price,
            availability=(
                Availability.IN_STOCK
                if item.get("is_in_stock")
                else Availability.OUT_OF_STOCK
            ),
            image_url=f.image_url,
            category=_category(f.name),
            language=_language(f.name, f.category or ""),
        )


def _category(name: str) -> str:
    """``"<game> <type>"`` from the title, so the keyword gate sees the game."""
    text = normalize(name)
    # Pokémon-only today; the branch is a cheap guard should that change.
    game = "One Piece" if _ONE_PIECE_RE.search(text) else "Pokémon"
    for label, pattern in _TYPES:
        if re.search(rf"\b(?:{pattern})\b", text):
            return f"{game} {label}"
    return game


def _language(name: str, shop_category: str = "") -> str | None:
    """The title's tag, then the shop's language category ("Pokemon chinois" /
    "Pokemon français") — both read by the project's one vocabulary — then an
    untagged JP set code."""
    lang = extract_language(name, shop_category)
    if lang:
        return lang
    if _JP_CODE_RE.search(name) and not _FR_MARKER_RE.search(name):
        return "jp"
    return None

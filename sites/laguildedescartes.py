"""La Guilde des Cartes scraper — Shopify ``products.json`` JSON API.

Two requests per run (see ``specs/laguildedescartes.md``): the store-wide
``/products.json`` (222 products at recon, 2026-11-15, one page) and the
hand-curated ``/collections/precommande`` collection, read **only as an id
set** — it is the sole pre-order tell the shop offers (no tag, no wording).

**Availability.** In the pre-order collection: ``PREORDER`` when orderable,
``COMING_SOON`` when not. Otherwise ``IN_STOCK`` / ``OUT_OF_STOCK``. The shop
keeps sold-out products listed, so ``absence_means_unavailable`` stays False.
The pre-order collection is fetched ``strict`` so a failed read raises rather
than quietly demoting every pre-order to ``OUT_OF_STOCK`` (an *empty*
collection is legitimate and not an error). The collection is curated by hand
and can lag the catalogue; a missed item reads ``OUT_OF_STOCK``, equally
unorderable. The PREORDER flip was not observed live at recon.

**Game.** No field carries it, so it is attributed from the title: One Piece
if named, another game's wording (Riftbound, Magic, Marvel...) gives no label,
anything else is Pokémon (the shop's titles mostly omit the word). ``category``
is ``"<game> > <type tag>"`` so game detection and pack-count typing both read
it. Everything is still yielded; the core decides what is tracked.

Singles (``CARTE`` tag) and accessories are scoped out, classes the core
cannot tell apart from sealed product.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

import config
from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.filters import is_card_product
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

TYPE_TAGS = ("Booster", "Display", "ETB", "COFFRET", "Tripack")

# Another game's wording: the product gets no game label at all.
OTHER_GAME_RE = re.compile(
    r"\b(?:riftbound|radiance|spiritforged|vendetta|league of legends|"
    r"super heroes|marvel|teenage mutant|lorwyn|deck commander|scene box|"
    r"magic|lorcana|yu-?gi-?oh|dragon ball|digimon|star wars|altered|"
    r"flesh and blood|naruto|union arena)\b",
    re.I,
)
ONE_PIECE_RE = re.compile(r"\bone[ -]?piece\b", re.I)

ACCESSORY_RE = re.compile(
    r"^\s*(?:acrylique|toploaders?|sleeves|binder|playmat|peluche)\b|\bprotections?\b",
    re.I,
)

# A type the title names itself: the shop's type tags contradict titles
# ("DISPLAY MINITIN" tagged Booster, "CAISSE 10 ETB" tagged COFFRET), so a tag is
# only a last resort for a title that names no type at all.
TITLE_TYPE_RE = re.compile(
    r"\b(?:display|etb|booster|bundle|tri-?pack|coffret|blister|solo ?blister|"
    r"caisse|mini ?tin|deck|pokebox|tin)\b",
    re.I,
)
# The shop writes "MINITIN"; the deal/classify vocabulary knows "mini tin".
MINITIN_RE = re.compile(r"\bminitin\b", re.I)

# Import lines the shop does not always tag with their language.
_LANGUAGE_HINTS = (
    (re.compile(r"\b(?:gem pack|cbb\d|151 collect|collect 151)\b", re.I), "cn"),
    (re.compile(r"\beevee heroes\b", re.I), "jp"),
)

# Belgian VAT. products.json carries prices **excluding** VAT on taxable
# variants: the storefront adds it client-side (a "TVAC" VAT app), so a raw
# 247.93 is the 300,00 EUR a buyer pays. Margin-scheme (MARGE) items are
# ``taxable: false`` and already final.
VAT_RATE = Decimal("1.21")

# Uppercase short codes only: lowercase "us"/"fr" are ordinary words.
_LANGUAGE_TOKENS = (
    (re.compile(r"\b(?:JAP|(?i:japonaise?s?|japan))\b"), "jp"),
    (re.compile(r"\b(?i:chinois)\b"), "cn"),
    (re.compile(r"\b(?:US|(?i:anglais))\b"), "en"),
    (re.compile(r"\b(?:FR|VF)\b"), "fr"),
)


@register
class LaGuildeDesCartes(BaseScraper):
    name = "laguildedescartes"
    base_url = "https://www.laguildedescartes.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # Read first and in full: a failure here must abort the run.
        preorder_ids = {
            str(p["id"])
            for p in iter_collection_products(self, "precommande", strict=True)
        }
        seen: set[str] = set()
        for p in iter_collection_products(self):
            product = self._parse_product(p, preorder_ids)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _parse_product(self, p: dict, preorder_ids: set[str]) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None
        tags = {str(t).lower() for t in (p.get("tags") or [])}
        if "carte" in tags:
            return None
        name = " ".join(MINITIN_RE.sub("MINI TIN", f.title).split())
        if ACCESSORY_RE.search(name):
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        if str(f.id) in preorder_ids:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        game = self._game(name)
        type_tag = next((t for t in TYPE_TAGS if t.lower() in tags), None)
        if TITLE_TYPE_RE.search(name):
            type_tag = None
        category = " > ".join(x for x in (game, type_tag) if x)

        product = Product(
            id=str(f.id),
            name=name,
            url=f.url,
            price=cheapest_orderable_price(_with_vat(variants)),
            availability=availability,
            image_url=f.image_url,
            category=category,
            language=self._language(name),
        )
        # A single card the CARTE tag missed ("Altaria ex émeraude", tag TVA
        # only): no type tag and nothing sealed in the title. A class the core
        # cannot tell apart, scoped out the japondemande way.
        if type_tag is None and not is_card_product(product, config.CARD_KEYWORDS):
            return None
        return product

    @staticmethod
    def _game(name: str) -> str | None:
        if ONE_PIECE_RE.search(name):
            return "One Piece"
        if OTHER_GAME_RE.search(name):
            return None
        return "Pokémon"

    @staticmethod
    def _language(name: str) -> str | None:
        lang = extract_language(name)
        if lang:
            return lang
        for pattern, code in (*_LANGUAGE_TOKENS, *_LANGUAGE_HINTS):
            if pattern.search(name):
                return code
        return None


def _with_vat(variants: list[dict]) -> list[dict]:
    """Variants with VAT added to every taxable price (see ``VAT_RATE``)."""
    out = []
    for v in variants:
        if v.get("taxable") and v.get("price"):
            try:
                gross = (Decimal(str(v["price"])) * VAT_RATE).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            except ArithmeticError:
                out.append(v)
                continue
            v = {**v, "price": str(gross)}
        out.append(v)
    return out

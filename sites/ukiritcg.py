"""ukiritcg.com scraper — Shopify ``products.json``.

UkiriTCG sells French and Japanese sealed Pokémon and One Piece product. It
moved from WooCommerce to Shopify in 2026-12 (apex ``ukiritcg.com``, ``www``
redirects to it). Shopify, so ``impersonate = "chrome"`` and the shared
``throttle_group``.

One request per run: the root ``/products.json?limit=250`` holds the whole
catalogue (~20 products), so the page is short and pagination stops by itself.
Sold-out products stay listed, so **no** ``absence_means_unavailable``.

The payload carries no pre-order signal (no tag, collection, product type or
wording), so availability is stock-only: ``IN_STOCK`` / ``OUT_OF_STOCK``. A
pre-order opening cannot be detected on this shop.

The shop is two-game and many Pokémon titles omit the game ("Display Règne
Delta (ME06)"), so there is no ``game_hint``: the game comes from the
``jeu-pokemon`` / ``jeu-one-piece`` tag (vendor as fallback) and goes into
``category`` next to the shop's ``product_type`` — ``"Pokémon Display"`` —
which is what ``filters.is_target`` (game detection) and the pack-count typing
read. Singles and graded slabs, a class the core cannot tell apart, are scoped
out by product type / tag; the free-gift line ("Booster aléatoire offert",
type ``Cadeau``) is not a release and is dropped too.
"""

from __future__ import annotations

import re

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

# Compared accent-stripped and lower-cased (``filters.normalize``) against the
# product type and every tag, so an accent, a curly apostrophe or an NFD form
# can't let a single through: "carte a l'unite", "carte gradee".
_SINGLE_RE = re.compile(r"\bunite\b|\bgrade")
_NON_WORD_RE = re.compile(r"[\W_]+")
# The free-gift line ("Booster aléatoire offert"): product type only, since a
# sealed coffret may well carry an "idee-cadeau" tag.
_GIFT_TYPE = "cadeau"
_GAME_TAGS = {"jeu-pokemon": "Pokémon", "jeu-one-piece": "One Piece"}
# Fallback when the shop forgets the jeu-* tag: the game word in the vendor or
# in any tag (collection-…-pokemon-…).
_GAME_WORDS = [
    ("Pokémon", re.compile(r"pokemon")),
    ("One Piece", re.compile(r"one[\s-]?piece")),
]
_LANG_TAGS = {"langue-francais": "fr", "langue-japonais": "jp"}


@register
class UkiriTCG(BaseScraper):
    name = "ukiritcg"
    base_url = "https://ukiritcg.com"
    impersonate = "chrome"
    throttle_group = "shopify"

    def fetch(self):
        for p in iter_collection_products(self):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        raw_tags = [t.strip() for t in (p.get("tags") or [])]
        raw_type = p.get("product_type") or ""
        if normalize(raw_type).strip() == _GIFT_TYPE:
            return None
        # Punctuation (hyphens, a curly apostrophe) to spaces *before* the
        # accent strip, which would otherwise glue "l’unité" into "lunite".
        words = normalize(_NON_WORD_RE.sub(" ", " ".join([raw_type, *raw_tags])))
        if _SINGLE_RE.search(words):
            return None
        tags = {normalize(t) for t in raw_tags}
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=f.image_url,
            category=_category(p, tags),
            language=_language(f.title, tags),
        )


def _category(p: dict, tags: set[str]) -> str:
    """``"<game> <product_type>"`` so the keyword gate sees the game."""
    game = next((g for t, g in _GAME_TAGS.items() if t in tags), "")
    if not game:
        text = " ".join([normalize(p.get("vendor") or ""), *sorted(tags)])
        game = next((g for g, rx in _GAME_WORDS if rx.search(text)), "")
    return f"{game} {p.get('product_type') or ''}".strip()


def _language(name: str, tags: set[str]) -> str | None:
    for tag, lang in _LANG_TAGS.items():
        if tag in tags:
            return lang
    return extract_language(name)

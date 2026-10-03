"""LectorShop — Shopify ``products.json`` JSON API, store-wide root.

The whole published catalogue (239 products at recon, 283 on 2026-10-03, so
two pages now) is read from the store-wide root ``/products.json`` — no
per-collection request is needed at all. Recon
confirmed every sampled collection (``pokemon-fr``, ``one-piece``,
``japonais``, ``scelle-recent``, ``scelle-vintage``) is a strict subset of the
root feed, and there is no separate pre-order collection here: pre-order
state is a per-product signal (title marker + ``available``), not collection
membership, unlike ``sites/kairyu.py``'s ``precommandes``. See
``specs/lectorshop.md`` "Request budget" — **1 request/page, 2 today**.

**Both Pokémon and One Piece are sold**, alongside Lorcana / Riftbound /
Naruto Kayou / accessories (dropped by central ``config.KEYWORDS``/
``GAME_KEYWORDS``). Game detection relies entirely on the product **title**
— ``vendor`` is always the single string ``"LECTOR"`` (the shop's own name,
useless for game detection) and ``tags`` are too sparse (only 116/239
products tagged) to help. Titles that imply their game without naming it are labelled (2026-10-03
coverage audit): 5 sealed Pokémon products, 2 of them in stock ("Booster - SV9a -
Heat Wave Arena - Scellé - Japonais"), carry no game word, empty tags and a
generic ``product_type``. When a title names no game, a Pokémon set code
(``SV8``, ``EV4``, ``EB12.5``) or product line ("Coffret Dresseur d'Elite",
"Epée et Bouclier") prepends "Pokémon" to ``category`` — the bare game name,
so the type the shop wrote still follows it. A title that also carries a One
Piece code is left alone.

Single and graded cards ("Cartes - Pokémon - Gengar - PSA 10") and accessories
("Protection acrylique magnétique pour ETB Pokémon") are dropped in the plugin
— a class the core cannot tell apart — by the plugin's own token rules
(``classify`` describes products, it never selects them).

**Availability: a literal ``[PRECOMMANDE]`` title prefix marks a pre-order**
(the only bracketed marker across all 239 titles), crossed with Shopify's
``available`` (any variant orderable). A real price is present on both live
``[PRECOMMANDE]`` products while every variant is still unavailable — the
usual trap this project's methodology warns about — so ``available``, not
price, decides orderability:

- ``[PRECOMMANDE]`` in title + any variant available -> ``PREORDER``
- ``[PRECOMMANDE]`` in title + no variant available -> ``COMING_SOON``
  (both current live pre-orders are here)
- no marker + any variant available -> ``IN_STOCK``
- no marker + no variant available -> ``OUT_OF_STOCK``

Multi-variant products are rare (2/239) but availability is still checked
across *all* variants, not ``variants[0]`` (mirrors ``sites/kairyu.py``
gotcha 2) — both multi-variant products here happen to share one price
across variants, so ``parse_common_fields``'s ``variants[0]`` price is safe.

``release`` (parsed from ``body_html``) is informational only, not a live
signal — the site leaves old "ships from" copy in place well past the date,
even on products that are now fully in stock. See ``specs/lectorshop.md``
gotcha 2.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# Capture up to (and including) the 4-digit year, non-greedily, so trailing
# marketing copy after the date ("... 2026 dans la limite des stocks", with no
# period to stop at) is not absorbed. All observed dates end in a year; a date
# without one simply yields no release (informational-only field).
_RELEASE_RE = re.compile(
    r"exp[ée]di(?:tion|[ée]es?)[^<]{0,40}?partir du\s*:?\s*([^<.\n]*?\d{4})", re.I
)

# Either game's name, read the way `filters.is_target` reads it (accent-folded).
_GAME_RE = re.compile(r"\bpokemon\b|\bone\W*piece\b")
# A Pokémon set code or product line, as whole tokens. `EB` is also One
# Piece's Extra Booster, hence the One Piece guard below.
_POKEMON_RE = re.compile(
    r"\b(?:sv|ev|eb|me)\s?\d{1,2}(?:[.,]\d)?[a-z]?\b"
    r"|\bcoffret dresseur\b|\belite trainer box\b"
    r"|\bepee et bouclier\b|\becarlate et violet\b"
)
_ONE_PIECE_RE = re.compile(r"\b(?:op|prb|st)\W?\d{2}\b")

# Classes the core cannot tell from sealed stock, read by the plugin's own
# token rules (`classify` describes products, it never selects them).
# A single: a grading token ("PSA 10"), a card number ("142/103"), or a set
# code glued to one ("OP05-119").
_SINGLE_RE = re.compile(
    r"\b(?:psa|bgs|cgc|pca)\s*\d|\b\d{1,3}/\d{2,3}\b|\b[a-z]{1,4}-?\d{2}-\d{3}\b"
)
# An accessory word, and a sealed product's name. The accessory word *before*
# the product is the accessory ("Protection acrylique … pour ETB Pokémon").
_ACCESSORY_RE = re.compile(
    r"\b(?:protection acrylique|classeur|binder|portfolio|toploaders?|sleeves?"
    r"|deck\W*box|playmat|tapis de jeu)\b"
)
_SEALED_RE = re.compile(
    r"\b(?:display|boosters?|coffrets?|etb|elite trainer box|tri\W?packs?"
    r"|bundles?|blisters?|mini\W?tins?|decks?(?!\W*box)|box|valisette)\b"
)


def _is_single_or_accessory(title: str) -> bool:
    """True for a single/graded card or an accessory."""
    norm = normalize(title)
    if _SINGLE_RE.search(norm):
        return True
    accessory = _ACCESSORY_RE.search(norm)
    if accessory is None:
        return False
    sealed = _SEALED_RE.search(norm)
    return sealed is None or accessory.start() < sealed.start()


def _game_label(title: str) -> str | None:
    """"Pokémon" for a title that implies it without naming a game, else None."""
    norm = normalize(title)
    if _GAME_RE.search(norm) or _ONE_PIECE_RE.search(norm):
        return None
    return "Pokémon" if _POKEMON_RE.search(norm) else None


@register
class LectorShop(BaseScraper):
    name = "lectorshop"
    base_url = "https://lectorshop.com"
    # Shopify rate-limits per client IP across every store — see CLAUDE.md.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake, like every other Shopify site
    # here — recon observed a plain-curl 429 vs a clean requests 200 seconds
    # apart, the same signature ADDING_A_SITE.md documents. Required
    # regardless per project policy (every Shopify site sets it).
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # handle=None reads the store-wide root /products.json — the whole
        # published catalogue (283 products, two pages, on 2026-10-03); see
        # specs/lectorshop.md "Request budget".
        for p in iter_collection_products(self, None):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None
        if _is_single_or_accessory(common.title):
            return None

        variants = p.get("variants") or []
        available = any(bool(v.get("available")) for v in variants)

        is_preco = "[PRECOMMANDE]" in common.title.upper()
        if is_preco:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        m = _RELEASE_RE.search(common.body_html)
        release = m.group(1).strip() if m else None

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=common.price,
            release=release,
            availability=availability,
            image_url=common.image_url,
            category=self._category(common.title, common.category),
        )

    @staticmethod
    def _category(title: str, product_type: str) -> str:
        """``product_type`` (empty on ~34%, harmless), led by the game when the
        title implies one without naming it."""
        label = _game_label(title)
        if label is None:
            return product_type
        return f"{label}, {product_type}" if product_type else label

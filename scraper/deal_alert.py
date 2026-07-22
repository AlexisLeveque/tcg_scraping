"""Curated "deal alert" routing: the products the owner actively wants to buy.

Distinct from :mod:`scraper.deals` (which derives a generic price-per-booster
for *any* multi-pack item). This module decides whether a product belongs in one
of the per-game **deal channels** — a hand-picked shortlist of product types
under target prices — so those channels only ever surface high-signal buys.

A product qualifies when **all** of these hold:
  * its game has rules in the table (``config.DEAL_ALERT_RULES``);
  * it is **orderable** — preorder or in stock (never coming-soon / out of stock);
  * it is **French** (import versions tagged EN/JP are excluded);
  * it matches at least one rule for its game: the right product *type* and,
    when the rule sets a max price, a price strictly below it.

Prices are compared **1:1 across EUR and CHF** (no FX) — the only currencies the
sites use today. Everything here is pure and offline-testable: the rule table is
passed in, mirroring :func:`scraper.filters.is_target` and :mod:`scraper.deals`.
"""

from __future__ import annotations

import re

from .deals import pack_count, parse_price
from .filters import is_french_product, normalize
from .models import Availability, Game, Product

# Availability states that mean "you can order it now" (preorder or in stock).
_ORDERABLE = frozenset({Availability.PREORDER, Availability.IN_STOCK})

# Name/category keywords identifying each deal-rule product type, matched as
# substrings of accent-stripped, lowercased text (see filters.normalize). These
# cover the real French naming, not just the English tokens:
#   * ETB is natively "Coffret Dresseur d'Élite" — "dresseur" catches it whether
#     the apostrophe is straight ("d'elite") or curly (drops to "delite").
#   * One Piece 2-booster packs are almost always sold as "Double Pack".
#   * Pokémon 6-booster packs are often the unnumbered "Booster Bundle".
_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "display": ("display", "presentoir"),
    "etb": ("etb", "elite trainer", "dresseur"),
    "upc": ("upc", "ultra premium"),
    "duopack": ("duopack", "duo pack", "duo-pack", "double pack", "double-pack"),
    "booster6": ("booster bundle",),
}

# Types that can also be recognised by an explicit booster count in the name,
# for listings that spell it out ("Lot de 6 boosters", "Boîte de 2 boosters").
COUNT_TYPES: dict[str, int] = {"booster6": 6, "duopack": 2}

# Accessories that are *named after* the sealed product they protect or store —
# "Protection acrylique Display", "Protection Acrylique pour Elite Trainer Box".
# They carry a deal-rule type keyword without being that product, and at ~20 €
# they undercut every target price, so they'd otherwise be the loudest thing in
# the curated channels. Position decides (see :func:`_leads_with_accessory`):
# these words only disqualify when they come *first*, so a genuine display sold
# with one bundled in ("Display 36 boosters - EB05 (+acrylique)") still counts.
_ACCESSORY_KEYWORDS: tuple[str, ...] = (
    "protection", "protege", "acrylique", "acrylic", "sleeve", "toploader",
    "classeur", "portfolio", "rangement", "deck box", "tapis", "playmat",
)


def _leads_with_accessory(text: str, signal_pos: int) -> bool:
    """True if an accessory word precedes the type signal at ``signal_pos``.

    Word order is what separates "a protector *for* a display" from "a display
    *with* a protector": French and English listings alike lead with the thing
    being sold, so an accessory keyword ahead of the type keyword means the
    accessory is the product.
    """
    return any(
        0 <= text.find(kw) < signal_pos for kw in _ACCESSORY_KEYWORDS
    )


def _matches_type(product: Product, kind: str) -> bool:
    """True if the product is of the given deal-rule product type.

    Matches a type keyword (:data:`_TYPE_KEYWORDS`) and, for pack types, also an
    explicit booster count in the name (:data:`COUNT_TYPES`). The count uses
    empty pack-defaults so a bare "Display" can't fall through to the estimated
    36/24 and read as a booster pack. Either way a product that leads with an
    accessory word is not the product itself — see :data:`_ACCESSORY_KEYWORDS`.
    """
    text = normalize(f"{product.name} {product.category}")
    positions = [
        text.find(kw) for kw in _TYPE_KEYWORDS.get(kind, ()) if kw in text
    ]
    if positions:
        return not _leads_with_accessory(text, min(positions))
    want = COUNT_TYPES.get(kind)
    if want is not None:
        counted = pack_count(product, [])
        if counted is None or counted[0] != want:
            return False
        # The count is a number in the name; anything accessory-ish before it
        # means the count describes the accessory ("Protection - Pack de 5").
        digit = re.search(r"\d", text)
        return digit is None or not _leads_with_accessory(text, digit.start())
    return False


def is_deal_alert(
    product: Product,
    rules: dict[Game, list[tuple[str, float | None]]],
) -> bool:
    """True if the product should be routed to its game's curated deal channel."""
    game_rules = rules.get(product.game)
    if not game_rules:
        return False
    if product.availability not in _ORDERABLE:
        return False
    if not is_french_product(product):
        return False

    parsed = parse_price(product.price)
    amount = parsed[0] if parsed else None  # currency ignored: EUR/CHF judged 1:1

    for kind, max_price in game_rules:
        if not _matches_type(product, kind):
            continue
        if max_price is None:              # e.g. UPC — wanted at any price
            return True
        if amount is not None and amount < max_price:
            return True
    return False

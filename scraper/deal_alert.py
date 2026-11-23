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
from dataclasses import replace

from .deals import keyword_pattern, pack_count, parse_price
from .filters import is_french_product, normalize
from .models import Game, Product, is_orderable

# Name/category keywords identifying each deal-rule product type, matched as
# substrings of accent-stripped, lowercased text (see filters.normalize). These
# cover the real French naming, not just the English tokens:
#   * ETB is natively "Coffret Dresseur d'Élite" — "dresseur" catches it whether
#     the apostrophe is straight ("d'elite") or curly (drops to "delite").
#   * One Piece 2-booster packs are almost always sold as "Double Pack".
#   * Pokémon 6-booster packs are often the unnumbered "Booster Bundle".
_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "display": ("display", "presentoir"),
    # A bare "dresseur" is not an ETB. The French name pairs it with *élite*
    # ("Coffret Dresseur d'Élite"), while the word alone also names the
    # "Nécessaire / Kit du Dresseur" (the Trainer's Toolkit — a different,
    # cheaper product, which therefore clears this rule's cap by construction),
    # the "Deck du Dresseur", and at least one card ("Dresseurs d'Arène
    # 158/195"). Measured over the 11k-title corpus: 391 Pokémon titles carry
    # "dresseur", 353 of them also say élite/ETB, and not one of the remaining
    # 38 is an ETB. Three spellings, because the shops write all three: a
    # straight apostrophe survives `normalize` ("dresseur d'elite"), a curly one
    # is dropped outright ("dresseur delite"), and several shops write no "d" at
    # all ("Coffret Dresseur Élite ME04 – Chaos Ascendant" — 7 live titles).
    "etb": (
        "etb", "elite trainer",
        "dresseur d elite", "dresseur delite", "dresseur elite",
    ),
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

# Words that, placed directly before a type keyword, name a *fraction* of that
# type. A "Demi Display" is 18 boosters — half a display — so the display rule's
# cap passes it at twice the per-booster price the cap was chosen for (119,90 €
# for a half display is the per-booster price of a 239,80 € display, well over
# the 210 € target). Like the accessory rule above, position decides — see
# :func:`_qualifies_as_partial`: only the *qualified* occurrence is discounted,
# so a genuine display that merely mentions one ("Display EB12 (+ Demi Display
# offert)") still counts, and only the type actually qualified is affected.
_PARTIAL_QUALIFIERS: dict[str, tuple[str, ...]] = {
    "display": ("demi", "half"),
}

# The booster counts a **full** display holds, per game. A listing that spells
# out a count outside this set is not the product the display rule is priced
# for: a French Pokémon display is 36 boosters and the 210 € cap is that
# product's price, so a half display ("Display de 18 boosters EV09", 119,90 €),
# a Chinese 10- or 15-booster display and a Japanese 30 are all cheaper
# *because they are less*, which is the one thing the cap can never notice. Same
# reasoning as `_PARTIAL_QUALIFIERS`, which already excludes the half display a
# shop spells out in words; the count is how the other shops spell it.
#
# **A set, not a number, because "smaller" is not the test.** One Piece's Premium
# Booster displays (PRB-01 "The Best", PRB-02) hold **20** and are the *dearer*
# per-booster SKU, not a fraction of the 24 — nine live listings, four of them
# French at 119,99-159,90 €, squarely the product this channel exists for. The
# 10-booster PRB is the Japanese edition, so it is still refused, and it is
# refused for being an import rather than for being small.
#
# Only an explicit count is judged. A title that states none still falls through,
# because most French displays are just "Display ME03 - Équilibre Parfait". The
# known cost is one vintage listing ("Display (24 boosters) … Explosion Plasma
# (NB10)"), a sealed 2013 product rather than the pre-order this channel watches.
#
# Kept in step with the display counts in `config.DEAL_PACK_DEFAULTS` by
# tests/test_deal_alert.py: two copies of "how big is a display" that disagreed
# would judge one product against another's cap.
_FULL_DISPLAY: dict[Game, frozenset[int]] = {
    Game.POKEMON: frozenset({36}),
    Game.ONE_PIECE: frozenset({24, 20}),
}

# Units a display can hold that are *not* boosters. A "Display de 10 Mini Tins"
# is a display **of tins**: the type names the container while the cap prices
# its contents, which is the failure `scraper.classify` documents for its `case`
# type ("a case is a carton *of something*, and the type records the carton").
# 17 of these were reaching the Pokémon channel at 129-200 € — cheap against a
# 36-booster display's 210 €, dear against the tin display they actually are.
#
# Matched anywhere in the text, in either word order, because the shops write
# both ("Display de 10 Mini Tins", "Mini tin display FR"). Safe by measurement
# rather than by construction: of the 74 Pokémon titles carrying both a display
# word and one of these, **none** states 36 boosters. A genuine display that
# merely mentioned a bundled tin would cost a missed alert, never a false one.
_NON_BOOSTER_CONTENTS: tuple[str, ...] = (
    "mini tin", "min-tin", "pokebox", "tin ball",
    "boite mystere", "boites mysteres",
)

# How many words after a type keyword can still name that keyword's product —
# see :func:`_trails_with_accessory`. Two, because the accessory sits directly
# behind the type ("Elite Trainer Box | Protection Acrylique", "Présentoir |
# Acrylique 4-Slots") while the third word onwards is already describing the
# real product: "Display 24 Boosters **Sleeved**" is a display whose boosters
# are sleeved, not a sleeve.
_ACCESSORY_TRAIL_WORDS = 2

# Where a title stops describing the product and starts listing what is thrown
# in with it — see :func:`_before_bundle`. The ``+`` is the whole marker, and a
# bare ``(`` deliberately is not: shops parenthesise the product's **own** spec
# far more often than a freebie ("Display (x10 Booster Packs) - csv9.5C",
# "Display Boosters Nuit Noire (36)"), so cutting there would blind the count
# check to exactly the numbers it exists to read. Every freebie in the corpus
# carries the ``+`` whether or not parentheses are around it ("(+acrylique)").
# A *word* like "offert"/"inclus" is not a marker either: it follows the freebie
# ("Protection incluse") rather than introducing it, so cutting on it would not
# move the accessory out of range.
_BUNDLE_MARKER_RE = re.compile(r"\+")


def _before_bundle(text: str) -> str:
    """The part of ``text`` describing the product, before any bundled extra.

    A shop advertises a freebie with a ``+`` ("Display 36 boosters - EB05
    (+acrylique)", "Display ME03 (+ 3 boosters offerts)"), so everything past
    that marker describes what comes *with* the product rather than the product
    itself. Both the accessory scan and the booster count read this,
    so the two cannot disagree about where the product's own description ends —
    they did, and a genuine display whose freebie was 3 boosters was refused for
    holding 3 boosters.
    """
    return _BUNDLE_MARKER_RE.split(text, maxsplit=1)[0]


def _qualifies_as_partial(text: str, signal_pos: int, kind: str) -> bool:
    """True if the type keyword at ``signal_pos`` is qualified as a fraction.

    Only the text immediately before the keyword is considered, so "demi
    display" / "demi-display" match while a "demi" elsewhere in the name does
    not.
    """
    before = text[:signal_pos].rstrip(" -")
    return any(before.endswith(q) for q in _PARTIAL_QUALIFIERS.get(kind, ()))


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


def _trails_with_accessory(text: str, signal_end: int) -> bool:
    """True if an accessory word follows the type signal closely enough to own it.

    :func:`_leads_with_accessory` reads French word order, where the thing being
    sold comes first. English inverts it — "Elite Trainer Box **Protection
    Acrylique**", "Présentoir **Acrylique** 4-Slots" — so a forward-only rule
    cannot see those at all and they reached the channel at ~25-30 €, well under
    every cap. Same shape, and the same fix, as ``classify._CASE_BACKWARD_RE``.

    Only the few words *directly* behind the keyword count, and the scan stops at
    a ``+`` or ``(``: those mark a bundled extra rather than the product itself,
    so a real display sold with one thrown in ("Display 36 boosters - EB05
    (+acrylique)") still qualifies.
    """
    tail = _before_bundle(text[signal_end:])
    # Word tokens, not whitespace-separated ones: shops punctuate the gap
    # ("Elite Trainer Box - Protection Acrylique") and a lone "-" must not eat
    # one of the two slots.
    window = " ".join(re.findall(r"[a-z0-9]+", tail)[:_ACCESSORY_TRAIL_WORDS])
    return any(keyword_pattern(kw).search(window) for kw in _ACCESSORY_KEYWORDS)


def _holds_boosters(product: Product, text: str) -> bool:
    """True unless the display names contents, or a count, that aren't boosters.

    The two ways a "display" in the catalogue turns out not to be a full display:
    it says what else it holds (:data:`_NON_BOOSTER_CONTENTS`), or it spells out
    a count that is not one a full display has (:data:`_FULL_DISPLAY`).

    The count is read from the text **before** any bundle marker, the same cut
    :func:`_trails_with_accessory` makes and for the same reason: a number past a
    ``+`` belongs to the freebie, not to the display. `pack_count` returns the
    first booster number anywhere in the text, so without the cut
    "Display ME03 Équilibre Parfait (+ 3 boosters offerts)" counts as 3 and a
    genuine 199,90 € display goes dark — the very case `_ACCESSORY_KEYWORDS`
    exists to keep ("Display 36 boosters - EB05 (+acrylique)").
    """
    if any(keyword_pattern(kw).search(text) for kw in _NON_BOOSTER_CONTENTS):
        return False
    sizes = _FULL_DISPLAY.get(product.game)
    if not sizes:
        return True
    # Empty pack-defaults: only a count the *name* states is judged, never the
    # estimated 36 the type table would supply — that estimate is derived from
    # the very keyword being checked, so judging it would always agree.
    counted = pack_count(
        replace(product, name=_before_bundle(product.name),
                category=_before_bundle(product.category)),
        [],
    )
    return counted is None or counted[0] in sizes


def _matches_type(product: Product, kind: str) -> bool:
    """True if the product is of the given deal-rule product type.

    Matches a type keyword (:data:`_TYPE_KEYWORDS`) and, for pack types, also an
    explicit booster count in the name (:data:`COUNT_TYPES`). The count uses
    empty pack-defaults so a bare "Display" can't fall through to the estimated
    36/24 and read as a booster pack. Either way a product that leads with an
    accessory word is not the product itself — see :data:`_ACCESSORY_KEYWORDS`.
    An occurrence qualified as a fraction of the type ("demi display") does not
    count as that type — see :data:`_PARTIAL_QUALIFIERS`.
    """
    text = normalize(f"{product.name} {product.category}")
    # Every occurrence, not just the first: a name can mention the type twice
    # ("Display EB12 (+ Demi Display offert)") and only one of them is qualified.
    #
    # Matched at a word boundary, never as a bare substring: "upc" sits inside
    # "C(upc)anaille", which put a 0,50 € single card under the then-280 € Ultra
    # Premium rule. `keyword_pattern` leaves the trailing side open, so plurals
    # still match ("displays").
    matches = [
        m
        for kw in _TYPE_KEYWORDS.get(kind, ())
        for m in keyword_pattern(kw).finditer(text)
        if not _qualifies_as_partial(text, m.start(), kind)
    ]
    if matches:
        first = min(matches, key=lambda m: m.start())
        if _leads_with_accessory(text, first.start()):
            return False
        if _trails_with_accessory(text, first.end()):
            return False
        if kind == "display" and not _holds_boosters(product, text):
            return False
        return True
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


def _is_french(product: Product) -> bool:
    """The French test, taken at the curated channel's stricter setting.

    :func:`scraper.filters.is_french_product` is the fleet-wide heuristic, and
    its tag vocabulary is the narrower one: ``EN|VO|ENG|JP|JAP|JPN|CN|CHN`` and
    the language words. It does not know ``KO``/``KR`` — play-in tags its Korean
    stock "Pokémon … - KO" — nor the flag emoji several shops use instead of a
    word, so five 🇯🇵 displays and four Korean ones were qualifying as French.

    ``classify.extract_language`` already reads all of those (it was written for
    exactly this catalogue), so it is layered on top rather than duplicated here.
    Consulting the stricter of two vocabularies in this module is the precedent
    the orderability gate already sets: the runner suppresses on
    ``models.is_unorderable`` while these channels demand ``models.is_orderable``
    — a curated buy channel refuses what the general channel merely tolerates.

    An explicit ``product.language`` still wins, and an untagged title is still
    French: only a title that *states* another language is refused here.

    Imported inside the function on purpose: ``classify`` imports this module's
    accessory and half-display guards, so a module-level import here closes the
    cycle. Python caches the module, so the cost is a dict lookup per call.
    """
    from .classify import extract_language

    if not is_french_product(product):
        return False
    if product.language is not None:
        # Already honoured above, and it outranks anything in the title.
        return True
    return (extract_language(product.name, product.category) or "fr") == "fr"


def is_deal_alert(
    product: Product,
    rules: dict[Game, list[tuple[str, float | None]]],
) -> bool:
    """True if the product should be routed to its game's curated deal channel."""
    game_rules = rules.get(product.game)
    if not game_rules:
        return False
    if not is_orderable(product):
        return False
    if not _is_french(product):
        return False

    parsed = parse_price(product.price)
    amount = parsed[0] if parsed else None  # currency ignored: EUR/CHF judged 1:1

    for kind, max_price in game_rules:
        if not _matches_type(product, kind):
            continue
        # An uncapped rule ("wanted at any price") answers before the price is
        # even consulted, so it also admits a listing whose price is missing or
        # unparseable. No rule in config.DEAL_ALERT_RULES is uncapped today —
        # this stays because "at any price" is part of the rule schema and is
        # re-addable from the Discord status channel without a code change.
        if max_price is None:
            return True
        if amount is not None and amount < max_price:
            return True
    return False

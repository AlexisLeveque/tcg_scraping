"""Describe a product from its title: which set, what type, what language.

The fleet tracks the *same* display at 55 shops, and every one of them names it
differently. Comparing a price across shops (the point of the later phases)
first needs "these two listings are the same thing", and the only thing every
listing reliably carries is a title. This module turns a title into four
derived facts — set, product type, language, rough pack count — plus an
``is_lot`` flag and a confidence, so Phase 3 can group and Phase 5 can review
what was left over.

It is **description, never selection**: nothing here decides whether a product
is tracked. That is :func:`scraper.filters.is_target`'s job and it stays there
(see CLAUDE.md, "Correctness guardrails") — a classifier that also filtered
would drop products invisibly the first time a title surprised it.

Pure and offline-testable: like :mod:`scraper.deals`, :mod:`scraper.filters` and
:mod:`scraper.fx`, this module never imports ``config``. The set registry is
loaded once by the caller (:func:`load_registry`) and passed in, so ``classify``
is a function of its arguments and the JSON file is read once per process rather
than once per product.

Four things about the real data drove the design; each has a rule below:

* **423 distinct spellings of a set code.** ``ME05`` / ``ME5`` / ``ME 05``,
  ``OP16`` / ``OP-16`` / ``OP 16``. Codes are therefore *normalised* to a
  canonical token (:func:`_canonical_code`) before lookup, not listed one
  spelling at a time.
* **Half the catalogue has no code at all** (5,884 of 11,236 titles). That is
  what the name registry is for: "Nuit Noire" is ME05 whether or not the shop
  said so. Name matches are ``medium`` confidence — they are one translation
  away from a different set.
* **``EB`` means two different things.** Pokémon *Épée & Bouclier* and One Piece
  *Extra Booster* share the token. The code index is therefore **per game**, and
  a product whose game is unknown gets no code match at all rather than a
  coin-flip.
* **Card singles look like sealed product.** ``OP16-119`` contains ``OP16``;
  ``223/197`` is a card number, not a price. Singles are recognised first and
  typed ``SINGLE``, which keeps them out of Phase 3's canonical grouping while
  still recording which set they came from.

Nothing here guesses: an unknown code token is left unmatched (``set_code`` is
NULL, confidence ``low``) rather than mapped to the nearest thing. A NULL is
review-queue fodder, and a wrong code is a wrong price comparison.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .deal_alert import _leads_with_accessory, _qualifies_as_partial
from .deals import _BOOSTERS_RE, _BOXES_RE
from .filters import normalize

#: Bumped whenever a rule below changes what a title classifies to. Rows stamped
#: with an older version are re-derived on the next ``record_run`` (and by
#: ``python -m scraper.history --reclassify``), which is the only way a rule fix
#: reaches the 11k rows already in the database.
#:
#: It stamps :mod:`scraper.products`' ``product_key`` too, which is derived from
#: the same title on the same trigger and written into the same row — so a rule
#: change *there* is bumped *here*. That is one counter over one trigger rather
#: than two that can disagree about whether a row is current.
CLASSIFIER_VERSION = 6

# Confidence in the *set* attribution, which is the field the later phases join
# on and the only one that can be wrong in a way that merges two products.
HIGH = "high"      # an explicit code token, looked up in this game's index
MEDIUM = "medium"  # a set *name* matched — one translation away from another set
LOW = "low"        # no set attributed; the row is review-queue fodder


class ProductType(str, Enum):
    """What kind of product a title names, in **precedence order**.

    Declaration order *is* the resolution order: a title matching several types
    resolves to the first one declared. The order is "outermost container
    first", because a container's title also names what is inside it — an ETB's
    French name is "Coffret Dresseur d'Élite" (so ETB must beat COFFRET), a
    display is a "Boîte de 36 Boosters" (DISPLAY beats BOOSTER_BOX beats
    BOOSTER), and a case is a box of displays.

    **CASE therefore outranks DISPLAY and ETB**, which is the whole point of it:
    every case title in the catalogue names its contents ("Case de 12 Displays",
    "Case (12 Displays)", "Carton 10 Coffret Dresseur d'Élite"), so with CASE
    ranked below them all 79 of them read as one display or one ETB. Phase 3's
    price-dispersion audit is what found it: a €3,161 carton of twelve OP-13
    displays sat in the group of single OP-13 displays that start at €60,
    giving that group a 53× spread. Nothing else in the order changed.
    """

    UPC = "upc"
    CASE = "case"
    ETB = "etb"
    DISPLAY = "display"
    HALF_DISPLAY = "half_display"
    BOOSTER_BOX = "booster_box"
    DUOPACK = "duopack"
    TRIPACK = "tripack"
    BOOSTER_BUNDLE = "booster_bundle"
    COFFRET = "coffret"
    TIN = "tin"
    BLISTER = "blister"
    DECK = "deck"
    BOOSTER = "booster"
    SINGLE = "single"
    ACCESSORY = "accessory"
    OTHER = "other"


@dataclass(frozen=True)
class Classification:
    """Everything derived from one title. Every field may be unknown."""

    set_code: str | None = None
    product_type: ProductType = ProductType.OTHER
    language: str | None = None
    pack_count: int | None = None
    is_lot: bool = False
    confidence: str = LOW


# --- the set registry ------------------------------------------------------

# ``set_code`` is an **international-equivalent grouping key, not the code
# printed on the box.** The same expansion ships as ``EV10`` in France, ``SV10``
# in English and ``SV9A`` in Japan; the registry maps all of them onto one
# canonical string so "the same set at 55 shops" is one group. The *region* is
# not lost — it is carried by ``language``, which is part of Phase 3's key
# alongside the code, so a Japanese display never prices a French one.
#
# That is what makes the JP ``SV*`` -> ``EV*`` aliases defensible, and why they
# stay: 394 rows in the live catalogue are attributed through them, including
# the French shops that dual-print the code ("[SV3][EV03]"), and dropping them
# would cost 142 codes outright. What corrupts a group is a *language* that was
# never detected, not a code alias that was.

# A code as shops write it: 1-4 letters, an optional separator, 1-3 digits, an
# optional ".5" (the half-sets), an optional single trailing letter (the JP
# ``SV11B`` / KR ``S11W`` families).
#
# ``(?<![a-z0-9])`` on the front and ``(?![a-z0-9])`` on the back are what keep
# this from reading set codes out of ordinary words: the prefix must start at a
# boundary (so "boîte" cannot lend its "oite"), and the number must end at one
# (so ``SV1S``, a JP set this registry does not carry, is read as ``SV01S`` and
# left unmatched rather than being trimmed down to ``SV01``).
_CODE_TOKEN_RE = re.compile(
    r"(?<![a-z0-9])([a-z]{1,4})[\s\-.]?(\d{1,3})(?:\.(\d))?([a-z])?(?![a-z0-9])"
)


def _canonical_code(prefix: str, digits: str, frac: str | None, suffix: str | None) -> str:
    """``me5`` -> ``ME05``; ``op-16`` -> ``OP16``; ``ev 10.5`` -> ``EV10.5``.

    Zero-padding to two digits is the whole trick: it collapses the ``ME5`` /
    ``ME05`` split (and the 423 spellings it is a sample of) onto one key, so the
    registry lists a set once instead of once per shop.
    """
    code = f"{prefix.upper()}{int(digits):02d}"
    if frac:
        code += f".{frac}"
    if suffix:
        code += suffix.upper()
    return code


def _normalise_registry_code(code: str) -> str:
    """Index key for a code written in the registry file."""
    match = _CODE_TOKEN_RE.fullmatch(normalize(code))
    if match is None:  # pragma: no cover - guarded by tests/test_classify.py
        return code.upper()
    return _canonical_code(*match.groups())


def _alias_pattern(alias: str) -> re.Pattern[str]:
    """Compile a set *name* into a whole-token matcher.

    Words are joined with ``\\W*`` rather than ``\\W+`` on purpose: the same set
    name is punctuated four ways across the catalogue ("l'heure de la bataille
    décisive" / "lheure …", "the azure sea's seven" / "the azure seas seven"),
    and gluing the tokens back together covers every one of them from a single
    registry entry. The trailing ``s?`` absorbs the plural a shop adds on its own
    ("Chaos Ascendant" / "Chaos Ascendants").
    """
    tokens = [t for t in re.split(r"[^a-z0-9]+", normalize(alias)) if t]
    return re.compile(r"\b" + r"\W*".join(re.escape(t) for t in tokens) + r"s?\b")


def _alias_is_safe(alias: str) -> bool:
    """Reject a name too short to be evidence of anything.

    A one-word, seven-character alias fires from inside unrelated titles far more
    often than it identifies a set; "151" (the real name of EV03.5) is the
    canonical example — as a *name* it is indistinguishable from a card number, a
    pack count or a price.
    """
    tokens = [t for t in re.split(r"[^a-z0-9]+", normalize(alias)) if t]
    return len(tokens) >= 2 or len(normalize(alias)) >= 8


@dataclass(frozen=True)
class SetIndex:
    """Lookup tables built once from ``data/sets.json``.

    Both are keyed by game first — that scoping is the *only* thing separating
    Pokémon's ``EB`` (Épée & Bouclier) from One Piece's ``EB`` (Extra Booster).
    """

    #: game -> normalised code token -> canonical code
    codes: dict[str, dict[str, str]]
    #: game -> [(canonical code, compiled name matcher)], longest name first
    aliases: dict[str, list[tuple[str, re.Pattern[str]]]]
    #: (game, canonical code) -> the registry entry, for callers that want the
    #: release year or the display names. Never read by the matching above.
    entries: dict[tuple[str, str], dict]


def load_registry(path) -> SetIndex:
    """Read ``data/sets.json`` and build the lookup tables.

    Call this **once** per process and pass the result down; it re-reads the file
    and recompiles every alias pattern on each call.
    """
    with open(Path(path), encoding="utf-8") as handle:
        payload = json.load(handle)

    codes: dict[str, dict[str, str]] = {}
    aliases: dict[str, list[tuple[str, re.Pattern[str]]]] = {}
    entries: dict[tuple[str, str], dict] = {}

    for entry in payload.get("sets", []):
        game = entry["game"]
        canonical = entry["code"]
        entries[(game, canonical)] = entry

        game_codes = codes.setdefault(game, {})
        spellings = [canonical, *entry.get("code_aliases", [])]
        for family in entry.get("regional_codes", {}).values():
            spellings.extend(family)
        for spelling in spellings:
            # First writer wins: a code listed under two sets is a registry bug,
            # and silently letting the later one overwrite it would hide it.
            game_codes.setdefault(_normalise_registry_code(spelling), canonical)

        game_aliases = aliases.setdefault(game, [])
        for names in entry.get("names", {}).values():
            for name in names:
                if _alias_is_safe(name):
                    game_aliases.append((canonical, name))

    compiled = {
        game: [
            (code, _alias_pattern(name))
            # Longest name first, so "the best vol. 2" (PRB02) is tried before
            # "the best" (PRB01) and wins the title that carries both.
            for code, name in sorted(pairs, key=lambda p: len(p[1]), reverse=True)
        ]
        for game, pairs in aliases.items()
    }
    return SetIndex(codes=codes, aliases=compiled, entries=entries)


# --- singles ---------------------------------------------------------------

# A card number, in the three shapes the catalogue uses. These are what separate
# "OP16-119" (one card) from "OP16" (a sealed display of that set), and
# "223/197" from a price.
_SINGLE_RES: tuple[re.Pattern[str], ...] = (
    # "OP16-119", "ST03-013", "EB02-003" — a set code glued to a card number.
    re.compile(r"(?<![a-z0-9])[a-z]{1,4}-?\d{1,3}-\d{2,3}(?![a-z0-9])"),
    # "223/197", "10/165" — collector number over set size. The digit guards stop
    # a year range ("2023/2024") from reading as one.
    re.compile(r"(?<!\d)\d{1,3}/\d{2,3}(?!\d)"),
    # Grading slabs are, by construction, single cards.
    re.compile(r"\b(?:psa|bgs|cgc)\s*\d"),
)


def _looks_like_single(text_norm: str) -> bool:
    return any(pattern.search(text_norm) for pattern in _SINGLE_RES)


# --- product type ----------------------------------------------------------

# Keywords per type, matched at word boundaries with an optional plural — never
# as bare substrings. Substring matching is a repo-wide trap with a body count:
# the brand "Displayz" contains "display", and a set code "EB12" has been read as
# "12 boosters" and fired a false 🔥 great-deal flag (see scraper/deals.py).
_TYPE_KEYWORDS: dict[ProductType, tuple[str, ...]] = {
    ProductType.UPC: ("upc", "ultra premium"),
    # An ETB is natively a "Coffret Dresseur d'Élite", and "dresseur" is the half
    # of that phrase that survives every apostrophe a shop writes. It is kept
    # bare **here only**: this module describes, it does not select, so pulling a
    # "Nécessaire du Dresseur" into ETB costs a review-queue row, not an alert.
    # `deal_alert` refuses the bare word for that exact reason — it gates a buy
    # channel, where 38 of the 391 "dresseur" titles are not ETBs at all. Those
    # 38 are mis-typed in `history.db` and are Phase 5's, not this file's.
    ProductType.ETB: ("etb", "elite trainer", "dresseur"),
    ProductType.DISPLAY: ("display", "presentoir"),
    ProductType.HALF_DISPLAY: ("demi display", "half display"),
    # NOT bare "case": 172 real titles contain it as a portfolio pocket count
    # ("Portfolio 9 Cases") or as an accessory ("Deck Case", "Card Case"), and
    # none of those is a case of displays. What a real case title always does
    # instead is name its contents, which is :data:`_CASE_RE`'s job.
    ProductType.CASE: ("carton", "case de", "case of"),
    ProductType.BOOSTER_BOX: ("booster box",),
    ProductType.DUOPACK: (
        "duopack", "duo pack", "double pack", "pack de 2 boosters", "pack 2 boosters",
    ),
    ProductType.TRIPACK: (
        "tripack", "tri pack", "triple pack", "pack de 3 boosters", "pack 3 boosters",
    ),
    ProductType.BOOSTER_BUNDLE: ("booster bundle", "bundle"),
    ProductType.COFFRET: ("coffret", "pokebox", "poke box", "gift box", "premium collection"),
    ProductType.TIN: ("tin", "boite metal"),
    ProductType.BLISTER: ("blister",),
    ProductType.DECK: ("deck", "starter"),
    ProductType.BOOSTER: ("booster", "artset"),
    ProductType.ACCESSORY: (
        "sleeve", "protection", "protege", "acrylique", "acrylic", "portfolio",
        "classeur", "toploader", "playmat", "tapis", "deck box", "deck case",
        "rangement", "separateur", "probinder", "puzzle", "peluche", "boite vide",
    ),
}

# "Boîte de 36 boosters" / "Boîte x30 Boosters" — a display by another name, and
# too variable to spell out as keywords. Bare "boîte" is deliberately not a
# keyword: "Boite Métal", "Boite Vide ETB" and "Boite de Rangement" are all
# something else.
_BOOSTER_BOX_RE = re.compile(r"\bboites?\s*(?:de\s*)?(?:x\s*)?(?:\d+\s*)?boosters?\b")

# What a case can contain. Note "boite" is here but "pokeball" is not: the
# keyword "case de" already covers "Case de 6 Pokéball", while "9 Cases -
# Pokeball" is a binder.
_CASE_CONTENTS = (
    r"displays?|presentoirs?|boosters?|coffrets?|(?:solo\W?)?blisters?|tri\W?packs?|"
    r"bi\W?packs?|duo\W?packs?|bundles?|tins?|etb|dresseurs?|boites?|decks?|upc"
)

# "Case (12 Displays)", "Carton de 6 Display", "Case scellée de Tripack",
# "Case x24 boosters blisters", "Case ETB" — the shapes real titles use, and the
# reason bare "case" cannot simply be added as a keyword: 172 titles carry the
# token and 82 of them are binders, deck boxes and card cases.
#
# So the token only counts when it is followed by *what the case contains*, with
# either (a) nothing but connectives and counts in between, or (b) any prose at
# all provided an explicit count sits immediately before the contents, or (c)
# the contents named *before* the token, which is how English titles write it
# ("Elite Trainer Box Case"). Measured on the 11,239-title catalogue, the CASE
# rules type 90 of those 172 titles and every one of them is a real case; loosening it to "any few words in between" instead drags
# in "Clear Card Case - Devil Fruits" (via its "Deck Box" category) and "Dice
# and dice case" (via "Boites de rangement").
# "Caisse" is the French carton ("CAISSE ETB ME5", "Caisse scellée de 12
# tripacks"): all 26 live titles carrying it were cartons, every one typed as
# its contents (2026-11-16) — and a shop writing "- FRANCAIS" gives those rows
# an observed language, which is what lets a 189 € carton join the 15 €
# tripack board. Unlike "case" it never names storage, but it keeps the same
# "followed by its contents" requirement so one rule governs all three words.
_CASE_RE = re.compile(
    r"\b(?:cases?|cartons?|caisses?)\b(?:"
    r"(?:\W+(?:de|des|du|d|le|la|les|of|scellees?|scelles?|sealed|x?\d+|x))*"
    r"|"
    r"(?:(?!\b(?:pour|for)\b).){0,48}?\W\d+\s*(?:x\s*)?"
    r")\W+(?:%s)\b" % _CASE_CONTENTS
)

# English word order puts the container *before* the token: "Booster Display
# Case", "Elite Trainer Box Case", "Elite Trainer Case". Forward-only, the
# €1,229.99 ME05 display case sat in the €214.99 display group (5.7x) and the
# €749.99 ETB case in the €74.99 ETB group (10.0x). Matches 4 titles on the
# 11,239-title catalogue and mistypes none: the container noun has to be
# immediately before "case", which "Portfolio 9 cases" and "Binder 12 cases"
# never are.
_CASE_BACKWARD_RE = re.compile(
    r"\b(?:displays?|presentoirs?|etb|elite trainer(?: box)?|coffrets?|"
    r"booster box|dresseurs?)\W+cases?\b"
    # "TRIPACK caisse", "BLISTER caisse": the French token after its contents,
    # read with the same contents vocabulary as the forward rule.
    r"|\b(?:%s)\W+caisses?\b" % _CASE_CONTENTS
)

# Accessory words that :data:`scraper.deal_alert._ACCESSORY_KEYWORDS` does not
# carry, because the curated deal channels never had to name them. Additive on
# purpose: deal_alert is on the live Discord path and is not touched from here.
_ACCESSORY_EXTRA: tuple[str, ...] = (
    "deck box", "deck case", "separateur", "probinder", "puzzle", "peluche",
    "boite vide", "boite de rangement", "porte-cartes", "plumier",
    # Storage that names its own capacity: "Clear Case pour 6 Displays", "Case
    # rigide pour 36 boosters", "Card Case + 2 boosters offerts". Branch (b) of
    # _CASE_RE reads the count as a sealed case's contents, which then
    # auto-groups a 20 € sleeve into the same row as a 600 € carton.
    "card case", "clear case", "case de rangement", "cases de rangement",
)


def _type_pattern(keyword: str) -> re.Pattern[str]:
    """``"mini tin"`` -> a matcher for "mini tin", "mini-tin", "mini  tins"."""
    tokens = normalize(keyword).split()
    return re.compile(r"\b" + r"\W+".join(re.escape(t) for t in tokens) + r"s?\b")


_TYPE_PATTERNS: dict[ProductType, tuple[re.Pattern[str], ...]] = {
    kind: tuple(_type_pattern(kw) for kw in keywords)
    for kind, keywords in _TYPE_KEYWORDS.items()
}


def _accessory_leads(text_norm: str, position: int) -> bool:
    """True if an accessory word sits *before* the type keyword at ``position``.

    Word order is what separates "a protector **for** a display" from "a display
    **with** a protector" — reused wholesale from the curated deal channels,
    which learned it the hard way (a €20 acrylic sleeve undercuts every display
    target price). :data:`_ACCESSORY_EXTRA` widens the vocabulary without
    touching that module.
    """
    if _leads_with_accessory(text_norm, position):
        return True
    # ``<=`` rather than deal_alert's ``<``: an accessory whose *own* name starts
    # with the type keyword ("Deck Case", "Deck Box") begins at the very position
    # the type matched, so a strict comparison never sees it. The two only tie
    # when the accessory phrase contains the type word, which is exactly the case
    # this widening is for.
    return any(0 <= text_norm.find(kw) <= position for kw in _ACCESSORY_EXTRA)


def _type_matches(text_norm: str, kind: ProductType) -> list[int]:
    """Positions at which ``kind``'s keywords occur, fractions excluded.

    A "Demi Display" is half a display and must not read as one, so an occurrence
    qualified as a fraction is skipped here and picked up by HALF_DISPLAY —
    same rule, and the same helper, as the curated deal channels use.
    """
    positions = [
        match.start()
        for pattern in _TYPE_PATTERNS[kind]
        for match in pattern.finditer(text_norm)
        # Only DISPLAY can be fractioned away: HALF_DISPLAY's own keywords start
        # *at* the qualifier, so they are never themselves qualified.
        if kind is not ProductType.DISPLAY
        or not _qualifies_as_partial(text_norm, match.start(), "display")
    ]
    if kind is ProductType.BOOSTER_BOX:
        positions += [m.start() for m in _BOOSTER_BOX_RE.finditer(text_norm)]
    if kind is ProductType.CASE:
        positions += [m.start() for m in _CASE_RE.finditer(text_norm)]
        positions += [m.start() for m in _CASE_BACKWARD_RE.finditer(text_norm)]
    return positions


def extract_product_type(text_norm: str) -> ProductType:
    """The most specific product type the title names.

    Precedence is :class:`ProductType`'s declaration order. A title whose winning
    keyword is preceded by an accessory word is the accessory, not the product
    ("Protection Acrylique Display" is a sheet of plastic).
    """
    if _looks_like_single(text_norm):
        return ProductType.SINGLE
    for kind in ProductType:
        if kind in (ProductType.SINGLE, ProductType.OTHER):
            continue
        positions = _type_matches(text_norm, kind)
        if not positions:
            continue
        if kind is not ProductType.ACCESSORY and _accessory_leads(text_norm, min(positions)):
            return ProductType.ACCESSORY
        return kind
    return ProductType.OTHER


# --- lots ------------------------------------------------------------------

_LOT_RES: tuple[re.Pattern[str], ...] = (
    # "Lot de 12 Display", "Lot 2 ETB" — but NOT "Bundle (lot de 6 boosters)" or
    # "Display de 10 Bundle / Lot de Boosters", where "lot de boosters" spells out
    # one product's contents rather than naming a second product.
    re.compile(r"\blots?\s+(?!(?:de\s+)?(?:\d+\s*)?boosters?\b)"),
    re.compile(r"\bpack\s*:"),             # "Pack : ETB + Display - Nuit Noire"
    re.compile(r"^\s*\d+\s*x\s"),          # "2 x Tripack - ..."
)
# Deliberately absent: "case de|of" and "carton". They are container words, not
# lot markers — the outermost box a shop can name — and a title using one is
# spelling out its own contents, which is the single-SKU shape the joiner rule
# below exists to protect ("Case de 12 Displays", "Carton 10 Coffret Dresseur
# d'Élite", "Case de 24 Boosters sous blisters"). Matching them contradicted
# that rule from the other end: live they flagged 105 of the 151 case-typed
# titles as lots, and hand-reading all 105 found no lot among them — every one
# is one carton of one thing. Dropping them moved no other title (the corpus has
# no "carton of A + B"), and a genuine lot that happens to mention a case still
# reads as one through the rules above ("Lot de 5 Protections PVC Clear Case").

# Types whose co-occurrence means two *different* products in one listing. The
# containers are left out on purpose: a display is always "un display / boîte de
# 36 boosters", so counting BOOSTER, BOOSTER_BOX, BLISTER or TIN alongside it
# would call every second display a lot.
_LOT_SIGNIFICANT: frozenset[ProductType] = frozenset({
    ProductType.UPC, ProductType.ETB, ProductType.DISPLAY, ProductType.HALF_DISPLAY,
    ProductType.DUOPACK, ProductType.TRIPACK, ProductType.BOOSTER_BUNDLE,
    ProductType.COFFRET, ProductType.DECK,
})

# "Coffret" is simply French for "box", and the catalogue uses it as a *qualifier*
# on three more specific types rather than as a second product: "Coffret Dresseur
# d'Élite" is an ETB (500-odd titles spell it that way), "Coffret Collection Ultra
# Premium" is a UPC, "Coffret Bundle 6 Boosters" is a bundle. It still counts
# beside a display, because "Display ME01 + Coffret premium Méga-Florizarre"
# really is two products.
_LOT_SUBSUMED: dict[ProductType, frozenset[ProductType]] = {
    ProductType.ETB: frozenset({ProductType.COFFRET}),
    ProductType.UPC: frozenset({ProductType.COFFRET}),
    ProductType.BOOSTER_BUNDLE: frozenset({ProductType.COFFRET}),
}


# What sits *between* two product types when the listing really is two products:
# "1 Display + 1 ETB", "Foudre Noire & Flamme Blanche", "ETB et Tripack". Mere
# co-occurrence is not enough — measured on the catalogue, two significant types
# with no joiner between them is a *container*, not a lot ("Display de 10
# Bundles", "Display de 8 Decks", "Coffret Découverte 3 Decks"), and those are
# single SKUs another shop also sells. Requiring the joiner took the rule from
# ~41% precise to 100% on the 11,236-title corpus.
_LOT_JOINER_RE = re.compile(r"[+&]|\b(?:et|and|avec|with|plus)\b")


def _is_lot(text_norm: str) -> bool:
    """True if the listing sells several products together.

    Lots stay out of Phase 3's canonical grouping: "2 ETB + 2 bundles" has no
    single price-per-unit to compare against a plain ETB, and letting it in would
    make the cheapest-price board nonsense.

    Two ways in: one of :data:`_LOT_RES` says so outright, or two different
    significant types are named *and joined* (see :data:`_LOT_JOINER_RE`). The
    joiner is checked between **adjacent** types in reading order, so a joiner
    that belongs to something else in the title ("Écarlate et Violet", "Display
    + Protection Acrylique") cannot manufacture a lot out of a single product.
    """
    if any(pattern.search(text_norm) for pattern in _LOT_RES):
        return True
    found = {
        kind: positions
        for kind in _LOT_SIGNIFICANT
        if (positions := _type_matches(text_norm, kind))
    }
    subsumed = set().union(*(_LOT_SUBSUMED.get(k, frozenset()) for k in found)) \
        if found else set()
    occurrences = sorted(
        (position, kind)
        for kind, positions in found.items() if kind not in subsumed
        for position in positions
    )
    return any(
        kind is not next_kind and _LOT_JOINER_RE.search(text_norm[position:next_position])
        for (position, kind), (next_position, next_kind)
        in zip(occurrences, occurrences[1:])
    )


# --- pack count ------------------------------------------------------------

# Typical booster counts per type, mirroring config.DEAL_PACK_DEFAULTS so the two
# derivations of "how many boosters is this" cannot drift apart. Counts are
# typical, never exact.
_PACK_DEFAULTS: dict[ProductType, dict[str, int]] = {
    ProductType.DISPLAY: {"pokemon": 36, "one_piece": 24},
    ProductType.BOOSTER_BOX: {"pokemon": 36, "one_piece": 24},
    ProductType.HALF_DISPLAY: {"pokemon": 18, "one_piece": 12},
    ProductType.ETB: {"pokemon": 9},
    ProductType.UPC: {"pokemon": 15},
    ProductType.BOOSTER_BUNDLE: {"pokemon": 6, "one_piece": 6},
    ProductType.DUOPACK: {"pokemon": 2, "one_piece": 2},
    ProductType.TRIPACK: {"pokemon": 3, "one_piece": 3},
    ProductType.TIN: {"pokemon": 4},
    ProductType.BOOSTER: {"pokemon": 1, "one_piece": 1},
}

# Above this, a number in front of "booster" is not a count. "151 Booster Bundle"
# is a *set name* followed by a product type — the largest genuine single-unit
# count in the catalogue is a 36-booster display, and a real carton says so with
# a box multiplier ("12 boîtes de 24 boosters"), which is applied separately and
# is not capped.
_MAX_DIRECT_BOOSTERS = 60


def _explicit_pack_count(text_norm: str) -> int | None:
    """How many boosters the title itself *spells out*, or ``None``.

    Kept separate from the per-type default below because the two answer
    different questions: this one is evidence the shop wrote down, and
    :func:`_demote_bare_booster` is only allowed to act on evidence. The
    regexes are :mod:`scraper.deals`' own, reused rather than re-derived so the
    "``EB12`` is not 12 boosters" guard has exactly one implementation.
    """
    boosters = _BOOSTERS_RE.search(text_norm)
    if boosters is None:
        return None
    count = int(boosters.group(1))
    boxes = _BOXES_RE.search(text_norm)
    if boxes and boxes.start() < boosters.start():
        return count * int(boxes.group(1))
    if count <= _MAX_DIRECT_BOOSTERS:
        return count
    return None


def _pack_count(text_norm: str, kind: ProductType, game: str | None) -> int | None:
    """Roughly how many boosters the listing holds, or ``None``.

    Explicit beats derived: a number in the name wins, then the multiplier
    notation, then the per-type default.
    """
    count = _explicit_pack_count(text_norm)
    if count is not None:
        return count
    return _PACK_DEFAULTS.get(kind, {}).get(game or "")


# A title whose only type word is "booster" is graded BOOSTER — one pack — even
# when it says how many it holds, because :data:`_BOOSTER_BOX_RE` only knows the
# "boîte de N boosters" phrasing. 21 real listings say it another way ("Pack de
# 36 Boosters Ecarlate et Violet EV04", "One Piece OP-14 Pack de 24 Boosters"),
# and grading those as one booster puts a ~150 € display in the same group as
# the ~5 € single. So a *spelled-out* count re-grades the title, at the two
# thresholds the catalogue actually separates at:
#
# * **>= 12** is a sealed box — the smallest real one is a 12-tripack / 24-booster
#   display, and nothing in the catalogue packages 12+ loose boosters any other way.
# * **6..11** is a bundle, not a box. The 10 "Lot de 6 Boosters <set>" titles are
#   the same product as the "Bundle (lot de 6 boosters) <set>" the next shop
#   lists, and promoting them to BOOSTER_BOX would price a ~30 € six-pack as the
#   cheapest 36-booster display — the exact wrong merge this fix exists to stop.
#
# Below 6 nothing moves: a duopack/tripack already has its own type, and the
# rest are single boosters sold with a card or a sleeve.
_MULTI_BOOSTER_TYPES: tuple[tuple[int, ProductType], ...] = (
    (12, ProductType.BOOSTER_BOX),
    (6, ProductType.BOOSTER_BUNDLE),
)


def _demote_bare_booster(kind: ProductType, explicit_count: int | None) -> ProductType:
    """Re-grade a bare BOOSTER whose title spells out a multi-booster count."""
    if kind is not ProductType.BOOSTER or explicit_count is None:
        return kind
    for floor, regraded in _MULTI_BOOSTER_TYPES:
        if explicit_count >= floor:
            return regraded
    return kind


# --- language --------------------------------------------------------------

# Short codes are matched CASE-SENSITIVELY, against the raw title: their
# lowercase forms are ordinary French words that pepper product names ("en
# français", "vo" inside "vol"), while a real tag is upper-case. Same reasoning,
# and the same trap, as scraper.filters._LANG_CODE_RE.
#
# Deliberately absent: DE, IT, ES, EU, NL. "DE" alone appears 86 times in the
# corpus and every one of them is the French preposition inside a shouted title
# ("BOOSTER DE 12 CARTES"), which is exactly the false positive this table
# cannot afford.
_LANG_CODES: dict[str, str] = {
    "FR": "fr", "VF": "fr",
    "EN": "en", "ENG": "en", "ANG": "en", "US": "en", "UK": "en", "GB": "en",
    "JP": "jp", "JAP": "jp", "JPN": "jp", "VO": "jp",
    # ``KO`` as well as ``KR``: play-in tags its Korean stock "Pokémon KO" /
    # "One Piece KO" and declares no ``language_hint``, so without it those 26
    # titles fall through to ``effective``'s "French unless stated otherwise"
    # and a Korean 30-booster display prices the French 36-booster one.
    # Safe because it is matched as a *token*: ``\bKO\b`` hits those 26 titles
    # and nothing else in the 11,236-title corpus — "Collection K.O. Évoli"
    # does not match, because the dots break the token.
    "KR": "kr", "KO": "kr",
    "CN": "cn", "CHN": "cn",
}
_LANG_CODE_RE = re.compile(r"\b(%s)\b" % "|".join(sorted(_LANG_CODES, key=len, reverse=True)))

# Full words are unambiguous, so they are matched case-insensitively on
# accent-stripped text. The feminine/plural forms are spelled out: the trailing
# "e" of "japonaise" breaks a plain \b after the masculine "japonais".
_LANG_WORDS: tuple[tuple[str, str], ...] = (
    (r"francais(?:es?)?", "fr"),
    (r"anglais(?:es?)?|english", "en"),
    (r"japonais(?:es?)?|japanese", "jp"),
    (r"chinois(?:es?)?|chinese", "cn"),
    (r"coreen(?:nes?)?|korean", "kr"),
)
_LANG_WORD_RE = re.compile(
    "|".join(f"(?P<g{i}>\\b(?:{pattern})\\b)" for i, (pattern, _) in enumerate(_LANG_WORDS)),
    re.I,
)
_LANG_WORD_GROUPS = {f"g{i}": lang for i, (_, lang) in enumerate(_LANG_WORDS)}

# Regional-indicator pairs. 🇨🇵 (Clipperton) is in here on purpose: several shops
# use it for French because it renders as the same tricolour as 🇫🇷.
_LANG_FLAGS: dict[str, str] = {
    "\U0001F1EB\U0001F1F7": "fr",   # FR
    "\U0001F1E8\U0001F1F5": "fr",   # CP — the tricolour shops reach for by mistake
    "\U0001F1EC\U0001F1E7": "en",   # GB
    "\U0001F1FA\U0001F1F8": "en",   # US
    "\U0001F1EF\U0001F1F5": "jp",   # JP
    "\U0001F1F0\U0001F1F7": "kr",   # KR
    "\U0001F1E8\U0001F1F3": "cn",   # CN
    "\U0001F1E9\U0001F1EA": "de",   # DE
    "\U0001F1EE\U0001F1F9": "it",   # IT
    "\U0001F1EA\U0001F1F8": "es",   # ES
}
_LANG_FLAG_RE = re.compile("|".join(re.escape(flag) for flag in _LANG_FLAGS))


def _language_signals(text: str) -> list[tuple[int, str]]:
    """Every language tag in ``text``, as ``(position, language)``."""
    found = [
        (m.start(), _LANG_CODES[m.group(1)]) for m in _LANG_CODE_RE.finditer(text)
    ]
    found += [(m.start(), _LANG_FLAGS[m.group(0)]) for m in _LANG_FLAG_RE.finditer(text)]
    normalised = normalize(text)
    for match in _LANG_WORD_RE.finditer(normalised):
        for group, lang in _LANG_WORD_GROUPS.items():
            if match.group(group):
                found.append((match.start(), lang))
                break
    return sorted(found)


def extract_language(name: str, category: str = "") -> str | None:
    """The language a listing declares, or ``None`` when it declares none.

    Takes the **raw** strings, not normalised ones: the short codes are only safe
    to match case-sensitively (see :data:`_LANG_CODES`), and the flag emoji do
    not survive accent-stripping at all.

    The name wins over the category — a shop's "Pokémon Français" collection can
    still contain a title tagged ``[JAP]``, and the title is the more specific
    statement. **No default is applied here**: an untagged title returns ``None``
    and the "French unless stated otherwise" convention is applied in exactly one
    place, :func:`scraper.history.effective`, where it can be told apart from a
    tag the shop actually wrote.
    """
    for text in (name, category):
        signals = _language_signals(text or "")
        if signals:
            # First tag by position. Conflicts are rare (a title carries one
            # tag); when there is one, the leading tag is the shop's headline.
            return signals[0][1]
    return None


# --- sets ------------------------------------------------------------------

def _game_key(game) -> str | None:
    """``Game.POKEMON`` / ``"pokemon"`` -> ``"pokemon"``; anything else -> None."""
    value = getattr(game, "value", game)
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in ("pokemon", "one_piece") else None


def extract_set(text_norm: str, game, index: SetIndex) -> tuple[str | None, str]:
    """``(canonical set code, confidence)`` for a normalised title.

    Codes first (``high``), then set names (``medium``), then nothing (``low``).

    Both lookups are scoped to ``game``, and a product whose game is neither
    Pokémon nor One Piece gets no set at all. What the scoping buys is narrow
    and worth stating precisely: today the two games' indexes share the *token*
    ``EB`` (Pokémon's Épée & Bouclier, One Piece's Extra Booster) but map
    ``EB01``-``EB06`` to the same canonical strings, so for those the scoping
    changes no answer — the separation that matters is that ``game`` is part of
    Phase 3's grouping key. It starts changing answers the moment either index
    grows a token the other already owns (``OP14`` is One Piece's and Pokémon's
    index must never return it), and that is what it is here to prevent.
    """
    key = _game_key(game)
    if key is None:
        return None, LOW

    codes = index.codes.get(key, {})
    matched = [
        codes[token]
        for token in (
            _canonical_code(*m.groups()) for m in _CODE_TOKEN_RE.finditer(text_norm)
        )
        if token in codes
    ]
    if matched:
        # One Piece prints two codes on the crossover sets ("Display OP15-EB04"):
        # the Extra Booster is the product, the OP code is the wave it shipped
        # with. Everywhere else the first code in the title is the subject.
        for code in matched:
            if key == "one_piece" and code.startswith("EB"):
                return code, HIGH
        return matched[0], HIGH

    # A name match is one translation away from another set, so it is only
    # ``medium`` — and it is worth nothing at all when the title names *two*
    # sets side by side ("Coffret Poster Foudre Noire & Flamme Blanche",
    # "Duopack Évolution Céleste et Tempête Argentée"): picking either half
    # would merge a joint product into one real set's price board. 50 titles in
    # the corpus do this, and every one of them is genuinely two sets, so the
    # ambiguity is resolved by declining to answer.
    #
    # "Disjoint" is what separates that from mere nesting: "the best vol. 2"
    # also matches "the best", but *inside* the winning span, and the
    # longest-name-first ordering already resolved it.
    named = [
        (code, match.start(), match.end())
        for code, pattern in index.aliases.get(key, ())
        for match in (pattern.search(text_norm),)
        if match
    ]
    if not named:
        return None, LOW
    code, start, end = named[0]
    for other, other_start, other_end in named[1:]:
        if other != code and (other_end <= start or other_start >= end):
            return None, LOW
    return code, MEDIUM


# --- the whole thing -------------------------------------------------------

def _attr(product_like, field: str, default=""):
    """Read ``field`` off a Product, a sqlite3.Row, or a plain dict."""
    if hasattr(product_like, field):
        return getattr(product_like, field) or default
    try:
        value = product_like[field]
    except (TypeError, KeyError, IndexError):
        return default
    return default if value is None else value


def classify(product_like, index: SetIndex) -> Classification:
    """Derive everything this module knows about one product.

    ``product_like`` is anything carrying ``name``, ``game`` and ``category`` — a
    :class:`~scraper.models.Product`, a ``sqlite3.Row`` from ``products``, or a
    dict.

    ``category`` is a **fallback, never a tiebreaker**. It decides nothing on its
    own: the set, the lot flag and the pack count are read from the title alone,
    and the type only falls back to the category when the title names no type at
    all. A shop's "Coffret Pokémon" collection contains mini tins and pokébox
    alike, so letting the category join the type vote turned every one of them
    into a coffret — the same "category is a hint, not truth" trap that has
    silently dropped hundreds of real products before (see CLAUDE.md, "Trust
    recon's observations", and ``Product.category``'s two consumers).
    """
    name = str(_attr(product_like, "name"))
    category = str(_attr(product_like, "category"))
    game = _attr(product_like, "game", None)

    name_norm = normalize(name)

    set_code, confidence = extract_set(name_norm, game, index)
    product_type = extract_product_type(name_norm)
    if product_type is ProductType.OTHER and category:
        product_type = extract_product_type(normalize(f"{name} {category}"))
    # Only the *title's* own count may re-grade the type — the category never
    # names a quantity, and the per-type default would re-grade every booster.
    product_type = _demote_bare_booster(product_type, _explicit_pack_count(name_norm))
    return Classification(
        set_code=set_code,
        product_type=product_type,
        language=extract_language(name, category),
        pack_count=_pack_count(name_norm, product_type, _game_key(game)),
        is_lot=_is_lot(name_norm),
        confidence=confidence,
    )

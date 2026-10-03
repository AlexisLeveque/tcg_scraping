"""CardLabTCG scraper — Shopify ``products.json`` (no HTML parsing).

Store-wide root catalogue in one request (``iter_collection_products`` with
``handle=None``), all 244 products fit in one ``limit=250`` page. The catalogue
is genuinely mixed (Pokémon, One Piece, a handful of Yu-Gi-Oh!) and neither
``product_type`` nor ``tags`` reliably say which — 90% of titles don't even
contain a bare "pokemon"/"one piece" keyword. So the plugin builds a
title+``body_html`` game classifier (set-code prefixes, keyword phrases,
character names, all word-boundary matched to avoid substring false positives
like "ace" inside "Emeralda") and writes the result into ``category``, which is
what ``filters.is_target`` and the deal rules actually read. See
specs/cardlabtcg.md for the full evidence and the validated classifier.

Every sealed product is yielded regardless of whether the classifier could
attribute a game — Yu-Gi-Oh! products and the residual unclassified ones simply
fail the game-keyword gate downstream and are never tracked.

Two additions from the 2026-10-03 coverage audit:

- **The shop's own vendor is a game signal.** Pokémon stock is published under
  the vendor "Poke-Lab™" (63 products, every one of them Pokémon), and 13 of
  those had a title and body the classifier could not attribute — the in-stock
  "Display Sun & Moon Dream Come True / All Stars Collection" and "Booster Super
  Electric Breaker" among them. When the classifier finds no game, that vendor
  answers for it. ("Premium Trainer Box", the 14th, joins the keyword list.)
- **Single cards and Elite Lab Bags are dropped** — a class the core cannot tell
  from sealed stock, ~50 of them tracked. A single is read by the plugin's own
  token rules (``classify`` describes products, it never selects them): a card
  number ("142/103", "OP05-119"), a grading token, and the shapes this shop
  writes its promos in ("131/M-P", "P-084", "No.006", a trailing "- SAR"/"- AR"
  rarity).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price, iter_collection_products

_YUGIOH_RE = re.compile(r"\b(yu-gi-oh|yugioh)\b")

_POKEMON_CODE_RE = re.compile(
    r"\b(sv\d{1,2}[a-z]?|ev\d{1,2}(\.\d)?|me\d{1,2}(\.\d)?|"
    r"s\d{1,2}[a-z]?|sm\d{1,2}[a-z]?|xy\d{1,2}|bw\d{1,2}|"
    r"dp\d{1,2}|cp\d{1,2}|m\d[a-z]?|l\d{1,2}|eb(0[5-9]|1[0-2]))\b"
)
_POKEMON_KEYWORDS = [
    "pokemon", "pokedex", "gold star", "crystal", "mcdonald", "mcdonalds",
    "collect 151", "elite lab", "gem pack", "carddass", "etb", "151",
    "evolutions prismatiques", "rivalites destinees", "flamme blanche",
    "foudre noire", "fable nebuleuse", "hero transcendants",
    "heros transcendants", "flammes fantasmagoriques", "premium trainer box",
]
_POKEMON_NAMES = [
    "pikachu", "charizard", "dracaufeu", "mewtwo", "mew", "zekrom",
    "reshiram", "kyurem", "genesect", "florizarre", "venusaur", "squirtle",
    "carapuce", "suicune", "raikou", "entei", "lugia", "celebi", "umbreon",
    "noctali", "nymphali", "mentali", "aquali", "givrali", "farfaduvet",
    "frison", "moyade", "trioxhydre", "majaspic", "keldeo", "meloetta",
    "victini", "zeraora", "eevee", "evoli", "gengar", "charmander",
]
_POKEMON_WORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in _POKEMON_KEYWORDS + _POKEMON_NAMES) + r")\b"
)

# `EB` is One Piece's *Extra Booster* AND Pokemon's *Epee & Bouclier* - the same
# collision scraper/classify.py only escapes by scoping its code index per game.
# One Piece has shipped EB01-EB04; Pokemon's EB run goes to EB12. So the low
# numbers stay One Piece (all 7 in the fixture are EB02/EB03/EB04, and four of
# them carry no other One Piece token, so dropping `eb` outright would lose
# them) and EB05+ is Pokemon. REVISIT when One Piece ships EB05: at that point
# the number stops separating the two games and a bare code cannot be attributed.
_ONEPIECE_CODE_RE = re.compile(r"\b(op\d{1,2}|st\d{1,2}|eb0?[1-4]|prb\d{1,2}|p-\d+)\b")
_ONEPIECE_KEYWORDS = ["one piece", "natsucomi", "saikyo jump", "v-jump"]
_ONEPIECE_NAMES = [
    "luffy", "zoro", "chopper", "kaido", "shanks", "boa hancock", "nami",
    "sanji", "franky", "brook", "jinbe", "robin", "usopp", "trafalgar",
    "doflamingo", "xebec", "teach", "roger", "law",
]
_ONEPIECE_WORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in _ONEPIECE_KEYWORDS + _ONEPIECE_NAMES) + r")\b"
)

# Matched against the RAW body_html, never the tag-stripped text: `<` is the
# stop character that ends the sentence at its element boundary. Run over
# stripped text there is no `<` left, so the match ran on into the next
# paragraphs and 35 of the 52 release strings became an 80-char blob of
# marketing prose - which `Product.snapshot()` stores and the Discord embed
# renders verbatim in its "Sortie" field.
_RELEASE_RAW_RE = re.compile(
    r"(exp[ée]dition pr[ée]vue|sortie pr[ée]vue|date de sortie)[^.<\n,]{0,80}", re.I
)
# What actually makes a product a pre-order. Deliberately EXCLUDES the bare
# "date de sortie", which on this store is a spec-sheet line stating a *past*
# date ("Date de sortie au Japon 21 octobre 2022") on ordinary sold-out stock:
# 38 fixture products have it as their only signal, and reading it as a
# pre-order tell graded 37 of the 68 COMING_SOON rows wrongly, fired
# PREORDER_OPEN instead of BACK_IN_STOCK on their restock, and - because the
# wording never changes - made EventType.RELEASED unreachable for all of them.
_PREORDER_SIGNAL_RE = re.compile(
    r"precommande|sortie annoncee|expedition prevue|sortie prevue", re.I
)

_TAG_RE = re.compile(r"<[^>]+>")
# <style>/<script> CONTENTS survive a bare tag strip (20 fixture bodies carry a
# style block), and the classifier would then read CSS: `\b151\b` matches an
# ordinary `rgb(255, 151, 0)`, which would silently reclassify a One Piece
# product as Pokemon - or, if both games then match, drop it to no category at
# all. Remove the whole element before stripping the remaining tags.
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.I | re.S)


def _text(body_html: str) -> str:
    """HTML body -> plain text, with script/style contents removed first."""
    return _TAG_RE.sub(" ", _SCRIPT_STYLE_RE.sub(" ", body_html))

# Title keyword -> product type label, checked in order (first match wins).
_TYPE_KEYWORDS = [
    ("display", "Display"),
    ("booster", "Booster"),
    ("coffret", "Coffret"),
    ("etb", "ETB"),
    ("deck", "Deck"),
    ("bundle", "Bundle"),
    ("case", "Case"),
    ("carte", "Carte"),
]


# The vendor the shop publishes its Pokémon stock under ("Poke-Lab™", once
# "Poke-Lab"): 63 products on 2026-10-03, all Pokémon. One Piece and Yu-Gi-Oh!
# share the generic "CardLab™" vendor, so only this one carries a game.
_POKEMON_VENDOR_RE = re.compile(r"^poke\W?lab\b")

# The shapes this shop writes a single card in, as tokens — the plugin's own
# rule (`classify` describes products, it never selects them):
# - a card number: "Lugia 142/103", "Monkey D. Luffy Manga OP05-119";
# - a grading token: "PSA 10";
# - a promo number: "Pikachu ex 131/M-P", "Victini ex BWR 288/SV-P",
#   "Baggy P-084 Gold SP", "Charizard No.006 Base Set";
# - a trailing rarity: "Mewtwo de Rocket Exclusif ELB - SAR".
_SINGLE_RE = re.compile(
    r"(?<!\d)\d{1,3}/\d{2,3}(?!\d)|(?<![a-z0-9])[a-z]{1,4}-?\d{1,3}-\d{2,3}(?![a-z0-9])"
    r"|\b(?:psa|bgs|cgc)\s*\d"
    r"|\b\d{1,3}/[a-z]{1,4}-p\b|\bp-\d{3}\b|\bno\.\s?\d{1,3}\b"
    r"|\W(?:sar|ar|sr|ur|sp)\s*$"
)
# The shop's bag accessory ("Elite Lab Bag™ \"Card Edition\"").
_BAG_RE = re.compile(r"\belite lab bag\b")


def _is_single_or_bag(title: str) -> bool:
    """True for a single card or a bag — a class the core cannot tell apart."""
    norm = normalize(title)
    return bool(_SINGLE_RE.search(norm) or _BAG_RE.search(norm))


def _detect_game(title: str, body: str) -> str | None:
    """Return "Pokémon" / "One Piece" / ``None`` per the spec's validated rules."""
    norm_title = normalize(title)
    norm_full = normalize(title) + " " + normalize(body)

    if _YUGIOH_RE.search(norm_full):
        return None

    is_pokemon = bool(
        _POKEMON_CODE_RE.search(norm_title) or _POKEMON_WORD_RE.search(norm_full)
    )
    is_onepiece = bool(
        _ONEPIECE_CODE_RE.search(norm_title) or _ONEPIECE_WORD_RE.search(norm_full)
    )

    if is_pokemon and is_onepiece:
        # Ambiguous — do not guess (project-wide "no set code, no guess" rule).
        return None
    if is_pokemon:
        return "Pokémon"
    if is_onepiece:
        return "One Piece"
    return None


# The catalogue is genuinely mixed (FR / JP / CN), so a blanket `language_hint`
# would be wrong. Without a per-product language an untagged import defaults to
# French (filters.is_french) and becomes eligible for the French-only curated
# deal channels - 199 of the 210 tracked products read as French, ~100 of which
# say so nowhere. The store states it outright in a "Langue : Japonais" spec
# line (76 bodies) and tags many titles; that is what is read here. NOTE the
# body signal is the explicit "Langue :" line only - never a bare "Japon",
# which appears in "date de sortie au Japon" on French-language products and
# describes the set's original release, not what is in the box.
_LANG_BODY_RE = re.compile(
    r"langue\s*:?\s*(japonais|chinois|anglais|coreen|francais)", re.I
)
_LANG_TITLE_RES = [
    ("jp", re.compile(r"\b(jap|japonais|japonaise|japan|jp|jpn)\b")),
    ("cn", re.compile(r"\b(cn|chinois|chinoise|chinese)\b")),
    ("en", re.compile(r"\b(eng|anglais|anglaise|english)\b")),
    ("fr", re.compile(r"\b(fr|francais|francaise)\b")),
]
_LANG_WORD_TO_CODE = {
    "japonais": "jp",
    "chinois": "cn",
    "anglais": "en",
    "coreen": "kr",
    "francais": "fr",
}


def _detect_language(title: str, body: str) -> str | None:
    """Return "jp"/"cn"/"en"/"kr"/"fr", or None when the store doesn't say."""
    m = _LANG_BODY_RE.search(normalize(body))
    if m:
        return _LANG_WORD_TO_CODE.get(m.group(1))
    norm_title = normalize(title)
    for code, pattern in _LANG_TITLE_RES:
        if pattern.search(norm_title):
            return code
    return None


def _detect_type(title: str) -> str:
    norm_title = normalize(title)
    for keyword, label in _TYPE_KEYWORDS:
        if re.search(r"\b" + re.escape(keyword) + r"\b", norm_title):
            return label
    return ""


@register
class CardLabTcg(BaseScraper):
    name = "cardlabtcg"
    base_url = "https://cardlabtcg.com"
    # Shopify rate-limits per client IP across every store it hosts.
    throttle_group = "shopify"
    # Every Shopify site here is fetched via a real browser TLS fingerprint.
    impersonate = "chrome"
    # No game_hint: the catalogue is genuinely mixed (Pokémon + One Piece +
    # Yu-Gi-Oh!) — the classifier below writes the game into `category`
    # instead, which is what `is_target` actually reads.

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self):  # handle=None -> root catalogue
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        product_id = p.get("id")
        handle = p.get("handle")
        variants = p.get("variants") or []
        if not product_id or not handle or not variants:
            return None

        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        title = (p.get("title") or "").strip()
        if _is_single_or_bag(title):
            return None
        body_html = p.get("body_html") or ""
        body = _text(body_html)

        game = _detect_game(title, body)
        if game is None and _POKEMON_VENDOR_RE.search(
            normalize(p.get("vendor") or "")
        ) and not _YUGIOH_RE.search(normalize(title)):
            game = "Pokémon"
        if game is None:
            category = ""  # no game token -> correctly untracked by is_target
        else:
            product_type = _detect_type(title)
            category = f"{game} {product_type}".strip()

        norm_body = normalize(body)
        if _PREORDER_SIGNAL_RE.search(norm_body):
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

        # Against the raw HTML - see _RELEASE_RAW_RE.
        release_match = _RELEASE_RAW_RE.search(body_html)
        images = p.get("images") or []

        return Product(
            id=str(product_id),
            name=title,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=" ".join(release_match.group(0).split()) if release_match else None,
            availability=availability,
            image_url=images[0].get("src") if images else None,
            category=category,
            language=_detect_language(title, body),
        )

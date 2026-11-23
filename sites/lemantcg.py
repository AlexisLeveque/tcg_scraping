"""Léman TCG scraper — Shopify ``products.json`` JSON API, no HTML scraping.

The store-wide catalogue is 8 900 products, ~80 % of them singles, so a root
crawl is out. Instead a **covering set of sealed collections** (see
``specs/lemantcg.md``, measured 2026-11-15) plus page 1 of the root listing —
the newest 250 products, the safety net for a product not yet shelved. That is
8 requests per run: ``produits-scelles`` spans two pages, the rest one each.
Products overlap across listings, so they are deduped by id.

**A product is its first variant.** The shop folds several SKUs into one
product and, unlike its peers, always lists the one the title names first:
``Display (30 boosters)`` before ``Booster``, ``Propre`` before ``Abimé``, the
unit before the ``6 (case scellée)``. Price *and* availability come from that
one variant — ``cheapest_orderable_price`` / ``any(available)`` would alert a
sold-out display as "in stock at 4 €" because a loose booster is.

**Availability.** The only pre-order tell is the ``précommandes`` tag, which is
never removed after release, so it only counts while the product is recent
(``PREORDER_WINDOW_DAYS`` since ``published_at``). Live pre-order → ``PREORDER``
when orderable, ``COMING_SOON`` when not; otherwise ``IN_STOCK`` /
``OUT_OF_STOCK``. Sold-out products stay listed, so ``absence_means_unavailable``
stays False.

**Scope.** Singles, graded cards, in-store events, accessories/merchandise and
other games' sealed product are excluded as *classes* the core cannot tell from
Pokémon / One Piece sealed once ``category`` names the game; what counts as a
target stays with the core. Nothing structured carries the game (``vendor`` is
the distributor), so it is read from the title: One Piece if named, no game if
another game is, else Pokémon.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

# Hard-coded handles, no discovery request. A renamed one 404s and, being
# ``strict``, goes red instead of reading as an empty shelf.
LISTINGS = (
    "precommandes-1",
    "produits-scelles",
    "one-piece",
    "japonais",
    "chinois",
    "pokebox-et-tin",
)

PREORDER_TAG = "précommandes"
# The tag outlives the pre-order (two Lorcana items were still tagged 158 days
# after publication); every live Pokémon / One Piece one was < 30 days old.
PREORDER_WINDOW_DAYS = 120

ONE_PIECE_RE = re.compile(r"one\s?piece|\bheroines?\b|\b(?:OP|PRB|ST)-?\d{2}\b", re.I)
# Whole words only: "magic" inside "Magicarpe" (Magikarp) is a Pokémon.
OTHER_GAMES_RE = re.compile(
    r"\b(?:lorcana|mtg|magic(?:\s+the\s+gathering)?|riftbound|dragon\s?ball|"
    r"naruto|kayou|topps|yu-?gi-?oh|star\s?wars|funko|pop\s?mart|ravensburger|"
    r"wizards of the coast|digimon|union\s?arena|weiss)\b",
    re.I,
)
# Variants that are a size / condition ladder of one product (display vs
# booster, display vs case, propre vs abîmé): the first is the one the title
# names. Anything else (colour / character variants) is a set of sibling SKUs,
# any of which being orderable makes the product orderable.
LADDER_VARIANT_RE = re.compile(
    r"\b(?:display|booster|case|carton|ab[iî]m[ée]|propre)\b|\(\s*\d+", re.I
)

# Singles and graded cards.
SINGLE_TITLE_RE = re.compile(
    r"carte\s?one\s?piece|\bcarte\s+pok[eé]mon\b|^[a-z]{1,3}\d{1,2}-\d+\s+-\s|"
    r"\b(?:psa|cgc|bgs|ccc)\s?\d",
    re.I,
)
# In-store events and tournament entries.
EVENT_RE = re.compile(r"\bPAF\b|\bdraft night\b|\bleague challenge\b", re.I)
# Accessories and merchandise, by the shop's own product_type.
EXCLUDED_TYPES = {
    "carte", "protections", "toploader", "classeur", "casquette", "figurine",
    "funko pop",
}
EXCLUDED_TYPE_PREFIXES = ("tapis", "livre")
EXCLUDED_TAGS = {"derives"}
MERCH_RE = re.compile(
    r"^\s*figurine\b|\b(?:phoenix shield|ultra\s?pro|casquette|gourde|mug|serviette|puzzle|"
    r"model kit|peluche|sleeves?|playmat|tapis de jeu)\b",
    re.I,
)

TYPES = (
    (r"(?:duo|double)\s*(?:pack|display)s?", "Duo pack"),
    (r"tri\s*pack", "Tripack"),
    (r"display", "Display"),
    (r"blisters?", "Blister"),
    (r"bundle", "Bundle"),
    (r"etb|dresseur\s+d.?[ée]lite", "ETB"),
    (r"pok[eé]box|coffret", "Coffret"),
    (r"booster", "Booster"),
    (r"tin", "Tin"),
    (r"deck", "Deck"),
    (r"upc|ultra-?premium", "UPC"),
)
TYPE_RES = tuple((re.compile(rf"\b(?:{pat})\b", re.I), label) for pat, label in TYPES)

# The shop's own language words, after ``classify.extract_language`` (which
# reads the flag emoji and the bracketed codes). Short codes are UPPER-CASE
# only: lowercase "en" is the French preposition ("Booster en loose"). The
# title wins over the ``japonais`` tag, which also sits on Korean displays.
LANGUAGE_TOKENS = (
    (re.compile(r"\b(?:JPN|JAP)\b|(?i:\bjaponaise?\b)"), "jp"),
    (re.compile(r"(?i:\bcor[ée]en(?:ne)?\b)"), "kr"),
    (re.compile(r"\b(?:CH|CN)\b|(?i:\bchinoise?\b)"), "cn"),
    (re.compile(r"\bEN\b|(?i:\b(?:anglais|english)\b)"), "en"),
)


@register
class LeManTCG(BaseScraper):
    name = "lemantcg"
    base_url = "https://lemantcg.fr"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        now = datetime.now(timezone.utc)
        for handle in LISTINGS:
            for p in iter_collection_products(self, handle, strict=True):
                yield from self._once(p, seen, now)
        # Newest 250 of the whole store (page 1 only): a product not yet in
        # any collection.
        for p in iter_collection_products(self, None, head_only=True, max_pages=1):
            yield from self._once(p, seen, now)

    def _once(self, p: dict, seen: set[str], now: datetime) -> Iterable[Product]:
        # The listings overlap heavily: dedupe before parsing, not after.
        pid = str(p.get("id") or "")
        if not pid or pid in seen:
            return
        seen.add(pid)
        product = self._parse_product(p, now)
        if product is not None:
            yield product

    def _parse_product(self, p: dict, now: datetime | None = None) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it.

        ``now`` is injectable so the pre-order window is testable.
        """
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None
        title = " ".join(f.title.split())
        ptype = (p.get("product_type") or "").strip()
        tags = [str(t) for t in (p.get("tags") or [])]
        if _out_of_scope(title, ptype, tags):
            return None

        variants = [v for v in p.get("variants") or [] if isinstance(v, dict)]
        if len(variants) > 1 and not any(
            LADDER_VARIANT_RE.search(str(v.get("title") or "")) for v in variants
        ):
            # Sibling SKUs (one starter deck per colour): orderable if any is.
            available = any(v.get("available") for v in variants)
            price = cheapest_orderable_price(variants)
        else:
            # A ladder: variants[0] is the product the title names, and
            # f.price / f.available already read it (positive price only).
            available, price = f.available, f.price
        pending = self._is_live_preorder(p, tags, now)
        if available:
            availability = Availability.PREORDER if pending else Availability.IN_STOCK
        else:
            availability = (
                Availability.COMING_SOON if pending else Availability.OUT_OF_STOCK
            )

        return Product(
            id=f.id,
            name=title,
            url=f.url,
            price=price,
            availability=availability,
            image_url=f.image_url,
            category=self._category(title, ptype),
            language=self._language(title, tags),
        )

    @staticmethod
    def _is_live_preorder(p: dict, tags: list[str], now: datetime | None) -> bool:
        if PREORDER_TAG not in (t.lower() for t in tags):
            return False
        published = _parse_dt(p.get("published_at"))
        if published is None:
            return False
        now = now or datetime.now(timezone.utc)
        return now - published <= timedelta(days=PREORDER_WINDOW_DAYS)

    @staticmethod
    def _game(title: str) -> str | None:
        if ONE_PIECE_RE.search(title):
            return "One Piece"
        if OTHER_GAMES_RE.search(title):
            return None
        return "Pokémon"

    @classmethod
    def _category(cls, title: str, ptype: str) -> str:
        """Game + type. The title's own type wins over ``product_type``, which
        contradicts titles (a deck coffret typed "booster japonais", a carton
        of tripacks typed "case blister")."""
        game = cls._game(title)
        label = next((lab for rx, lab in TYPE_RES if rx.search(title)), "") or ptype
        return " ".join(x for x in (game, label) if x)

    @staticmethod
    def _language(title: str, tags: list[str] | None = None) -> str | None:
        lang = extract_language(title)
        if lang:
            return lang
        for rx, code in LANGUAGE_TOKENS:
            if rx.search(title):
                return code
        # The ``chinois`` tag is reliable (unlike ``japonais``, on Korean stock).
        if tags and "chinois" in (t.lower() for t in tags):
            return "cn"
        return None


def _out_of_scope(title: str, ptype: str, tags: list[str]) -> bool:
    lowered = ptype.lower()
    if lowered in EXCLUDED_TYPES or lowered.startswith(EXCLUDED_TYPE_PREFIXES):
        return True
    low_tags = {t.lower() for t in tags}
    if low_tags & EXCLUDED_TAGS or any(t.endswith("-carte") for t in low_tags):
        return True
    if SINGLE_TITLE_RE.search(title) or EVENT_RE.search(title) or MERCH_RE.search(title):
        return True
    if OTHER_GAMES_RE.search(ptype) or OTHER_GAMES_RE.search(" ".join(tags)):
        return True
    return bool(OTHER_GAMES_RE.search(title) and not ONE_PIECE_RE.search(title))


def _parse_dt(raw) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

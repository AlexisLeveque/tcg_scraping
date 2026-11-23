"""GM Cards & Toys scraper — Shopify ``products.json`` JSON API.

One request per run (``specs/gmcardsandtoys.md``): the store-wide root
``/products.json?limit=250`` (71 products at recon, 2026-11-15, one page). The
``/fr-fr`` feed is identical, so the root is read. Prices are TTC EUR.

**Availability.** The shop's "Précommandes" nav link points at tag ``PRECO``:
tagged and orderable is ``PREORDER``, tagged and not orderable ``COMING_SOON``.
Otherwise ``IN_STOCK`` / ``OUT_OF_STOCK``. No pre-order existed at recon, so the
PRECO path is covered by a synthetic test only. Sold-out products stay listed,
so ``absence_means_unavailable`` stays False.

**Game.** Titles rarely say "Pokémon", so ``category`` is ``"Pokémon <type>"``
(the type word read from the *title*; handles are frozen slugs that contradict
titles). The shop sells no One Piece, but a title naming it is labelled so.

Scoped out as classes (not target decisions): accessories, damaged items
(tag ``defaut``), Lorcana and Harry Potter.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.dates_fr import is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

# Damaged-but-sealed ("defaut") stays: it is still a sealed product, and
# dropping it would re-decide what is tracked rather than scope out a class.
SKIP_TAGS = frozenset({"accessoires", "lorcana"})
HARRY_POTTER_RE = re.compile(r"\bharry potter\b", re.I)
ONE_PIECE_RE = re.compile(r"\bone[ -]?piece\b", re.I)
# Another game's wording: no game label, so an item whose LORCANA tag is
# missing (Lorcana titles say "Chapitre 13", never "Lorcana") is not tracked
# and alerted as Pokémon. Tags are not complete here: a sealed ETB has none.
OTHER_GAMES_RE = re.compile(
    r"\b(?:lorcana|disney|chapitre|yu-?gi-?oh|magic|riftbound|dragon\s*ball|"
    r"naruto|star\s*wars|altered|digimon|gundam|union\s*arena|"
    r"flesh\s*(?:and|&)\s*blood|weiss)\b",
    re.I,
)
# The pre-order tell: the nav's "Précommandes" points at tag PRECO, but no live
# example exists yet, so any spelling of it in a tag or the title counts.
PREORDER_RE = re.compile(r"\bpr[ée]co(?:mmandes?)?\b", re.I)
# Upcoming drops carry their date in the title: "… - FRANCAIS (28/08/26)".
# Read into ``release`` and cut from the name: left in, "28/08" reads as a
# card number to classify and types a sealed Pokébox as a single. A future date
# is itself the pre-order tell (the PRECO tag has no live example yet).
TITLE_DATE_RE = re.compile(r"\s*\((\d{1,2}/\d{1,2}/\d{2,4})\)")

# Most specific first: "Demi-Display" before "Display", a case before its contents.
TYPE_WORDS = (
    ("Demi-Display", re.compile(r"\bdemi-?display\b", re.I)),
    ("Caisse", re.compile(r"\bcaisse\b", re.I)),
    # "Display mini tins": a display *of tins*, not a 36-booster display.
    ("Mini Tin", re.compile(r"\bmini\s?tins?\b", re.I)),
    ("Display", re.compile(r"\bdisplay\b", re.I)),
    ("ETB", re.compile(r"\betb\b", re.I)),
    ("UPC", re.compile(r"\bupc\b", re.I)),
    ("Bundle", re.compile(r"\bbundle\b", re.I)),
    ("Tripack", re.compile(r"\btri-?pack\b", re.I)),
    ("Duopack", re.compile(r"\bduo-?pack\b", re.I)),
    ("Pokébox", re.compile(r"\bpok[ée]box\b", re.I)),
    ("Coffret", re.compile(r"\bcoffrets?\b", re.I)),
    ("Booster", re.compile(r"\bboosters?\b", re.I)),
)


@register
class GmCardsAndToys(BaseScraper):
    name = "gmcardsandtoys"
    base_url = "https://gmcardsandtoys.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None
        tags = {str(t).lower() for t in (p.get("tags") or [])}
        if tags & SKIP_TAGS or HARRY_POTTER_RE.search(f.title):
            return None
        title = " ".join(f.title.split())
        date = TITLE_DATE_RE.search(title)
        release = date.group(1) if date else None
        name = TITLE_DATE_RE.sub("", title).strip()
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        preorder = (
            any(PREORDER_RE.search(t) for t in tags)
            or PREORDER_RE.search(title)
            or (release is not None and is_future(release))
        )
        if preorder:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )
        if ONE_PIECE_RE.search(name):
            game = "One Piece"
        elif OTHER_GAMES_RE.search(name):
            game = None
        else:
            game = "Pokémon"
        type_word = next((w for w, rx in TYPE_WORDS if rx.search(name)), None)

        return Product(
            id=str(f.id),
            name=name,
            url=f.url,
            price=cheapest_orderable_price(variants),
            release=release,
            availability=availability,
            image_url=f.image_url,
            category=" ".join(x for x in (game, type_word) if x),
            language=extract_language(name),
        )


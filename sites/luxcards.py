"""LuxCards scraper — Shopify root ``products.json`` JSON API (Luxembourg).

One request per run: the whole store is ~63 products, so the root feed at
``limit=250`` ends on a short page (``specs/luxcards.md``, recon 2026-11-16).
Prices are EUR, VAT already included (verified against the storefront).

The game comes from the ``Pokemon`` / ``OP`` tag. ``category`` is
``"<game> <type>"`` where the shop's English ``Booster Box`` is a **display**
(24 / 30 boosters) and is written as such, so deal typing and classification
read it as one rather than as a single pack: ``"Pokémon Display"``,
``"One Piece Booster"`` (a single pack), ``"Pokémon Coffret"``.

**Multi-variant** "Avec Shrink" / "Sans Shrink" are the same box:
availability is any variant orderable, price ``cheapest_orderable_price``.

**Availability.** ``IN_STOCK`` / ``OUT_OF_STOCK``; the shop keeps sold-out items
listed, so ``absence_means_unavailable`` stays False. No pre-order tell exists
today; defensively, a whole-word "précommande" / "pre-order" in the title or
tags (never the body prose) maps to ``COMING_SOON`` / ``PREORDER``.

**Language** is the title first, then the ``JP`` / ``KR`` tags (JP titles do not
say Japanese), then the body's "(japonais)" / "(coréen)".

The promo single ("Carte Promo …", typed Booster Box) is scoped out as a class.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

GAME_TAGS = {"pokemon": "Pokémon", "op": "One Piece"}
LANGUAGE_TAGS = {"jp": "jp", "kr": "kr"}
# The description states the language in parentheses: "(japonais)", "(coréen)".
# Only that form counts — a bare word in prose ("comme la version japonaise")
# is not a statement about this product.
BODY_LANGUAGE_RE = re.compile(r"\((japonais|cor[ée]en)\)", re.I)
BODY_LANGUAGES = {"japonais": "jp", "coréen": "kr", "coreen": "kr"}
# A Booster Box holds 10, 20, 24 or 30 boosters depending on the set and the
# region (JP/KR high-class sets hold 10), which the per-game default (36 / 24)
# gets badly wrong — a 149,90 € 10-pack box read as 4,16 €/booster and 🔥.
# The description says it ("contient 30 boosters"), so the count goes into
# ``category``, where deals.pack_count reads an explicit number.
BOOSTER_COUNT_RE = re.compile(r"\b(\d{1,2})\s*boosters?\b", re.I)

# Single promo cards the shop types as "Booster Box".
PROMO_CARD_RE = re.compile(r"\bcartes?\b|\bpromo\s+card\b", re.I)
PREORDER_RE = re.compile(r"(?<!\w)(?:pr[ée]-?commandes?|pre-?orders?)(?!\w)", re.I)


@register
class Luxcards(BaseScraper):
    name = "luxcards"
    base_url = "https://luxcards.lu"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for p in iter_collection_products(self):
            product = self._parse_product(p)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title or PROMO_CARD_RE.search(f.title):
            return None
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        tags = [str(t).strip() for t in (p.get("tags") or [])]
        lowered = {t.lower() for t in tags}
        game = next((label for t, label in GAME_TAGS.items() if t in lowered), None)
        ptype = (p.get("product_type") or "").strip()
        count = None
        if ptype.lower() == "booster box":
            m = BOOSTER_COUNT_RE.search(re.sub(r"<[^>]+>", " ", f.body_html or ""))
            count = f"{m.group(1)} boosters" if m else None
        category = " ".join(x for x in (game, ptype, count) if x)

        preorder = bool(PREORDER_RE.search(" ".join([f.title, *tags])))
        if available:
            availability = Availability.PREORDER if preorder else Availability.IN_STOCK
        else:
            availability = (
                Availability.COMING_SOON if preorder else Availability.OUT_OF_STOCK
            )

        return Product(
            id=str(f.id),
            name=" ".join(f.title.split()),
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=availability,
            image_url=f.image_url,
            category=category,
            language=self._language(f.title, lowered, f.body_html),
        )

    @staticmethod
    def _language(title: str, tags: set[str], body: str) -> str | None:
        lang = extract_language(title)
        if lang:
            return lang
        for tag, code in LANGUAGE_TAGS.items():
            if tag in tags:
                return code
        m = BODY_LANGUAGE_RE.search(body or "")
        return BODY_LANGUAGES[m.group(1).lower()] if m else None

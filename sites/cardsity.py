"""Cardsity scraper — Shopify ``collections/<handle>/products.json`` JSON API.

Three collections per run (``specs/cardsity.md``, recon 2026-11-15): the
Pokémon sealed collection (2 pages at ``limit=250``), the Pokémon boosters one
(229 of 250, so a second page is imminent and the shared loop handles it) and
One Piece (1 page) — 4 requests. The store is multi-game and its root feed is
mostly other games and singles, hence collections. The game comes from the
*collection*; ``category`` is ``"<game> <type tag>"`` so game detection and
pack-count typing both read it. A product in two collections is yielded once.

**Availability.** ``IN_STOCK`` / ``OUT_OF_STOCK`` only: the feed carries no
pre-order tell (the theme's badge is not exposed in ``products.json``). Sold-out
products stay listed, so ``absence_means_unavailable`` stays False.

**Language** is never read from the tags (they contradict titles); only from the
title, and ``None`` when it says nothing.

Graded cards ("Carte gradée : …", a handful inside the One Piece collection)
are scoped out as a class the core cannot tell apart from sealed product.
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

COLLECTIONS = (
    ("pokemon-produits-scelles", "Pokémon"),
    ("boosters", "Pokémon"),
    ("one-piece-cg", "One Piece"),
)

GRADED_RE = re.compile(r"^\s*carte\s+grad[ée]e\b", re.I)

# The shop's language tag is a dash-delimited segment in any case ("… - Fr -
# Cardsity", "Mini Tin … - fr"), which classify's case-sensitive short codes
# deliberately skip. Only a whole segment counts: a bare lowercase "en" inside
# a title is the French preposition.
_DASH_LANG_RE = re.compile(r"(?:^|\s-\s*)(fr|en|us|jp|jap)\s*(?=-|$)", re.I)
_DASH_LANG = {"fr": "fr", "en": "en", "us": "en", "jp": "jp", "jap": "jp"}


@register
class Cardsity(BaseScraper):
    name = "cardsity"
    base_url = "https://cardsity.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for handle, game in COLLECTIONS:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, game)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _parse_product(self, p: dict, game: str) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title or GRADED_RE.search(f.title):
            return None
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        # The shop's tags are **not** read: they contradict titles (an FR EV09
        # display tagged "Display Japonaise", a Pokébox tagged "Coffret Dresseur
        # d'Elite", a sticker collection tagged "Duo Pack"), and category text
        # feeds deal typing and pack counts. The title alone names the type.
        category = game

        return Product(
            id=str(f.id),
            name=" ".join(f.title.split()),
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=f.image_url,
            category=category,
            language=self._language(f.title),
        )

    @staticmethod
    def _language(title: str) -> str | None:
        lang = extract_language(title)
        if lang:
            return lang
        m = _DASH_LANG_RE.search(title.strip())
        return _DASH_LANG[m.group(1).lower()] if m else None

"""JapanResell scraper — Shopify ``collections/<handle>/products.json`` JSON API.

Two collections per run, page 1 each (``specs/japanresell.md``, recon
2026-11-16): ``pokemon`` (89 products) and ``one-piece-card-game`` (40), both
below ``limit=250`` so the shared loop stops after one request apiece. The root
feed is deliberately **not** read: it carries the ``btob`` wholesale twins of
every display at B2B prices, which would alert as separate products and as
price drops. The game comes from the *collection*.

**Politeness.** robots.txt sets ``Crawl-delay: 10`` and the shop's limiter
bit recon's burst with a 429, so ``fetch()`` waits ``CRAWL_DELAY`` between its
two collection requests.

**Scope.** Only ``product_type == "TCG - Scellé"`` is kept (singles, graded
cards, accessories, magazines, artbooks are other classes the core cannot tell
from sealed product). That type is itself contaminated, so two classes are
dropped by title: the storage cases filed as ``Booster Pokémon Case`` and
magazine bundles sold with a TCG promo. A ``btob``-tagged product is dropped
defensively. No keyword gate: ``filters.is_target`` stays the core's job.

**Availability.** ``IN_STOCK`` / ``OUT_OF_STOCK`` only. The body text's
"Précommande" wording is stale or contradictory (a 21/09 ship date two months
on), so there is no pre-order rule. Shrink / No Shrink variants are one
display: orderable if any variant is, priced at the cheapest orderable one.

**Language.** The shop is a Japanese-import shop, so ``language_hint = "jp"``
(the runner's existing default for such stores, as on japondemande) covers a
title with no marker of its own; Chinese and the odd English display are named
in their titles and read by ``classify.extract_language``.
"""

from __future__ import annotations

import re
import time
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
    ("pokemon", "Pokémon"),
    ("one-piece-card-game", "One Piece"),
)

# robots.txt ``Crawl-delay: 10``, honoured before *every* request after the
# first (pagination included) by :meth:`JapanResell.get`. Patchable so tests
# stay instant.
CRAWL_DELAY = 10.0
_sleep = time.sleep
_clock = time.monotonic

SEALED_TYPE = "TCG - Scellé"

# Storage cases filed as sealed ("Booster Pokémon Case - Set de 2").
CASE_RE = re.compile(r"\bbooster\s+pok[ée]mon\s+case\b", re.I)
# Magazine bundles sold with a TCG promo. A sealed deck merely sold *via* a
# magazine ("Starter Deck … (WSJ 4-5, 2026)") is a real product and survives.
# Anchored on the title's lead noun (the magazine itself), plus the "+ Saikyo
# Jump" promo bundles: a deck merely *named after* a magazine survives.
MAGAZINE_RE = re.compile(
    r"^\W*(?:saikyo\s+jump|magazine|coro\s?(?:coro|ciao)|weekly|v\s?jump)\b"
    r"|\+\s*saikyo\s+jump\b"
    r"|^\s*one piece chopper.s\s+\d+\b",
    re.I,
)
# "1 display = 30 boosters", "Contient 20 Boosters": JP displays hold 10, 15,
# 18, 20 or 30, and the 36-booster default flagged 14 of them as 🔥 great deals
# (M2a, 10 boosters at 129,90 €, read as 3,61 €/booster). The count goes into
# ``category``, where deals.pack_count reads an explicit number.
BOOSTER_COUNT_RE = re.compile(r"\b(\d{1,2})\s*boosters?\b", re.I)

# First sealed-type word in the title, for ``category`` (game is added apart).
_TYPE_RE = re.compile(
    r"\b(Display|Coffret|Booster|Start(?:er)? Deck|Deck|Premium Card Collection|"
    r"Card Collection|Set Complet|Set)\b",
    re.I,
)


@register
class JapanResell(BaseScraper):
    name = "japanresell"
    base_url = "https://japanresell.fr"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"
    language_hint = "jp"  # Japanese-import shop

    def get(self, url: str, *args, **kwargs) -> str:
        """``BaseScraper.get``, paced to robots.txt's ``Crawl-delay`` on every call."""
        last = getattr(self, "_last_request", None)
        if last is not None:
            wait = CRAWL_DELAY - (_clock() - last)
            if wait > 0:
                _sleep(wait)
        try:
            return super().get(url, *args, **kwargs)
        finally:
            self._last_request = _clock()

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        self._last_request = None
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
        if f is None or not f.title:
            return None
        if p.get("product_type") != SEALED_TYPE:
            return None
        tags = {str(t).strip().lower() for t in (p.get("tags") or [])}
        title = " ".join(f.title.split())
        if "btob" in tags or CASE_RE.search(title) or MAGAZINE_RE.search(title):
            return None
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        m = _TYPE_RE.search(title)
        category = f"{game} {m.group(1)}" if m else game
        if m and m.group(1).lower() == "display":
            body = re.sub(r"<[^>]+>", " ", f.body_html or "")
            # The display's own count is the largest one stated; "1 Booster = 6
            # cartes" describes a single pack and must not win.
            counts = [int(n) for n in BOOSTER_COUNT_RE.findall(body) if int(n) >= 2]
            if counts:
                category += f" {max(counts)} boosters"

        return Product(
            id=str(f.id),
            name=title,
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=f.image_url,
            category=category,
            language=extract_language(title),
        )

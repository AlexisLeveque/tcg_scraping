"""Kurostar scraper — Shopify ``products.json`` JSON API, no HTML scraping.

One store-wide listing (``/products.json?limit=250``, 3 pages at recon,
2026-11-15; see ``specs/kurostar.md``). The shop is multi-game, so the game
comes from the ``pokemon`` / ``onepiece`` tag and ``category`` carries both
halves (``"Pokémon > ETB"``): game detection reads the game, pack-count typing
the product type. Nothing is gated on game here — the core decides.

**Accessories are excluded at the source** by ``product_type``: Phoenix Shield /
Ultra Pro sleeves and binders carry the game tag too and would flood the
tracked set. That scopes out a class; it is not a keyword gate.

**Availability.** No structural pre-order tell: only the body line
``Date de sortie : dd/mm/yyyy`` (digits are split across spans, so tags are
stripped first). Future date: ``PREORDER`` when orderable, ``COMING_SOON`` when
not; otherwise ``IN_STOCK`` / ``OUT_OF_STOCK``. Sold-out items stay listed, so
``absence_means_unavailable`` stays False. The future-date branches were not
seen live at recon.

Language comes from the ``chinois`` tag, then the body's ``Langue : …`` line
(``Français`` on ~400 products, so French listings are *observed*, not assumed).
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import FRENCH_DATE_RE, NUMERIC_DATE_RE, is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

ACCESSORY_TYPES = {
    "protection acrylique", "sleeves", "protection semi-rigide", "toploader",
    "album", "classeur", "boite à deck", "album toploader", "valisette",
    "valise", "tapis de jeu", "tirelire", "figurine",
}

GAME_TAGS = {"pokemon": "Pokémon", "onepiece": "One Piece"}
# Fallback when the shop forgets the game tag: once accessories are excluded,
# the vendor of a sealed product is the game itself.
GAME_VENDORS = {"pokemon": "Pokémon", "pokémon": "Pokémon", "one piece": "One Piece"}

# Same date shapes ``is_future`` parses (numeric with 2- or 4-digit year, and
# "12 décembre 2026"), so the capture and the parser can never disagree.
_DATE_SHAPES = "|".join(r.pattern[1:-1] for r in (NUMERIC_DATE_RE, FRENCH_DATE_RE))
RELEASE_RE = re.compile(rf"Date de sortie\s*:\s*((?:{_DATE_SHAPES}))(?!\d)", re.I)

# The shop states the language of nearly every product in its description.
LANGUAGE_RE = re.compile(r"Langue\s*:\s*([a-zà-ÿ]+)", re.I)
LANGUAGES = {
    "français": "fr", "francais": "fr", "anglais": "en", "japonais": "jp",
    "chinois": "cn", "coréen": "kr", "coreen": "kr",
}
# Block tags become a space, inline tags vanish: the digits of a date are
# split across <span>s ("30<span>/12/2026"), while "23/04/26</p><p>2 decks"
# must not read as the year 262.
BLOCK_TAG_RE = re.compile(r"</?(?:p|br|div|li|ul|ol|h\d|tr|td|table)\b[^>]*>", re.I)
TAG_RE = re.compile(r"<[^>]+>")
EMPTY_BRACKETS_RE = re.compile(r"\[\s*\]")


@register
class Kurostar(BaseScraper):
    name = "kurostar"
    base_url = "https://kuro-star.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for p in iter_collection_products(self, strict=True):
            product = self._parse_product(p)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        ptype = (p.get("product_type") or "").strip()
        if ptype.lower() in ACCESSORY_TYPES:
            return None
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None
        name = " ".join(EMPTY_BRACKETS_RE.sub(" ", f.title).split())
        if not name:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        tags = {str(t).lower() for t in (p.get("tags") or [])}
        game = next((label for t, label in GAME_TAGS.items() if t in tags), None)
        if game is None:
            game = GAME_VENDORS.get((p.get("vendor") or "").strip().lower())
        category = " > ".join(x for x in (game, ptype) if x) or None

        body = BLOCK_TAG_RE.sub(" ", f.body_html)
        body = html.unescape(TAG_RE.sub("", body)).replace("\xa0", " ")
        m = RELEASE_RE.search(body)
        release = m.group(1) if m else None
        future = bool(release) and is_future(release)

        if available:
            availability = Availability.PREORDER if future else Availability.IN_STOCK
        else:
            availability = (
                Availability.COMING_SOON if future else Availability.OUT_OF_STOCK
            )

        return Product(
            id=str(f.id),
            name=name,
            url=f.url,
            price=price,
            release=release,
            availability=availability,
            image_url=f.image_url,
            category=category,
            language=self._language(tags, body),
        )

    @staticmethod
    def _language(tags: set[str], body: str) -> str | None:
        """The structured ``chinois`` tag first, then the body's ``Langue :``."""
        if "chinois" in tags:
            return "cn"
        m = LANGUAGE_RE.search(body)
        return LANGUAGES.get(m.group(1).lower()) if m else None

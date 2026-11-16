"""Sakuro scraper — Shopify store-wide ``products.json`` JSON API.

One listing: the root ``/products.json?limit=250`` (5 requests at recon,
1048 products; see ``specs/sakuro.md``). The shop is multi-game, so every title
leads with ``<type> <game>`` (``"Display Pokémon - Règne Delta - FR - SAKURO"``)
and that lead segment *is* the ``category`` — it carries game and type for both
game detection and pack-count typing. ``product_type`` and tags are not read:
they contradict titles (``Booster One Piece FR`` on ``- EN`` titles, a ``Carte
Pokemon FR`` type on One Piece singles).

**Scoped-out classes** (the core cannot tell them from sealed product, since
their titles also say "Pokémon"/"One Piece"): single cards and goodies /
accessories, recognised by the **lead noun** of the title only, so a sealed
"Coffret Pokémon - … Figurine" or "Coffret Classeur" survives. Other TCGs are
left to the core.

**Availability.** ``IN_STOCK`` / ``OUT_OF_STOCK`` only: the feed has no
pre-order tell, so a fresh sell-out and a future pre-order look alike
(accepted, see the spec). Sold-out products stay listed, so
``absence_means_unavailable`` stays False. Prices are TTC; every sealed product
has exactly one variant.

**Language** comes from the title's code segment (FR/EN/JP/CH/KR), never the
body, and the trailing ``- SAKURO`` brand segment is stripped from the name.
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

BRAND_RE = re.compile(r"\s+-\s+SAKURO\s*$", re.I)

# The shop files every accessory and goodie under its own ``Accessoires`` /
# ``Goodies`` tag and a "… - Accessoires" / "… - Goodies" product type; no
# sealed product carries either (fixture-checked), so that is the class line.
OUT_OF_SCOPE_TAGS = {"accessoires", "goodies"}
OUT_OF_SCOPE_TYPE_RE = re.compile(r"-\s*(?:accessoires|goodies)\s*$", re.I)
# Backstop on the title's lead noun for an untagged one, and for single cards.
# Not "valisette": the shop's Valisettes are sealed booster cases.
OUT_OF_SCOPE_LEAD_RE = re.compile(
    r"^\s*(?:cartes?|album de collection|peluches?|stickers?|mugs?|sacs?|"
    r"tote\s*bags?|pass\s*case|portfolios?|playmats?|sleeves|deck\s*box|classeurs?|"
    r"feuille classeur|passeport|badges?|figurine pop|toploaders?|"
    r"protections?|storage box|strip bag|penny sleeves|card saver|posters?|"
    r"porte[- ]cl[ée]s?|puzzles?|cookie jar|livres?|pack \d+ toploaders|"
    r"premium card collection file|box [ée]volitions|pochette)\b",
    re.I,
)

# Code segment of the title: ``- FR``, ``- JP -``, ``s8b JP``.
_CODE_RE = re.compile(r"(?:^|[\s-])(FR|EN|JP|CH|KR)(?=\s|-|$)")
_CODE_LANG = {"FR": "fr", "EN": "en", "JP": "jp", "CH": "cn", "KR": "kr"}


@register
class Sakuro(BaseScraper):
    name = "sakuro"
    base_url = "https://sakuro.fr"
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
        if f is None or not f.title:
            return None
        title = " ".join(f.title.split())
        tags = {str(t).strip().lower() for t in (p.get("tags") or [])}
        if (
            tags & OUT_OF_SCOPE_TAGS
            or OUT_OF_SCOPE_TYPE_RE.search(p.get("product_type") or "")
            or OUT_OF_SCOPE_LEAD_RE.search(title)
        ):
            return None
        name = BRAND_RE.sub("", title)
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        return Product(
            id=str(f.id),
            name=name,
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=f.image_url,
            category=name.split(" - ")[0].strip(),
            language=self._language(name),
        )

    @staticmethod
    def _language(name: str) -> str | None:
        # The shop's own code segment wins: "Duopack … Collection KO 30 ans -
        # FR" is a French product whose *name* contains classify's Korean tag.
        codes = _CODE_RE.findall(name)
        if codes:
            return _CODE_LANG[codes[-1]]
        return extract_language(name)

"""LectorShop — Shopify ``products.json`` JSON API, store-wide root.

The whole published catalogue (239 products) fits on page 1 of the store-wide
root ``/products.json`` — no per-collection request is needed at all. Recon
confirmed every sampled collection (``pokemon-fr``, ``one-piece``,
``japonais``, ``scelle-recent``, ``scelle-vintage``) is a strict subset of the
root feed, and there is no separate pre-order collection here: pre-order
state is a per-product signal (title marker + ``available``), not collection
membership, unlike ``sites/kairyu.py``'s ``precommandes``. See
``specs/lectorshop.md`` "Request budget" — **1 request/run**.

**Both Pokémon and One Piece are sold**, alongside Lorcana / Riftbound /
Naruto Kayou / accessories (dropped by central ``config.KEYWORDS``/
``GAME_KEYWORDS``). Game detection relies entirely on the product **title**
— ``vendor`` is always the single string ``"LECTOR"`` (the shop's own name,
useless for game detection) and ``tags`` are too sparse (only 116/239
products tagged) to help. A known, accepted gap: 3/239 products are genuine
Pokémon sealed product whose title carries no game word and whose
``product_type``/``tags`` are empty either (set-coded names like
``"Mini Tins EB12.5 Zenith Suprême - Epée et Bouclier - Français - Scellé"``)
— they will not reach central keyword filtering. Not fixed here per
``ADDING_A_SITE.md``: a scraper yields everything it finds and lets central
filtering decide; a per-site set-code allowlist would be fragile and out of
scope for ``fetch()``.

**Availability: a literal ``[PRECOMMANDE]`` title prefix marks a pre-order**
(the only bracketed marker across all 239 titles), crossed with Shopify's
``available`` (any variant orderable). A real price is present on both live
``[PRECOMMANDE]`` products while every variant is still unavailable — the
usual trap this project's methodology warns about — so ``available``, not
price, decides orderability:

- ``[PRECOMMANDE]`` in title + any variant available -> ``PREORDER``
- ``[PRECOMMANDE]`` in title + no variant available -> ``COMING_SOON``
  (both current live pre-orders are here)
- no marker + any variant available -> ``IN_STOCK``
- no marker + no variant available -> ``OUT_OF_STOCK``

Multi-variant products are rare (2/239) but availability is still checked
across *all* variants, not ``variants[0]`` (mirrors ``sites/kairyu.py``
gotcha 2) — both multi-variant products here happen to share one price
across variants, so ``parse_common_fields``'s ``variants[0]`` price is safe.

``release`` (parsed from ``body_html``) is informational only, not a live
signal — the site leaves old "ships from" copy in place well past the date,
even on products that are now fully in stock. See ``specs/lectorshop.md``
gotcha 2.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# Capture up to (and including) the 4-digit year, non-greedily, so trailing
# marketing copy after the date ("... 2026 dans la limite des stocks", with no
# period to stop at) is not absorbed. All observed dates end in a year; a date
# without one simply yields no release (informational-only field).
_RELEASE_RE = re.compile(
    r"exp[ée]di(?:tion|[ée]es?)[^<]{0,40}?partir du\s*:?\s*([^<.\n]*?\d{4})", re.I
)


@register
class LectorShop(BaseScraper):
    name = "lectorshop"
    base_url = "https://lectorshop.com"
    # Shopify rate-limits per client IP across every store — see CLAUDE.md.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake, like every other Shopify site
    # here — recon observed a plain-curl 429 vs a clean requests 200 seconds
    # apart, the same signature ADDING_A_SITE.md documents. Required
    # regardless per project policy (every Shopify site sets it).
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # handle=None reads the store-wide root /products.json — the whole
        # published catalogue (239 products) fits on page 1 today; see
        # specs/lectorshop.md "Request budget".
        for p in iter_collection_products(self, None):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(bool(v.get("available")) for v in variants)

        is_preco = "[PRECOMMANDE]" in common.title.upper()
        if is_preco:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        m = _RELEASE_RE.search(common.body_html)
        release = m.group(1).strip() if m else None

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=common.price,
            release=release,
            availability=availability,
            image_url=common.image_url,
            category=common.category,  # product_type; empty on ~34%, harmless
        )

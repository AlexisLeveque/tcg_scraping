"""Kira Cartes scraper (Shopify).

A small French shop selling mostly Chinese/Japanese Pokémon imports and a few
One Piece promo boosters. The store-wide ``/products.json`` is the whole
catalogue (19 products on 2026-10-04). Two more requests read collections
**only** for their ids, because titles rarely say what they are and ``tags`` /
``product_type`` are empty everywhere:

- ``one-piece`` — which ids are One Piece ("Booster Promo 4th anniversary" does
  not say so). Everything else is Pokémon. ``category`` carries the game word so
  ``filters.is_target`` keeps the products.
- ``pokemon-chinois`` — which ids are Chinese imports (``language="cn"``):
  "Display CSV9C Slim Pack" carries no language token the core can read.

The shop sells imports only, so everything else defaults to Japanese
(``language_hint = "jp"``) — never left blank, which the core would read as
French and send a JP display to the French deal channels. Both lookups are
strict: a failed one must fail the run, not silently relabel the products.

Sold-out products stay listed, so ``absence_means_unavailable`` stays off.
The pre-order marker is the **title** ("PRÉCOMMANDE : ..."), not the handle,
which is a frozen slug: marker + available -> ``PREORDER``, marker + sold out ->
``COMING_SOON``.

Single promo cards, lots of singles and acrylic accessories share the catalogue
with sealed product; :func:`is_excluded` drops them on the title.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
import config
from scraper.filters import detect_game, normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

# Classes the core cannot tell from sealed product, matched on the
# accent-stripped, lowercased title as whole tokens. Sealed promo boosters
# ("Booster Promo 4th anniversary") are kept: only a leading "Promo" not
# followed by a sealed word (a card), or "carte promo" / "promo card(s)", is
# dropped.
_EXCLUDED_RE = re.compile(
    r"\bcartes?\s+promo\b|\bpromo\s+cards?\b"
    r"|^promo\b(?!\s+(?:booster|pack|box|coffret|display)s?\b)"
    r"|\blot\s+de\s+\d+\s+(?:ar|chr|sr|sar|cartes?)\b|\bar/chr\b"
    r"|\bacry\b|\bacryliques?\b"
)

_PREORDER_RE = re.compile(r"\bpre-?commandes?\b|\bpreco\b")


def is_excluded(name: str) -> bool:
    """True for a single promo card, a lot of singles or an acrylic accessory."""
    return bool(_EXCLUDED_RE.search(normalize(name)))


@register
class KiraCartes(BaseScraper):
    name = "kiracartes"
    base_url = "https://kiracartes.com"
    impersonate = "chrome"
    throttle_group = "shopify"
    # Imports-only shop: anything not in the Chinese collection is Japanese.
    language_hint = "jp"

    def fetch(self) -> Iterable[Product]:
        one_piece_ids = self._collection_ids("one-piece")
        chinese_ids = self._collection_ids("pokemon-chinois")
        seen: set[str] = set()
        for p in iter_collection_products(self, strict=True):
            product = self._parse_product(p, one_piece_ids, chinese_ids)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _collection_ids(self, handle: str) -> set[str]:
        return {
            str(p.get("id"))
            for p in iter_collection_products(self, handle, strict=True)
        }

    def _parse_product(
        self, p: dict, one_piece_ids: set[str], chinese_ids: set[str] = frozenset()
    ) -> Product | None:
        f = parse_common_fields(p, self.base_url)
        if f is None or is_excluded(f.title):
            return None
        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        one_piece = (
            f.id in one_piece_ids
            or detect_game(f.title, config.GAME_KEYWORDS) == Game.ONE_PIECE
        )
        preorder = bool(_PREORDER_RE.search(normalize(f.title)))
        if preorder:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )
        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            price=cheapest_orderable_price(variants),
            availability=availability,
            image_url=f.image_url,
            category="One Piece" if one_piece else "Pokémon",
            game=Game.ONE_PIECE if one_piece else Game.POKEMON,
            language="cn" if f.id in chinese_ids else None,
        )

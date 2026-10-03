"""OnePiece-Cards scraper — Shopify ``products.json`` (no HTML parsing).

Nine hardcoded collections (one request each): two site-curated pre-order feeds
(``bientot-en-precommande`` / ``precommandes-en-cours``) plus seven "released
sealed goods" collections a pre-order item graduates into once it ships — the
seventh, ``cartes-francaises`` (added 2026-10-03), is the only one carrying the
French products — a language shelf rather than a released one, so its reading
is only a fallback for products no other collection lists.
Availability is derived primarily from which collection a product came from,
backed up by whether *any* Shopify variant is ``available``. The site is One
Piece only, and its titles rarely say so, so the game rides on the category —
see specs/onepiece-cards.md for the full field mapping and rationale.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price

# (collection_handle, availability_kind) — availability_kind is "coming_soon",
# "preorder", or "released" (released collections use variant["available"] to
# split IN_STOCK / OUT_OF_STOCK).
_COLLECTIONS = [
    ("bientot-en-precommande", "coming_soon"),
    ("precommandes-en-cours", "preorder"),
    ("displays-et-boosters-eng", "released"),
    ("displays-et-boosters-jap", "released"),
    ("starter-decks-eng", "released"),
    ("starter-decks-jap", "released"),
    ("card-collection", "released"),
    ("premium-card-collection-et-cartes-promotionnelles", "released"),
    # The French stock (ST-23→28 FR starter decks, OP09/10/11/PRB01 FR blisters,
    # DP07) lives here and in no other listing above; added 2026-10-03 after the
    # coverage audit found all 11 untracked. Sealed only, no singles. It is a
    # *language* shelf, not a "released" one — a French pre-order sits here
    # too — so its stock-only reading is a fallback: it never overrides what a
    # pre-order feed or a released collection says (see fetch()).
    ("cartes-francaises", "fallback"),
]

# ``product_type`` values that say nothing useful — dropped from the category so
# it stays "One Piece" rather than "One Piece Carte".
_VAGUE_TYPES = {"", "carte", "cartes"}

# How buyable each availability is — used only to pick a winner when the same
# product shows up in two collections (see fetch()).
_ORDERABILITY = {
    Availability.IN_STOCK: 3,
    Availability.PREORDER: 2,
    Availability.OUT_OF_STOCK: 1,
    Availability.COMING_SOON: 0,
}


def _orderability(product: Product) -> int:
    return _ORDERABILITY.get(product.availability, 0)


@register
class OnePieceCards(BaseScraper):
    name = "onepiece-cards"
    base_url = "https://onepiece-cards.com"
    # One Piece only — no Pokémon product anywhere on the site (see spec).
    game_hint = Game.ONE_PIECE
    # Shopify rate-limits per client IP across every store it hosts.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # A product can sit in two collections at once (a pre-order feed and the
        # released collection it graduates into), which would yield the same id
        # twice with conflicting availability — and whichever landed last in
        # state would flap RELEASED/BACK_IN_STOCK from one run to the next. Keep
        # one entry per id, preferring the most orderable reading.
        best: dict[str, Product] = {}
        for handle, kind in _COLLECTIONS:
            url = f"{self.base_url}/collections/{handle}/products.json?limit=250"
            data = self.get_json(url)
            for p in data.get("products", []):
                product = self._parse_product(p, kind)
                if product is None:
                    continue
                previous = best.get(product.id)
                if kind == "fallback":
                    if previous is None:
                        best[product.id] = product
                    continue
                if previous is None or _orderability(product) > _orderability(previous):
                    best[product.id] = product
        yield from best.values()

    def _parse_product(self, p: dict, kind: str) -> Product | None:
        product_id = p.get("id")
        handle = p.get("handle")
        if not product_id or not handle:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None
        # Don't assume variants[0] is representative: a listing can carry a
        # sold-out first variant, or a dearer case/shrink one. The product is
        # buyable if *any* variant is, and the price shown is the cheapest
        # buyable one (falling back to the cheapest overall when none is).
        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        if kind == "coming_soon":
            availability = Availability.COMING_SOON
        elif kind == "preorder":
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:  # released, or the fallback language shelf
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

        tags = {str(t).lower() for t in p.get("tags") or []}
        language = (
            "jp" if "jap" in tags
            else "en" if "eng" in tags
            else "fr" if "fr" in tags
            else None
        )
        image_url = p["images"][0]["src"] if p.get("images") else None

        # The site is One Piece only and its titles rarely say so ("OP16 Display
        # Box - 24 boosters - ENG"), so the game is carried by the category —
        # that is what the runner's keyword gate and the deal rules read. Only
        # the `product_type` is appended, never tags: cross-sell tags ("Card
        # sleeves", "Boîte de rangement") ride along on unrelated products.
        product_type = (p.get("product_type") or "").strip()
        if product_type.lower() in _VAGUE_TYPES:
            product_type = ""
        category = f"One Piece {product_type}".strip()

        return Product(
            id=str(product_id),
            name=p.get("title", ""),
            url=self.absolute(f"/products/{handle}"),
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            category=category,
            language=language,
        )

"""Masterset scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's own master, single-game category
collections (``pokemon`` and ``one-piece-tcg``); see ``specs/masterset.md``
for why these two collections are a complete, minimal-request covering set.

``category`` is hardcoded per collection rather than read from
``product_type`` (empty on 682/685 products sampled) — see spec gotcha #1.
Without it, the central keyword filter would silently drop the 333/581
Pokémon products whose title doesn't even contain "pokemon"/"pokémon".

Pre-order state comes from a ``[PRECOMMANDE]`` title prefix, with
``variants[0]["available"]`` deciding pending (``COMING_SOON``) vs open
(``PREORDER``). No live Pokémon/One-Piece product exercises the open branch
today (spec gotcha #3), though the mechanism is proven live elsewhere on the
same store — it is the forward-looking mapping for the next real pre-order.

**Merchandise is dropped at the source** (2026-10-03). The ``pokemon``
collection also holds the store's caps, plushies, POP figures, Re-Ment blind
boxes, socks, a mug and binders, ~50 tracked items no pre-order alert is for.
The store files them under its own tags (``PD`` — *produits dérivés* —,
``figurine``, ``vetement``, ``rangements``), which is the signal used; the
handful it left untagged are caught by title tokens. See :func:`_is_merch`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,40}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})", re.I
)
PREORDER_MARK = "precommande"  # matched via normalize() against the title

# Scoping out a product class the core cannot distinguish (merchandise), the
# way `sites/japondemande.py` drops singles — never a second
# `filters.is_target`. The store's own tags first, compared accent-stripped and
# lowercased. Deliberately *not* "accessoires": it also tags the sealed
# "Portfolio + Booster", and the figurine coffrets ("Coffret Collection avec
# figurine Méga-Lucario ex") are tagged "coffrets", never "figurine".
_MERCH_TAGS = frozenset(
    {
        "pd",  # produits dérivés: plushies, POP figures, Re-Ment, caps, mug
        "figurine",
        "figurine poke",
        "peluche poke",
        "vetement",
        "vetement poke",
        "rangements",  # "Binder 12 cases"
    }
)
# The few merch items the store left untagged, by whole-token title match.
# These three name the object itself, so they hold even under the "coffrets"
# tag the store put on the figure blind box ("Blind box 151C Figure set").
_MERCH_TITLE_RE = re.compile(r"\b(?:carte[- ]cadeau|magnet|blind box)\b")
# A playmat (one ships with a single promo card, no booster). Unlike the three
# above, a coffret can carry one ("Coffret ... 16 Boosters + Tapis de jeu"), so
# it yields to the store's "coffrets" tag as well as to a sealed container.
_PLAYMAT_RE = re.compile(r"\btapis de jeu\b")
# A title naming a sealed container is a sealed product, whatever else it names
# or is tagged — the same rule as `sites/gamesavenue.py`, including the guard
# for a container an accessory is *for* ("pour booster box").
_SEALED_RE = re.compile(
    r"(?<!\bpour )(?<!\bfor )"
    r"\b(?:boosters?|coffrets?|displays?|etb|elite trainer box|bundles?|"
    r"tripacks?|duopacks?|blisters?|collection premium|premium collection)\b"
)


def _is_merch(title: str, tags: list[str]) -> bool:
    """True for merchandise rather than a TCG product.

    Verified on 2026-10-03 against the full live ``pokemon`` + ``one-piece-tcg``
    collections (711 products) and every masterset row in ``state/history.db``:
    46 items match — caps, plushies, figures, socks, a mug, binders, a gift
    card, a magnet, a figure blind box and two playmats — and no sealed product.
    """
    t = normalize(title)
    if _SEALED_RE.search(t):
        return False
    norm_tags = {normalize(tag).strip() for tag in tags}
    if norm_tags & _MERCH_TAGS or _MERCH_TITLE_RE.search(t):
        return True
    return bool(_PLAYMAT_RE.search(t)) and "coffrets" not in norm_tags

logger = logging.getLogger(__name__)


@register
class Masterset(BaseScraper):
    name = "masterset"
    base_url = "https://masterset.store"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's own master, single-game category collections — see spec's
    # "Request budget" for why these 2 (and only these 2) are fetched, and why
    # `category` must be hardcoded per collection rather than read from the
    # (empty) `product_type` field.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece-tcg", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        # A product can never appear in both master collections in practice
        # (0 id overlap verified at recon time), but accumulate by id anyway
        # as cheap insurance and to match the established repo pattern.
        #
        # First listing wins on a collision: since `category` is hardcoded per
        # collection, last-write-wins would silently retag a Pokémon product as
        # One Piece (and route it to the wrong Discord channel). Log it instead,
        # so a store-side change that breaks the no-overlap assumption shows up
        # in the log rather than as a mysteriously misrouted alert.
        by_id: dict[str, Product] = {}
        for handle, category in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, category)
                if product is None:
                    continue
                if product.id in by_id:
                    logger.warning(
                        "[%s] product %s (%s) already seen in an earlier "
                        "collection; keeping the first category %r, ignoring %r",
                        self.name, product.id, product.name,
                        by_id[product.id].category, category,
                    )
                    continue
                by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, category: str) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived, when the
        product has no variants (malformed API response), or when it is
        merchandise (:func:`_is_merch`).
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        if _is_merch(p.get("title") or "", p.get("tags") or []):
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        name = (p.get("title") or "").strip()
        is_preorder_title = PREORDER_MARK in normalize(name)

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, is_preorder_title),
            image_url=image_url,
            category=category,  # hardcoded — see gotcha #1, never product_type
        )

    @staticmethod
    def _availability(available: bool, is_preorder_title: bool) -> Availability:
        # The title prefix only decides *whether this is a pre-order at all*;
        # `available` alone decides pending vs orderable-now.
        if is_preorder_title:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

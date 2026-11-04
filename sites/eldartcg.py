"""EldarTcg scraper — Shopify ``products.json`` JSON API, no HTML scraping.

Rebuilt 2026-11-04: the shop moved from WordPress/WooCommerce to **Shopify**
(see ``specs/eldartcg.md``), so this replaces the old Store API plugin
wholesale and sits on :mod:`scraper.shopify`.

Three collections, one page each (``limit=250``), 3 requests/run:

- ``produits-scellees-pokemon`` — Pokémon sealed product plus accessories;
- ``produits-scellees-one-piece-cg`` — One Piece sealed product plus sleeves;
- ``les-pepites-deldon`` — « Les pépites d'Eldon », the multi-game collector
  shelf (Pokémon, One Piece, Yu-Gi-Oh, Magic, Riftbound), filed outside both
  game collections (zero id overlap measured). The game is not a property of
  the request there: it comes from the ``sous-cat:*`` tag, and the core's
  ``filters.is_target`` drops the games we do not track. Nothing is gated here.

**Ids are ``"s" + shopify id``.** The WooCommerce-era ids are bare integers
already in ``history.db``; the Shopify ids can never equal them (1e13 vs 1e6)
but the prefix keeps the two eras visibly distinct, and the old state file
must be set aside / reseeded silently (``--no-notify``) on deploy.

**Accessories are excluded at the source**: a product whose every ``type:``
tag is a sleeves / binders / playmat / deck box / misc term is dropped (see
:func:`_is_accessory_only`). The pépites shelf carries no ``type:`` tag at all
and is mostly sleeves (~50 of its 70 Pokémon/One Piece items at recon), so an
untagged product is judged by an accessory *token* in its title instead. That
scopes out a *class* of product; it is not a keyword gate.

**``category`` carries both the game and the type** (``"Pokémon > Displays"``):
game detection reads the game half and pack-count typing the type half.

**Availability.** The shop shows sold-out items hidden (or the catalogue was
freshly in-stock only; 196 of 196 were available at recon), so
``absence_means_unavailable`` is set and the collection iteration is
``strict``. There is no structural pre-order tell: the only signal is the body
text ``Date de sortie officielle : <date>``. With a future date that means
``PREORDER`` when orderable and ``COMING_SOON`` when not; otherwise orderable
is ``IN_STOCK`` and not is ``OUT_OF_STOCK``. The pre-order branch is
unverified against a live open pre-order (none existed at recon).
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

# (collection handle, game label for the category; None = read the tag).
LISTINGS: tuple[tuple[str, str | None], ...] = (
    ("produits-scellees-pokemon", "Pokémon"),
    ("produits-scellees-one-piece-cg", "One Piece"),
    ("les-pepites-deldon", None),
)

# ``sous-cat:*`` tag -> game label, for the multi-game pépites shelf.
SOUS_CAT_LABELS = {
    "pokemon": "Pokémon",
    "one-piece": "One Piece",
    "yu-gi-oh": "Yu-Gi-Oh!",
    "magic-the-gathering": "Magic",
    "riftbound": "Riftbound",
}

# ``type:*`` tags that name an accessory rather than sealed product.
ACCESSORY_TYPES = {"classeurs", "sleeves", "tapis", "deckbox", "divers"}

# Title tokens naming an accessory, for the untagged pépites shelf.
ACCESSORY_TITLE_RE = re.compile(
    r"\b(?:sleeves?|tapis|playmats?|classeurs?|deck\s?box(?:es)?|portfolios?)\b", re.I
)

# Label-anchored, on the two date shapes ``dates_fr.is_future`` can parse
# (``&nbsp;:`` is ordinary French typography, hence the unescape before it).
_DATE_SHAPES = "|".join(r.pattern[1:-1] for r in (NUMERIC_DATE_RE, FRENCH_DATE_RE))
RELEASE_RE = re.compile(
    rf"Date de sortie officielle\s*:\s*((?:{_DATE_SHAPES}))(?!\d)", re.I
)
TAG_RE = re.compile(r"<[^>]+>")


def _tag_values(p: dict, prefix: str) -> list[str]:
    tags = p.get("tags") or []
    return [t[len(prefix):] for t in tags if t.startswith(prefix)]


def _is_accessory_only(p: dict) -> bool:
    """True for an accessory: by its ``type:`` tags, or by title when it has none."""
    types = _tag_values(p, "type:")
    if types:
        return all(t in ACCESSORY_TYPES for t in types)
    return bool(ACCESSORY_TITLE_RE.search(p.get("title") or ""))


@register
class EldarTcg(BaseScraper):
    name = "eldartcg"
    base_url = "https://eldartcg.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"
    # Sold-out products appear hidden from the collections: absence is the
    # signal. Forces ``strict=True`` below (tests/test_shopify.py).
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for handle, label in LISTINGS:
            # No per-collection "empty ⇒ fail": sold-out items are hidden, so
            # an empty 14-item One Piece shelf is a sell-out, not a breakage.
            # A vanished handle 404s and raises under strict; a blank site
            # trips the runner's EmptyCatalogue guard.
            for p in iter_collection_products(self, handle, strict=True):
                product = self._parse_product(p, label)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _parse_product(self, p: dict, game_label: str | None) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        if _is_accessory_only(p):
            return None
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        if game_label is None:
            sous = _tag_values(p, "sous-cat:")
            game_label = SOUS_CAT_LABELS.get(sous[0]) if sous else None
        # Shopify sorts tags alphabetically: prefer a sealed type over an
        # accessory one (``type:classeurs`` before ``type:displays``).
        types = sorted(
            _tag_values(p, "type:"), key=lambda t: t in ACCESSORY_TYPES
        )
        type_label = types[0].replace("-", " ").capitalize() if types else None
        category = " > ".join(x for x in (game_label, type_label) if x)

        m = RELEASE_RE.search(html.unescape(TAG_RE.sub(" ", f.body_html)))
        release = m.group(1) if m else None
        future = bool(release) and is_future(release)

        if available:
            availability = Availability.PREORDER if future else Availability.IN_STOCK
        else:
            availability = (
                Availability.COMING_SOON if future else Availability.OUT_OF_STOCK
            )

        return Product(
            id=f"s{f.id}",
            name=f.title,
            url=f.url,
            price=price,
            release=release,
            availability=availability,
            image_url=f.image_url,
            category=category or None,
        )

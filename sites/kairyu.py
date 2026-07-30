"""Kairyu — Shopify ``products.json`` JSON API, single collection.

The whole sealed-product catalogue (Displays, ETB, Boosters/Blisters,
Coffrets, Pokébox/Tins, Artset boosters) lives in one collection,
``frjap-scelle`` ("FR/JP sealed" — despite the name it also holds Chinese
sealed product): 254 products across 2 pages of the Shopify max page size
(250), plus the small ``precommandes`` collection below — **3 requests/run**.
(``collections.json`` reports ``products_count: 631`` for ``frjap-scelle``;
that count includes unpublished products. ``products.json`` serves 250 + 4 and
then an empty page, which is the whole published set.)
Every other collection on the site is either a
fully-contained subset of this one (``display``, ``etb``,
``boosters-blister``, ``pokebox-tins``) or out of scope (``artset``/
``collector`` singles/grading, ``news`` mostly-graded feed, sleeves/binders)
— see ``specs/kairyu.md`` "Request budget" for the verified overlap counts.

**Pokémon only, no One Piece.** Confirmed live: a site search for "one piece"
returns zero results, and no product in the sealed catalogue carries
``vendor: "One Piece"``. This store will never emit a One Piece product; that
is a genuine scope gap of the site, not a bug here.

**The catalogue is mixed-vendor** (``Naruto Kayou``, ``Lorcana`` alongside
``Pokémon``) — left in scope for ``fetch()`` to yield per
``ADDING_A_SITE.md``; the central ``config.KEYWORDS``/game detection drops
the non-Pokémon vendors, same pattern as ``sites/monpokestore.py``.

**Availability: pre-order status comes from the shop's own ``precommandes``
collection, never from the handle.** A ``precoscelle-`` handle prefix looks
like a pre-order marker and is not one — a Shopify handle is a permanent slug,
frozen at creation and never rewritten when the product ships. Measured
2026-07-28: all 11 ``precoscelle-`` products have release dates 2–3 years in
the past (``08/2023`` … ``11/2024``), every one of them now carries a
``[SCELLE]`` title rather than ``[PRECO]``, and **none of the 11 is in the live
``precommandes`` collection** — while all 10 products that *are* in it have
plain ``scelle-`` handles. Reading the prefix therefore labelled 11
long-shipped products ``PREORDER``/``COMING_SOON`` and every genuine pre-order
``IN_STOCK``/``OUT_OF_STOCK`` — exactly inverted, on the one signal this
project exists to catch early. Membership in ``precommandes`` is the shop's own
live answer, so that is what is used, crossed with Shopify's ``available``
(any variant orderable):

- in ``precommandes`` + any variant available -> ``PREORDER`` (open). Only this
  flip fires ``PREORDER_OPEN`` (see ``scraper/diff.py``); price alone is not
  the orderability signal here, since a real price is present even while every
  variant is unavailable.
- in ``precommandes`` + no variant available -> ``COMING_SOON`` (announced, not
  yet orderable).
- otherwise -> ``IN_STOCK`` / ``OUT_OF_STOCK`` on ``available``.

All 10 pre-orders are also in ``frjap-scelle``, so the extra collection adds a
request but no products; it is fetched for its *membership*, not its contents.

**Multi-variant products (~36%, e.g. Artset boosters split by illustration)**
price off the cheapest *orderable* variant, mirroring
``sites/monpokestore.py``'s ``_cheapest_price`` — not ``variants[0]``, which
would get this wrong the moment the full/dearer option isn't listed first
(see the ``shopify-variants-not-always-first`` memory note).

**``category`` carries the game and nothing else** — ``vendor`` plus
``product_type``. Both halves are load-bearing, for the two reasons
``sites/displayz.py`` documents at length:

* It must carry the **game**, because ``filters.is_target`` gates on
  name + category and only **10 of the 221** Pokémon-vendor products name the
  game in their title (they are set-coded: ``Display EB12 - Tempête
  Argentée``). Without it the site tracks 12 products instead of 221.
  ``vendor`` is the right source rather than a blanket "Pokémon" or a
  ``game_hint``: the catalogue is genuinely mixed (``Pokémon`` 221,
  ``Naruto Kayou`` 16, ``Lorcana`` 13), so the vendor both admits the Pokémon
  products and lets the central keyword filter drop the other two games —
  which a class-level hint, applied to every product alike, could not do.
* It must carry **no product-type word**, because ``scraper/deals.py`` and
  ``scraper/deal_alert.py`` type a product from the same name + category text.
  This is why the ``tags`` (``Displays``, ``ETB``, ``Coffrets``,
  ``Pokebox - Tins``, ``Artset``) are deliberately **dropped**: ``Displays`` is
  a navigation bucket, not a type assertion — 6 Bundles and a pre-release Kit
  carry it — so appending it handed a 6-booster bundle the Pokémon display
  default of 36 boosters, and (measured on the fixture) routed
  ``Bundle Pokemon EV03.5 - 151`` at 159,90 € into the curated deal channel as
  a 4,44 €/booster "display". The titles are fully descriptive (``Display``,
  ``Coffret``, ``Elite Trainer Box``, ``Pokebox``, ``Tripack``, ``Duopack``),
  so the tags add no typing signal that the name doesn't already carry — only
  the risk of contradicting it. The one thing lost is the ``Pokebox - Tins``
  tag's 4-booster estimate on the 9 Pokébox items, which now get no
  per-booster line: an estimate withheld, never a false one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.deals import parse_price
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

_COLLECTION = "frjap-scelle"
# The shop's own pre-order list — membership is the authoritative signal, and
# the 10 products in it are all already inside _COLLECTION, so this costs one
# extra request (3/run) and fetches nothing new. See the module docstring.
_PREORDER_COLLECTION = "precommandes"
_RELEASE_RE = re.compile(r"Date de sortie\s*:</span>\s*([^<]+)")

_LANGUAGE_MAP = {"Français": "fr", "Japonais": "jp", "Chinois": "cn"}


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Price of the cheapest orderable variant (or of any, when none is).

    Mirrors ``sites/monpokestore.py``'s helper of the same name: a variant
    excluded from the buyer's reach when the product overall is orderable is
    skipped, so a sold-out cheap option can't undercut the price the buyer can
    actually pay. A variant whose price doesn't parse to a positive amount is
    skipped too (a Shopify ``"0.00"`` placeholder reads as "no price yet").
    """
    prices = [
        parsed[0]
        for v in variants
        if not (available and not v.get("available"))
        and (parsed := parse_price(str(v.get("price") or ""))) is not None
    ]
    if not prices:
        return None
    return f"{min(prices):.2f} €"


@register
class Kairyu(BaseScraper):
    name = "kairyu"
    base_url = "https://kairyu.fr"
    # Shopify rate-limits per client IP across every store — see CLAUDE.md.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake, like every other Shopify site
    # here: the edge was measured answering 429 to urllib3 and 200 to a Chrome
    # fingerprint at the same store seconds apart — see CLAUDE.md.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        preorder_ids = self._preorder_ids()
        for p in iter_collection_products(self, _COLLECTION):
            product = self._parse_product(p, preorder_ids)
            if product is not None:
                yield product

    def _preorder_ids(self) -> frozenset[str]:
        """Product ids the shop currently lists as pre-orders.

        Passed down as an argument rather than stashed on ``self``: a ``fetch()``
        runs on a worker thread and site modules must hold no run-to-run state
        (see CLAUDE.md, "Parallel runs").
        """
        return frozenset(
            str(p["id"])
            for p in iter_collection_products(self, _PREORDER_COLLECTION)
            if p.get("id")
        )

    def _parse_product(
        self, p: dict, preorder_ids: frozenset[str] = frozenset()
    ) -> Product | None:
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(bool(v.get("available")) for v in variants)
        price = _cheapest_price(variants, available)

        m = _RELEASE_RE.search(common.body_html)
        release = m.group(1).strip() if m else None

        if common.id in preorder_ids:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        # vendor carries the game, product_type the language. Nothing else —
        # see the module docstring.
        category = f"{p.get('vendor') or ''} {common.category}".strip()

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=price,
            release=release,
            availability=availability,
            image_url=common.image_url,
            category=category,
            language=_LANGUAGE_MAP.get(common.category),
        )

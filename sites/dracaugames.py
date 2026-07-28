"""DracauGames scraper — Shopify ``products.json`` JSON API, two hardcoded
single-game collections, no HTML scraping.

The store sells a large multi-TCG catalogue (~14,384 products across Yu-Gi-Oh!,
Magic, Lorcana, Dragon Ball Super, Star Wars, and more), so rather than the
site-wide root ``/products.json`` this scraper fetches only the store's own
broad, single-game top-level collections: ``pokemon-2`` (408 products, 2
requests) and ``jeux-de-cartes-one-piece`` (24 products, 1 request) — 3
requests/run total. See specs/dracaugames.md's "Request budget" for the full
cross-check of why the per-type sub-collections and the ``nouveautes``
cross-game "new arrivals" collection are redundant and deliberately dropped.

``pokemon-2`` carries cross-game noise (Yu-Gi-Oh!, Disney Lorcana, Dragon Ball
Super, and generic "Accessoires" products live inside it alongside genuine
Pokémon ones) — harmless, since every genuine product's *name* always contains
"Pokémon"/"Pokemon" or "One Piece" (verified, 0 exceptions), so the central
``config.KEYWORDS``/``GAME_KEYWORDS`` text match on ``name + category`` drops
the noise without any scraper-side special-casing.

Every product on this store always carries a real numeric price — there is no
"coming soon, no price yet" placeholder like UltraJeux's. Orderability is
governed entirely by ``variants[0]["available"]``, combined with a site-wide
``[PRÉCOMMANDE DD/MM/YYYY]`` title marker that marks an open pre-order
(``PREORDER``). The store publishes nothing until it is orderable, so
``COMING_SOON`` never occurs here — see ``_availability``. No live
Pokémon/One Piece product currently carries the marker (both currently-marked
live products are Disney Lorcana) — see specs/dracaugames.md gotcha #1; the
mechanism itself is verified live, just not yet on this scraper's two games.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

PRECO_RE = re.compile(r"\[\s*pr[ée]commande\s*([^\]]*?)\s*\]", re.I)
# The date the marker carries, when it carries one ("24/07/2026").
MARKER_DATE_RE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}")
RELEASE_RE = re.compile(
    r"Date de sortie\s*:\s*"
    r"(\d{1,2}/\d{1,2}/\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)


def _marker_date(preco: re.Match | None) -> str | None:
    """The date inside a ``[PRÉCOMMANDE DD/MM/YYYY]`` marker, if there is one.

    The marker is sometimes bare (``[PRÉCOMMANDE]``), so this is best-effort:
    ``None`` simply leaves ``release`` unset, exactly as before.
    """
    if preco is None:
        return None
    m = MARKER_DATE_RE.search(preco.group(1))
    return m.group(0) if m else None


@register
class DracauGames(BaseScraper):
    name = "dracaugames"
    base_url = "https://www.dracaugames.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's own broad, single-game top-level collections — see module
    # docstring / spec's "Request budget" for why these 2 (and only these 2)
    # are fetched.
    _collections = ["pokemon-2", "jeux-de-cartes-one-piece"]

    def fetch(self) -> Iterable[Product]:
        """Fetch both collections and yield one Product per item.

        A cross-listed product (present in both collections) is deduplicated
        by id so it only yields once per run — no such overlap was observed
        at recon time, but this is a cheap defensive guard (mirrors
        ``sites/outpost.py``/``sites/gamesavenue.py``). The guarded pagination
        loop (page cap + non-JSON handling) lives in the shared
        ``scraper.shopify`` helper; here we just parse each raw product.
        """
        seen: set[str] = set()
        for handle in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p)
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        The site-agnostic fields (and the id / variants / handle / price
        guards) come from ``scraper.shopify.parse_common_fields``; what is
        specific to this store is the ``[PRÉCOMMANDE]`` availability mapping
        and the release date. Returns ``None`` when the product should be
        skipped.
        """
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None

        preco = PRECO_RE.search(f.title)

        # Prefer the description's "Date de sortie :", but fall back to the date
        # carried inside the `[PRÉCOMMANDE DD/MM/YYYY]` marker itself: a
        # pre-order whose body omits that line would otherwise alert with no
        # date while it sits in plain sight in the product name — and a newly
        # opened pre-order is the single most time-critical alert here.
        m = RELEASE_RE.search(f.body_html)
        release = m.group(1) if m else _marker_date(preco)

        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            price=f.price,
            release=release,
            availability=self._availability(bool(preco), f.available),
            image_url=f.image_url,
            category=f.category,
        )

    @staticmethod
    def _availability(is_preorder_marked: bool, available: bool) -> Availability:
        """Map the ``[PRÉCOMMANDE]`` title marker + ``available`` to Availability.

        - Marker present, ``available == True`` → ``PREORDER`` (open, orderable now).
        - ``available == False`` → ``OUT_OF_STOCK``, marker or not. With the
          marker that means a pre-order whose quota is exhausted: it *was*
          orderable, so it is sold out, not "announced but not yet open".
          Mapping it to ``COMING_SOON`` would make the later restock read as
          ``RELEASED`` instead of ``BACK_IN_STOCK`` (see ``scraper/diff.py``)
          — the wrong wording on the alert that matters most. ``diff`` already
          treats ``OUT_OF_STOCK`` → ``PREORDER`` as ``PREORDER_OPEN``, so a
          re-opened pre-order still fires correctly (same mapping as
          ``sites/ludisphere.py``).
        - No marker, ``available == True`` → ``IN_STOCK``.

        ``COMING_SOON`` is therefore never emitted: this store gives a product
        no listing at all until it is orderable, so the announced-but-not-yet-
        open state has no representation in its API.
        """
        if is_preorder_marked and available:
            return Availability.PREORDER
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

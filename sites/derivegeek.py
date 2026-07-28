"""DeriveGeek pre-sale scraper.

DeriveGeek (derivegeek.fr) is a Shopify storefront; the JSON ``products.json``
API is used instead of HTML parsing, matching the approach in
``sites/outpost.py`` / ``sites/ludisphere.py``.

Three requests give full, current coverage:

- ``collections/pokemon/products.json`` — the site-curated Pokémon
  collection. Authoritative category when a product is a member.
- ``collections/one-piece/products.json`` — the site-curated One Piece
  collection. Authoritative category when a product is a member.
- ``products.json`` (full catalogue) — **required, not optional**: the store
  adds brand-new pre-orders to narrow per-expansion collections immediately
  but lags on curating them into the broad ``pokemon``/``one-piece``
  collections, so a hot new pre-order can be missing from both collections
  for a while. The full catalogue is the only single cheap request that is
  guaranteed complete and current (see ``specs/derivegeek.md``).

The same product id can legitimately appear in more than one of the 3
listings (any ``pokemon``/``one-piece`` item is by definition also in the
full catalogue). Collections are scraped first and are authoritative for
``category``; the full catalogue only *gap-fills* ids not already seen, using
a best-effort text/set-code classifier for those items (roughly a third of
this store's Pokémon titles never say "Pokémon" literally — they use French
expansion names / internal set codes like ``ME05``/``EV8.5`` instead, which
the central keyword filter would otherwise silently drop).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

RELEASE_RE = re.compile(r"disponible le\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
PREORDER_TEXT_RE = re.compile(r"produit est en pr[ée]commande", re.IGNORECASE)

# Shopify's hard cap for products.json; also our stop signal — a page that
# comes back shorter than this is the last one, so we never spend an extra
# request confirming an empty page (keeps the listing count == request count).
PAGE_SIZE = 250

# --- best-effort game classifier, for full-catalogue-only items only -------

POKEMON_WORD_RE = re.compile(
    r"pok[ée]mon|\betb\b|dresseur d.?elite|elite trainer|pokebox|\bupc\b",
    re.IGNORECASE,
)
# ME01..ME05, EV1..EV10.5 (Mega Evolution / Ecarlate-Violet era set codes).
POKEMON_CODE_RE = re.compile(r"\bME\d|\bEV\d", re.IGNORECASE)
# From collections.json expansion-collection titles; extend as new sets launch.
POKEMON_EXPANSION_STEMS = [
    "nuit noire", "chaos ascendant", "equilibre parfait", "couronne stellaire",
    "etincelles deferlantes", "prismatique", "fable nebuleuse", "flamme blanche",
    "foudre noire", "fantasmagorique", "transcendant", "crepusculaire",
    "mega evolution", "mega-evolution", "destinee", "aventures ensemble",
    "ecarlate et violet",
]
ONEPIECE_WORD_RE = re.compile(r"one[\s-]?piece", re.IGNORECASE)
# OP01-15, PRB01-02, ST-decks.
ONEPIECE_CODE_RE = re.compile(r"\bOP\d{1,2}\b|\bPRB\d{1,2}\b|\bST\d{1,2}\b", re.IGNORECASE)
# Last resort only: "EB<digits>" collides with a Pokémon internal numbering
# once in this catalogue, disambiguated because the Pokémon checks run first
# (see specs/derivegeek.md "Collision warning").
ONEPIECE_EB_FALLBACK_RE = re.compile(r"\bEB\d{1,2}\b", re.IGNORECASE)


def _classify(title: str) -> str:
    """Best-effort Pokémon/One Piece classifier for full-catalogue-only items.

    Only applied to products not already sourced from a native Shopify
    collection (those are authoritative). Returns ``""`` (unclassified) when
    no game signal is found at all — the safe default, which the central
    engine filter then silently drops.

    All patterns are matched against the accent-stripped, lowercased title
    (via ``scraper.filters.normalize``, the same helper the central filter
    uses). Matching the raw title would miss the standard French accented
    spelling — e.g. "Dresseur d'Élite" — since ``re.IGNORECASE`` folds case
    but not accents; such a title would then fall through to the One Piece
    ``EB<digits>`` fallback and be mislabelled.
    """
    norm = normalize(title)
    if (
        POKEMON_WORD_RE.search(norm)
        or POKEMON_CODE_RE.search(norm)
        or any(stem in norm for stem in POKEMON_EXPANSION_STEMS)
    ):
        return "Pokémon"
    if ONEPIECE_WORD_RE.search(norm) or ONEPIECE_CODE_RE.search(norm):
        return "One Piece"
    if ONEPIECE_EB_FALLBACK_RE.search(norm):
        return "One Piece"
    return ""


@register
class DeriveGeek(BaseScraper):
    name = "derivegeek"
    base_url = "https://derivegeek.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # (collection_handle, forced_category) — fetched first, authoritative category.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        # Same product id can appear in more than one of the 3 listings (any
        # pokemon/one-piece item is by definition also in the full
        # catalogue). Collections are authoritative for category; the full
        # catalogue only gap-fills ids not already seen.
        by_id: dict[str, Product] = {}

        for handle, category in self._collections:
            url = f"{self.base_url}/collections/{handle}/products.json"
            for p in self._scrape_listing(url):
                product = self._parse_product(p, forced_category=category)
                if product is not None:
                    by_id[product.id] = product

        for p in self._scrape_listing(f"{self.base_url}/products.json"):
            pid = str(p.get("id", ""))
            if not pid or pid in by_id:
                continue
            product = self._parse_product(p, forced_category=_classify(p.get("title", "")))
            if product is not None:
                by_id[pid] = product

        yield from by_id.values()

    def _scrape_listing(self, base_url: str) -> Iterable[dict]:
        """Paginate a Shopify products.json-shaped endpoint and yield raw dicts.

        Stops as soon as a page returns fewer than ``PAGE_SIZE`` products (the
        last page), so a single-page listing costs exactly one request rather
        than an extra request to confirm an empty next page — this is what
        keeps the 3-listing request budget at 3 requests/run (see "Request
        budget" in specs/derivegeek.md).

        Defensively handles the store's intermittent non-JSON ``HTTP 200``
        "Something went wrong" error page: log a warning and stop yielding
        from this listing rather than raising (the per-site exception
        handling in ``runner.py`` would otherwise see a confusing traceback
        instead of a clean skip-and-retry).
        """
        page = 1
        while True:
            url = f"{base_url}?limit={PAGE_SIZE}&page={page}"
            text = self.get(url)
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                logger.warning("Non-JSON response from %s; skipping this listing", url)
                return
            products = data.get("products", [])
            yield from products
            if len(products) < PAGE_SIZE:
                return
            page += 1

    def _parse_product(self, p: dict, forced_category: str) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived or when the
        product has no variants (malformed API response).
        """
        product_id = str(p.get("id", ""))
        if not product_id:
            return None

        # No handle -> we can't build a working product URL; skip rather than
        # emit an item that links to a dead /products/ page.
        handle = p.get("handle")
        if not handle:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        body = p.get("body_html", "") or ""
        has_preorder_text = bool(PREORDER_TEXT_RE.search(body))
        m = RELEASE_RE.search(body)
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0].get("src") if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=release,
            availability=self._availability(has_preorder_text, available),
            image_url=image_url,
            category=forced_category,
        )

    @staticmethod
    def _availability(has_preorder_text: bool, available: bool) -> Availability:
        """Map the pre-order sentence + ``available`` boolean to Availability.

        - Pre-order sentence present, ``available == True``  → ``PREORDER``
          (pre-order open — orderable now, has a real price)
        - Pre-order sentence present, ``available == False`` → ``COMING_SOON``
          (announced, not yet orderable, same price already shown)
        - No pre-order sentence, ``available == True``  → ``IN_STOCK``
        - No pre-order sentence, ``available == False`` → ``OUT_OF_STOCK``

        The COMING_SOON/PREORDER split matters: it's what lets a
        ``PREORDER_OPEN`` event fire when a pending pre-order opens (see
        ``scraper/diff.py``); collapsing both into ``PREORDER`` would mean
        the event never fires.
        """
        if has_preorder_text:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

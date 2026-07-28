"""HitNDrop scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's own master, single-game "Tous les
produits" collections (``tcg-pokemon-tous-les-produits`` and
``tcg-one-piece-tous-les-produits``); see ``specs/hitndrop.md`` for why these
two collections are a complete, minimal-request covering set (2 requests/run,
the leanest budget in this repo so far).

``category`` carries **both** the game label and the store's own
``product_type`` (e.g. ``"Pokémon DISPLAY"``), because two different consumers
read that one field and each needs a different half of it:

- The **keyword gate** (``filters.is_target``) and game routing match on
  ``name + category``, and many titles here never say "pokemon"/"one piece" —
  so without the game label the runner silently drops them. This is why
  ``masterset``/``konobacards`` hardcode a game label (see masterset's
  docstring); their feeds also leave ``product_type`` blank, so they stop there.
- **Deal detection** (``scraper/deals.py``, ``scraper/deal_alert.py``) matches
  the same string for a product *type* — that is what earns an item its
  per-booster estimate and its place in the curated deals channel. This store
  ships three displays whose titles are typo'd "DISLPAY", where
  ``product_type`` is the only thing identifying them as displays at all.

Unlike those two stores ``product_type`` is reliably populated here (0/95
sampled products empty), so both halves are available — keep both.

Pre-order state has no tag or title marker at all on this store (``tags`` is
empty on every sampled product) — the only signal is a "Date de sortie"
(release date) parsed out of ``body_html``, compared to today, with
``variants[0]["available"]`` deciding pending (``COMING_SOON``) vs open
(``PREORDER``). No live product exercises either pre-order branch today
(spec gotcha #1); it is the forward-looking mapping for the next real
pre-order this store lists.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

# Label-anchored and site-specific: this store's markup wedges variable inline
# styling between "Date de sortie" and the date itself, hence the generous
# non-greedy digit-free gap. The date shapes themselves are the ones
# `scraper.dates_fr` can parse.
RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,60}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)


@register
class HitNDrop(BaseScraper):
    name = "hitndrop"
    base_url = "https://hitndrop.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's own master, single-game "Tous les produits" collections, each
    # paired with the game label its products get — see spec's "Request budget"
    # for why these 2 (and only these 2) are fetched.
    _collections = [
        ("tcg-pokemon-tous-les-produits", "Pokémon"),
        ("tcg-one-piece-tous-les-produits", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        # The 2 collections have zero id overlap (verified at recon time),
        # but accumulate by id anyway as cheap insurance and to match the
        # established repo pattern (gamesavenue.py, masterset.py).
        by_id: dict[str, Product] = {}
        for handle, game_label in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, game_label)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, game_label: str) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived or when the
        product has no variants (malformed API response).
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None
        release_is_future = bool(release) and is_future(release)

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=(p.get("title") or "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, release_is_future),
            image_url=image_url,
            # Game label first (keyword gate + routing), product type second
            # (deal detection) — see the module docstring for why both.
            category=f"{game_label} {p.get('product_type') or ''}".strip(),
        )

    @staticmethod
    def _availability(available: bool, release_is_future: bool) -> Availability:
        # Whether the parsed release date is in the future only decides
        # *whether this is a pre-order at all*; `available` alone decides
        # pending vs orderable-now.
        if release_is_future:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

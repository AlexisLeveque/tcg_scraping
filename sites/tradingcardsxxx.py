"""TradingCardsXxx scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's own master, single-game collections
(``pokemon`` and ``one-piece``); see ``specs/tradingcardsxxx.md`` for why these
two collections are a complete, minimal-request covering set (2 requests/run,
tying ``hitndrop`` for the leanest budget in this repo).

``category`` carries **both** the game label and the store's own
``product_type`` (e.g. ``"Pokémon Master Packs"``), because two different
consumers read that one field and each needs a different half of it — see
``sites/hitndrop.py``'s docstring for the full rationale (keyword gate/game
routing needs the game label, deal detection needs the product type).
``product_type`` is reliably populated here (0/164 sampled products empty),
so both halves are available.

Pre-order state has no tag or title marker on this store (``tags`` is empty
on every sampled product) — the only signal is a "Date de sortie" (release
date) parsed out of ``body_html``, compared to today, with
``variants[0]["available"]`` deciding pending (``COMING_SOON``) vs open
(``PREORDER``). Unlike ``hitndrop``, the ``PREORDER`` branch is proven live
here (id ``15612158247260``, a One Piece ST30 starter deck releasing ~2
months out and already orderable at recon time); ``COMING_SOON`` is the
unexercised, symmetric counterpart.

This store's Cloudflare edge is more bot-sensitive than the other Shopify
sites in this repo (a burst of unthrottled requests returned a JS challenge
page during recon) — go through ``self.get``/``iter_collection_products`` as
normal and never add custom concurrency or lower the shared throttle.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

# Label-anchored and shared with sites/hitndrop.py's markup shape: this store
# wedges " : " between "Date de sortie" and the date, hence the generous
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
class TradingCardsXxx(BaseScraper):
    name = "tradingcardsxxx"
    base_url = "https://tradingcardsxxx.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's own master, single-game collections, each paired with the
    # game label its products get — see spec's "Request budget" for why these
    # 2 (and only these 2) are fetched.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        # The 2 collections have zero id overlap (verified at recon time),
        # but accumulate by id anyway as cheap insurance and to match the
        # established repo pattern (hitndrop.py, masterset.py).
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

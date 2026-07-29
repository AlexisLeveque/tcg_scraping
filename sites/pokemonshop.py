"""PokemonShop scraper — Shopify ``products.json`` JSON API, no HTML scraping.

The whole catalogue (242 products) fits in a single ``limit=250`` page of the
store-wide ``/products.json`` feed: 1 request/run. No One Piece products exist
on this site (Pokémon + Yu-Gi-Oh only) — Yu-Gi-Oh items are yielded like
anything else and dropped by the central game/keyword filter, per the
no-in-scraper-filtering contract. No ``game_hint`` is set for the same reason:
the catalogue is genuinely mixed, not single-game.

Pagination, the response guards and the site-agnostic field extraction all come
from ``scraper/shopify.py`` (shared with the other Shopify sites), so this file
only owns what actually differs here: the availability mapping.

**Availability** has no dedicated "coming soon"/"sold out" wording anywhere on
the site — Shopify's own ``available`` boolean is the only structural signal.
But 11 of 242 products carry an explicit "Préco"/"Précommande" marker in their
*title*, which gives a real second axis: it lets "not yet released"
(``COMING_SOON``) be told apart from "already released, currently out of stock"
(``OUT_OF_STOCK``) instead of collapsing both into one bucket the way a site
with zero distinguishing signal has to (see ``sites/vcollect.py``). Five very
old Yu-Gi-Oh listings still carry a stale "Précommande" in their title despite
being long-released, which mislabels them as ``COMING_SOON`` — an inherited
stale-title issue, not a scraper bug, and it only affects Yu-Gi-Oh items
(dropped by central game filtering anyway). See specs/pokemonshop.md for the
full mapping and rationale.

Orderability and price are taken across **all** variants rather than
``variants[0]``: every product is single-variant today, but a store that later
splits one (Shrink / No-shrink, "lot de 2" — exactly what vcollect does) would
otherwise read a sold-out first variant as ``OUT_OF_STOCK`` while a second one
is buyable, and ``config.NOTIFY_ONLY_ORDERABLE`` would then silently drop every
alert for it — the expensive direction of error for a buy alert.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

logger = logging.getLogger(__name__)

MAX_PAGES = 3  # headroom; today's 242-product catalogue needs just 1 page

# "Préco"/"Précommande" in the title is this site's only signal that a listing
# is a pre-order rather than an ordinary release — see specs/pokemonshop.md.
PRECO_RE = re.compile(r"pr[ée]co(?:mmande)?", re.IGNORECASE)


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Cheapest orderable variant price, formatted as ``"74.90 €"``.

    Only orderable variants are considered while any exist, so the alert always
    quotes a price you can actually pay. When nothing is orderable the cheapest
    listed price is the useful preview. A non-positive Shopify placeholder
    (``"0.00"``) is treated as "no price yet" — see
    :func:`scraper.shopify.parse_common_fields` for why passing it through
    fires a bogus PRICE_APPEARED then a spurious drop.
    """
    prices = []
    for v in variants:
        if available and not v.get("available"):
            continue
        try:
            price = float(v["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if price > 0:
            prices.append(price)
    if not prices:
        return None
    return f"{min(prices):.2f} €"


@register
class PokemonShop(BaseScraper):
    name = "pokemonshop"
    base_url = "https://www.pokemonshop.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        """Yield one Product per item in the store-wide products.json feed."""
        for p in iter_collection_products(self, max_pages=MAX_PAGES):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when the shared guards reject the item (no stable
        ``id``, no ``handle`` — hence no working URL — or no variants) or when
        it has no name: skipping beats emitting junk.
        """
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None

        name = f.title
        if not name:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        return Product(
            id=f.id,
            name=name,
            url=f.url,
            price=_cheapest_price(variants, available),
            release=None,  # no release-date field exists anywhere in this API
            availability=self._availability(name, available),
            image_url=f.image_url,
            category=f.category.strip(),
        )

    @staticmethod
    def _availability(name: str, available: bool) -> Availability:
        """Map (title says pre-order?) × (orderable now?) to Availability.

        - Title matches the Préco/Précommande regex and not available ->
          ``COMING_SOON`` (announced pre-order, not yet orderable).
        - Title matches and available -> ``PREORDER`` (pre-order open).
        - Title doesn't match and available -> ``IN_STOCK``.
        - Title doesn't match and not available -> ``OUT_OF_STOCK`` — kept
          distinct from COMING_SOON so a restock fires BACK_IN_STOCK, not a
          wrong PREORDER_OPEN.
        """
        if PRECO_RE.search(name):
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

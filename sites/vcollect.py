"""Vcollect scraper — Shopify ``products.json`` JSON API, no HTML scraping.

Vcollect is the rebrand of the originally-requested ``pokeseller14.com``, which
no longer resolves (see specs/vcollect.md banner) — the owner confirmed
``vcollect``/``vcollect.fr`` as the scraper slug and live site. The whole
catalogue (146 products) fits in a single ``limit=250`` page of the site-wide
``/products.json`` feed, so this costs exactly 1 request/run — no per-collection
fetches, which would only cover a subset of the same catalogue for extra cost.

**``category`` is load-bearing here.** Product titles on this store almost
never say "Pokémon" — bare set/product names are used instead (``"Display
Storm Emeralda M6 : Japonais"``, ``"Coffret 30e Anniversaire First Partner
Vol.2 - Chinois"``) — so the central ``config.KEYWORDS`` filter (which matches
on ``name + category``) would silently drop the whole catalogue unless this
scraper injects the game name into ``category`` itself. Unlike
``pika_boutique``, there is no exclusion set to apply: this is a Pokémon-only
specialist and every product, including the protective accessories, is
Pokémon-branded merchandise — see specs/vcollect.md's "category derivation
rule" for the full rationale.

**Variants matter here**, unlike on the project's other Shopify sites. Many
displays are split into "Shrink" / "No shrink" (the dearer one listed first,
15-20 € apart), so both orderability and price are taken across *all* variants
rather than from ``variants[0]``: available if any variant is, priced at the
cheapest orderable one. See :func:`_cheapest_price`.

**Availability** is driven by that any-variant orderability flag (the sole
signal on this store — there is no "coming soon, no price" placeholder, every
product always has a real numeric price). The ``release`` date (best-effort,
from the ``body_html`` characteristics table, parsed by
``scraper.dates_fr.is_future``) only splits the "orderable" case into
``PREORDER`` (future release) vs ``IN_STOCK`` (past/absent release); it never
overrides orderability. No live
example currently exercises the ``PREORDER`` branch — every observed
``available: true`` product either has no parseable release date or one
confirmed in the past — but it is the correctly-designed, forward-looking
mapping (mirrors the framework's own guidance), shipped as specced. See
specs/vcollect.md gotcha #1.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PAGE_SIZE = 250  # Shopify's standard hard cap; the 146-product catalogue fits in 1 page
MAX_PAGES = 3    # generous headroom over today's 1 page

# The characteristics table's release row. The label varies by market ("Sortie",
# "Sortie au Japon", "Sortie en Chine", "Sortie en France", "Sortie des
# extensions au Japon"), hence the open-ended prefix match. The captured value
# is handed to `scraper.dates_fr.is_future`, which owns the date parsing —
# including the vague "4e trimestre 2026" that simply reads as not-future.
RELEASE_RE = re.compile(r'<th scope="row">(Sortie[^<]*)</th>\s*<td>([^<]*)</td>')


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Cheapest orderable variant price, formatted as ``"74.90 €"``.

    Only orderable variants are considered while any exist, so the alert always
    quotes a price you can actually pay: on this store the "Shrink" variant is
    listed first and costs 15-20 € more than "No shrink", and either can sell
    out on its own. When nothing is orderable the whole product is
    ``COMING_SOON``, and the cheapest listed price is the useful preview.

    The price therefore rises when the cheap variant sells out — which never
    alerts (``config.NOTIFY_PRICE_INCREASE`` is False) — and drops back when it
    returns, which is a genuinely actionable alert.
    """
    prices = []
    for v in variants:
        if available and not v.get("available"):
            continue
        try:
            prices.append(float(v["price"]))
        except (KeyError, TypeError, ValueError):
            continue
    if not prices:
        return None
    return f"{min(prices):.2f} €"


@register
class Vcollect(BaseScraper):
    name = "vcollect"
    base_url = "https://vcollect.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"
    game_hint = Game.POKEMON

    def fetch(self) -> Iterable[Product]:
        """Paginate the site-wide products.json feed and yield one Product per item.

        Plain Shopify pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` products (the last page), so the 146-product catalogue
        costs exactly 1 request rather than a wasted 2nd call to confirm an
        empty page. Bounded by ``MAX_PAGES``, which warns rather than
        truncating silently if the catalogue ever outgrows it.

        A non-JSON body ends pagination cleanly instead of aborting the whole
        site: the runner materialises ``fetch()`` with ``list()``, so raising
        here would discard every product already yielded, not just the failed
        page.
        """
        for page in range(1, MAX_PAGES + 1):
            url = f"{self.base_url}/products.json?limit={PAGE_SIZE}&page={page}"
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; stopping pagination",
                    self.name, url,
                )
                return
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] hit the %d-page cap; results may be truncated",
            self.name, MAX_PAGES,
        )

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived, when the
        product has no handle (no working ``/products/`` URL), no name, or no
        variants — skipping beats emitting junk.
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None

        handle = p.get("handle")
        if not handle:
            return None

        name = (p.get("title") or "").strip()
        if not name:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None

        # Not variants[0]: this store splits many displays into "Shrink" /
        # "No shrink" and lists the dearer one first, so taking the first would
        # overstate the price by 15-20 € and hide the item behind every price
        # cap (watchlist max_price, DEAL_ALERT_RULES, the per-booster deal
        # threshold) — the expensive direction of error for a buying alert.
        available = any(v.get("available") for v in variants)
        price = _cheapest_price(variants, available)

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(2).strip() if m else None

        images = p.get("images") or []
        image_url = images[0].get("src") if images else None

        product_type = (p.get("product_type") or "").strip()

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=release,
            availability=self._availability(available, release),
            image_url=image_url,
            category=f"Pokémon {product_type}".strip(),
        )

    @staticmethod
    def _availability(available: bool, release: str | None) -> Availability:
        """Map orderability + the release date text onto an Availability.

        - not ``available`` -> ``COMING_SOON`` (announced, not yet orderable —
          covers both a never-released item and a sold-out one; the site's own
          wording doesn't distinguish them, see spec gotcha #2).
        - ``available`` and ``release`` is a future date -> ``PREORDER``
          (orderable now, not yet released). Unexercised by live data today
          (spec gotcha #1) but the correctly-designed mapping.
        - ``available`` and ``release`` is absent/unparseable/past ->
          ``IN_STOCK``.
        """
        if not available:
            return Availability.COMING_SOON
        if release and is_future(release):
            return Availability.PREORDER
        return Availability.IN_STOCK

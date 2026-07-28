"""Pika-boutique scraper — Shopify ``products.json`` JSON API, no HTML scraping.

The whole-catalogue feed (``/products.json?limit=250&page=N``) is used instead
of any of the site's 108 collections: at 414 products total it costs exactly
2 requests/run (page 1 = 250, page 2 = 164, page 3 empty and never fetched
thanks to the short-page stop condition) and is strictly more complete than
hand-picking collections, since Shopify collections are just tagged views of
the same underlying catalogue. See specs/pika_boutique.md "Request budget".

**``category`` is load-bearing here.** Product titles on this store almost
never say "Pokémon" — they use bare set codes instead (``"Booster Nuit Noire
- ME05"``, ``"BOOSTER EV06"``) — so the central ``config.KEYWORDS`` filter
(which matches on ``name + category``) would silently drop every genuine
Pokémon product unless this scraper injects the game name into ``category``
itself. The site currently sells only Pokémon plus a handful of other-game/
accessory items identifiable by an exhaustive, recon-verified tag set
(``_EXCLUDE_TAGS``). See specs/pika_boutique.md's "category derivation rule"
for the full rationale and validation transcript.

**Single cards are deliberately not yielded.** Unusually for the sites in this
project, 326 of the 399 non-excluded products are single cards — PSA/PCA-graded
singles (``"181 - PSA9 DRACO - Carte gradée -"``) and per-card "Carte unité"
listings — against only 73 sealed products. Letting them through would bury the
sealed pre-order alerts this project exists for under ~4.5x their volume of
single-card churn, since each newly-listed single fires its own NEW event.

This is a *catalogue scoping* decision, not keyword filtering: it says which
products this site contributes at all, the same judgement other scrapers make by
choosing which collections to fetch (``gamesavenue`` pulls only the per-game
collections). This site has no such collection split to scope by, so the
equivalent choice has to be made per row. It cannot be delegated to ``category``
the way the other-game/accessory exclusions are, because ~4 singles are titled
``"POKEMON EB07 - Carte unité ULTRA RARE"`` — the central filter matches on
``name`` too, so those pass whatever the category says.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PAGE_SIZE = 250  # Shopify's confirmed hard cap for products.json on this store
MAX_PAGES = 5    # generous headroom over today's 2 pages (414 products)

PREORDER_RE = re.compile(r"pr[ée]commande", re.I)
RELEASE_RE = re.compile(
    r"(?:sortie(?:\s+officielle)?|disponible|dispo)\s*:?\s*(?:le\s*)?:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)(?:\s+\d{4})?|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)

# Tags that mark a product as NOT a genuine Pokémon product: another TCG, or
# a generic (non-game-specific) accessory. Exhaustive per recon (see spec's
# "category derivation rule" for the cross-checked counts) — every product that
# survives the single-card skip and carries none of these defaults to Pokémon.
_EXCLUDE_TAGS = {"yugi", "naruto", "riftbound", "accessoire", "rangement"}

# Single cards — graded slabs ("Carte gradée", "PSA9", "PCA 10") and per-card
# "Carte unité" listings — as opposed to sealed product. Matched on the title;
# verified against the live catalogue as 326 hits with no false positives, and
# no sealed item missed (the 73 survivors are all boosters/displays/ETBs/
# coffrets/tri- and duopacks/tins). See the module docstring for why these are
# not yielded at all.
_SINGLE_RE = re.compile(r"cartes?\s+grad|carte\s+unit|\bPSA\b|\bPCA\b", re.I)


@register
class PikaBoutique(BaseScraper):
    name = "pika_boutique"
    base_url = "https://pika-boutique.fr"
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
        """Paginate the site-wide products.json feed and yield one Product per item.

        Plain Shopify pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` products (the last page), so the 414-product catalogue
        costs exactly 2 requests rather than a wasted 3rd call to confirm an
        empty page. Bounded by ``MAX_PAGES``, which warns rather than
        truncating silently if the catalogue ever outgrows it.

        A non-JSON body ends pagination cleanly instead of aborting the whole
        site: the runner materialises ``fetch()`` with ``list()``, so raising
        here would discard every product already yielded, not just the failed
        page. Cloudflare fronts this site, so an HTML interstitial served with
        HTTP 200 is the realistic way that happens.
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
        product has no variants, or when it has no handle (malformed API
        response) — skipping beats emitting junk — and for single cards,
        which are out of scope for this site (see module docstring).
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None

        # No handle -> we can't build a working product URL; skip rather than
        # emit an item that links to a dead /products/ page.
        handle = p.get("handle")
        if not handle:
            return None

        title = (p.get("title") or "").strip()
        if _SINGLE_RE.search(title):
            return None

        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        is_preorder_marked = bool(PREORDER_RE.search(title))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0].get("src") if images else None

        return Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=release,
            availability=self._availability(is_preorder_marked, available),
            image_url=image_url,
            category=self._category(p),
        )

    @staticmethod
    def _category(p: dict) -> str:
        """Derive ``category`` from ``tags`` — see module docstring.

        A tag in ``_EXCLUDE_TAGS`` means another game or a generic accessory:
        return *the tag that matched* (not merely the first tag, which need
        not be the matching one) so the result is guaranteed free of
        "pokemon" text and the central keyword filter reliably drops it.

        Everything else is sealed Pokémon product — singles never reach here,
        they're skipped in :meth:`_parse_product`. ``product_type`` is
        appended when set, because for 21 of the 28 products that have one it
        names a type absent from the title ("Duopack Rafflesia" is typed
        "Coffrets") — and both ``scraper.deals`` and ``scraper.deal_alert``
        match on ``name + category``, so keeping it preserves a type signal
        they can use.
        """
        for tag in p.get("tags") or []:
            if tag.lower() in _EXCLUDE_TAGS:
                return tag

        product_type = (p.get("product_type") or "").strip()
        return f"Pokémon {product_type}".strip()

    @staticmethod
    def _availability(is_preorder_marked: bool, available: bool) -> Availability:
        """Map the ``[PRECOMMANDE]`` title marker + ``available`` to Availability.

        - ``[PRECOMMANDE]`` marker present, ``available == True``  → ``PREORDER``
          (pre-order open — orderable now).
        - ``[PRECOMMANDE]`` marker present, ``available == False`` → ``COMING_SOON``
          (announced, not yet orderable).
        - No marker, ``available == True``  → ``IN_STOCK``.
        - No marker, ``available == False`` → ``OUT_OF_STOCK``.

        The COMING_SOON/PREORDER split matters: it's what lets a
        ``PREORDER_OPEN`` event fire when a pending pre-order opens. No live
        Pokémon example currently exercises the COMING_SOON branch (both
        ``[PRECOMMANDE]``-marked live products are non-Pokémon Riftbound
        items, both already ``available: true``) — see spec gotcha #1.
        """
        if is_preorder_marked:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

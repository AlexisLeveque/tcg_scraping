"""Shared Shopify ``products.json`` helper.

Every Shopify storefront exposes ``/collections/<handle>/products.json``, so the
site scrapers that target one (``outpost``, ``japondemande``, ``vegastore``, …)
all need the same guarded pagination loop. Keep that loop here once — with both
safety guards baked in — so a new Shopify site can't accidentally ship without
them:

- **``MAX_PAGES`` bound** — a misbehaving endpoint that ignores ``?page`` and
  keeps returning a full page (WAF, edge cache) would otherwise spin an
  unbounded request loop and hang the whole (synchronous) run.
- **``JSONDecodeError`` guard** — a non-JSON body (Cloudflare interstitial, HTML
  error page) would otherwise raise out of ``fetch()`` and discard every
  collection's data for that run; instead we log and give up on just this
  collection so the others still yield.

Each site keeps its own ``_parse_product`` — only the fetch/paginate/guard part
is shared. Iterate the raw product dicts:

    for p in iter_collection_products(self, handle):
        product = self._parse_product(p)
        ...
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from .base import BaseScraper

logger = logging.getLogger(__name__)

# Shopify's hard cap for products.json; also our stop signal — a page that comes
# back shorter than this is the last one, so we never spend an extra request
# confirming an empty page.
PAGE_SIZE = 250

# Hard ceiling on pages per collection: real collections are a handful of pages,
# so this is generous headroom (5000 items) while bounding the request loop if
# the endpoint ever ignores ?page and keeps returning a full page (WAF, edge
# cache).
MAX_PAGES = 20


def iter_collection_products(
    scraper: BaseScraper,
    handle: str,
    *,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
) -> Iterable[dict]:
    """Yield raw Shopify product dicts from a collection's ``products.json``.

    Paginates until a page returns fewer than ``page_size`` products (the last
    page), so a single-page collection costs exactly one request rather than
    two. Bounded by ``max_pages`` so a misbehaving endpoint can't spin an
    unbounded request loop. A non-JSON response ends this collection cleanly
    (logged) instead of aborting the whole site run.
    """
    for page in range(1, max_pages + 1):
        url = (
            f"{scraper.base_url}/collections/{handle}"
            f"/products.json?limit={page_size}&page={page}"
        )
        try:
            data = json.loads(scraper.get(url))
        except json.JSONDecodeError:
            logger.warning(
                "[%s] non-JSON response for %s; skipping rest of collection",
                scraper.name, url,
            )
            return
        products = data.get("products", [])
        yield from products
        if len(products) < page_size:
            return
    logger.warning(
        "[%s] collection %s hit the %d-page cap; results may be truncated",
        scraper.name, handle, max_pages,
    )

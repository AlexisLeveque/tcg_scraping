"""Shared Shopify ``products.json`` helper.

Every Shopify storefront exposes ``/collections/<handle>/products.json`` and a
store-wide root ``/products.json``, so the site scrapers that target either
(``outpost``, ``japondemande``, ``vegastore``, ``catscollectibles``, …) all need
the same guarded pagination loop. Keep that loop here once — with all three
safety guards baked in — so a new Shopify site can't accidentally ship without
them:

- **``MAX_PAGES`` bound** — a misbehaving endpoint that ignores ``?page`` and
  keeps returning a full page (WAF, edge cache) would otherwise spin an
  unbounded request loop and hang the whole (synchronous) run.
- **``JSONDecodeError`` guard** — a non-JSON body (Cloudflare interstitial, HTML
  error page) would otherwise raise out of ``fetch()`` and discard every
  collection's data for that run; instead we log and give up on just this
  collection so the others still yield.
- **Non-object guard** — a body that *is* valid JSON but not an object
  (``null``, a bare array) parses fine and would then raise ``AttributeError``
  on ``.get`` out of ``fetch()``; it is caught and logged the same way.

Iterate the raw product dicts:

    for p in iter_collection_products(self, handle):   # one collection
        product = self._parse_product(p)
        ...

    for p in iter_collection_products(self):           # whole catalogue
        ...

The *field extraction* half is shared too, via :func:`parse_common_fields`:
every Shopify store exposes the same product shape, so pulling ``id`` /
``title`` / ``variants[0]`` / ``images[0]`` / ``handle`` out of it is identical
work at every site, and so are the guards that make it safe (see that
function's docstring). What legitimately differs per site — and stays in each
site's own ``_parse_product`` — is the availability mapping (which wording or
tag means "pre-order") and the release-date extraction::

    f = parse_common_fields(p, self.base_url)
    if f is None:
        return None
    return Product(..., availability=self._availability(f.available), ...)
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass

from .base import BaseScraper
from .deals import parse_price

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


@dataclass
class CommonFields:
    """The site-agnostic half of a Shopify product, extracted and validated."""

    id: str
    title: str
    url: str
    price: str | None
    available: bool
    image_url: str | None
    category: str
    body_html: str


def parse_common_fields(p: dict, base_url: str) -> CommonFields | None:
    """Extract the fields every Shopify site reads, or ``None`` to skip ``p``.

    Returns ``None`` — skip the product rather than emit junk — when:

    - there is no ``id`` (nothing stable to dedup on), or
    - there are no ``variants`` (malformed response; nothing to price), or
    - there is no ``handle``. A missing/``null`` handle would build
      ``/products/None`` or ``/products/``: a product that passes every other
      guard and then alerts with a dead link, which is the worst outcome for a
      hot pre-order the reader is trying to buy within minutes.

    ``price`` is ``None`` unless the variant price parses to a positive amount.
    A Shopify placeholder ``"0.00"`` is a truthy *string*, so a naive check
    passes it through as ``"0.00 €"`` — which :func:`scraper.diff._has_price`
    accepts as a real price (it only rejects empty / "n/a" / "bientôt"
    wording) while :func:`scraper.deals.parse_price` rejects it. That split
    fires a PRICE_APPEARED on the run the placeholder appears and a
    PRICE_CHANGED "drop" when the real price lands, neither with a per-booster
    line. Treating a non-positive price as "no price yet" keeps both engines
    agreeing.

    Availability wording and release-date extraction stay with the site: those
    genuinely differ per store.
    """
    product_id = str(p.get("id") or "")
    if not product_id:
        return None
    variants = p.get("variants") or []
    if not variants:
        return None
    handle = p.get("handle")
    if not handle:
        return None
    v = variants[0]

    raw_price = v.get("price")
    price = f"{raw_price} €" if raw_price and parse_price(str(raw_price)) else None

    images = p.get("images") or []
    image_url = images[0].get("src") if images else None

    return CommonFields(
        id=product_id,
        title=(p.get("title") or "").strip(),
        url=f"{base_url}/products/{handle}",
        price=price,
        available=bool(v.get("available")),
        image_url=image_url,
        category=p.get("product_type") or "",
        body_html=p.get("body_html") or "",
    )


def iter_collection_products(
    scraper: BaseScraper,
    handle: str | None = None,
    *,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
) -> Iterable[dict]:
    """Yield raw Shopify product dicts from a ``products.json`` endpoint.

    With a ``handle``, reads that collection's
    ``/collections/<handle>/products.json``. With ``handle=None``, reads the
    store-wide root ``/products.json`` — the whole catalogue in one endpoint,
    which is leaner than reassembling it from several collections when a site
    wants everything (see ``sites/catscollectibles.py``).

    Paginates until a page returns fewer than ``page_size`` products (the last
    page), so a single-page collection costs exactly one request rather than
    two. Bounded by ``max_pages`` so a misbehaving endpoint can't spin an
    unbounded request loop. A response that isn't a JSON object ends this
    collection cleanly (logged) instead of aborting the whole site run.
    """
    where = f"collection {handle}" if handle else "root catalogue"
    path = f"/collections/{handle}/products.json" if handle else "/products.json"
    for page in range(1, max_pages + 1):
        url = f"{scraper.base_url}{path}?limit={page_size}&page={page}"
        try:
            data = json.loads(scraper.get(url))
        except json.JSONDecodeError:
            logger.warning(
                "[%s] non-JSON response for %s; skipping rest of %s",
                scraper.name, url, where,
            )
            return
        # Valid JSON that isn't an object (``null``, a bare array — an edge/CDN
        # error page, or an API shape change) slips past the decode guard above
        # and would raise AttributeError out of fetch(), failing the whole site.
        if not isinstance(data, dict):
            logger.warning(
                "[%s] unexpected JSON shape (%s) for %s; skipping rest of %s",
                scraper.name, type(data).__name__, url, where,
            )
            return
        products = data.get("products", [])
        yield from products
        if len(products) < page_size:
            return
    logger.warning(
        "[%s] %s hit the %d-page cap; results may be truncated",
        scraper.name, where, max_pages,
    )

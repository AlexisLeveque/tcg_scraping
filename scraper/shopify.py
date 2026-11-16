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

A **multi-variant** store needs one thing more. ``parse_common_fields`` reads
``variants[0]``, which is only safe where the first-listed variant is the one
the buyer would get; on a store that splits a product into Shrink/No-shrink,
colour or character options it is not, in both directions — the dearer variant
is often listed first (overstating the price), and the cheap one can be the
sold-out one (so a plain ``min()`` would quote a price nobody can pay). Those
sites take orderability across *all* variants and the price from
:func:`cheapest_orderable_price`::

    available = any(v.get("available") for v in variants)
    price = cheapest_orderable_price(variants)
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


def cheapest_orderable_price(
    variants: list[dict], *, currency: str = "EUR"
) -> str | None:
    """Price of the cheapest **orderable** variant, as ``"229.90 €"``.

    Pass ``currency`` for a store that doesn't sell in euros — it is written
    into the string (``"114.99 USD"``, the shape ``sites/catscollectibles.py``
    uses) because :func:`scraper.deals.parse_price` reads it back off there to
    judge the item against its own market's threshold. Defaulting to EUR and
    labelling a US store's prices in euros would measure them against
    ``GREAT_DEAL_THRESHOLD["EUR"]`` (6.4) instead of the USD figure (5.0), and
    flag ordinary US retail pricing as a 🔥 great deal.

    Reading ``variants[0]`` is wrong on any store that splits a product into
    options, and it is wrong in both directions: the dearer "Shrink"/"Scellé"
    variant is commonly listed first (``vcollect``, ``poke_geek``), and the
    first variant can equally be a sold-out one sitting ahead of orderable
    stock — ``snooop`` lists a sold-out 259,90 € "Dracaufeu" ahead of three
    identical items at 229,90 €, so reading it reports the product out of stock
    at a price nobody can pay.

    So: while **any** variant is orderable only those count, which keeps the
    alert quoting a price you can actually pay. When nothing is orderable the
    product is sold out / announced anyway, and the cheapest listed price is
    the useful preview of what it costs when it returns.

    A variant whose price doesn't parse to a **positive** amount is skipped,
    and ``None`` comes back when none is left. That is the same call
    :func:`parse_common_fields` makes on the single-variant path and for the
    same reason: Shopify's ``"0.00"`` placeholder on an announced product reads
    as a real price to :func:`scraper.diff._has_price` but not to
    :func:`scraper.deals.parse_price`, so passing it through fires a bogus
    PRICE_APPEARED now and a bogus "drop" when the real price lands.

    Note the price a caller gets can move when a *variant* sells out rather
    than when the product's price changes (the cheap option going out of stock
    reads as a rise). That is deliberate and costs nothing: a rise never alerts
    (``config.NOTIFY_PRICE_INCREASE`` is False) and the drop back when it
    returns is genuinely actionable.
    """
    prices = []
    orderable = any(v.get("available") for v in variants)
    for v in variants:
        if orderable and not v.get("available"):
            continue
        parsed = parse_price(str(v.get("price") or ""))
        if parsed is not None and parsed[0] > 0:
            prices.append(parsed[0])
    if not prices:
        return None
    amount = f"{min(prices):.2f}"
    return f"{amount} €" if currency == "EUR" else f"{amount} {currency}"


def iter_collection_products(
    scraper: BaseScraper,
    handle: str | None = None,
    *,
    strict: bool = False,
    page_size: int = PAGE_SIZE,
    max_pages: int | None = None,
    head_only: bool = False,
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

    ``strict=True`` makes every one of those anomalies raise ``ValueError``
    instead — the same flag, for the same reason, as
    :func:`scraper.woocommerce.iter_products`. It is not a style preference: it
    follows from :attr:`~scraper.base.BaseScraper.absence_means_unavailable`. On
    a site where absence is the out-of-stock signal, the runner rewrites any
    previously-seen product missing from a run as ``OUT_OF_STOCK``, so a
    *silently* truncated read marks the shortfall sold out and alerts the lot as
    ``BACK_IN_STOCK`` on the next run. Such a site must fail loudly — red on the
    status board, alarm after ``ALARM_MIN_FAILING_HOURS`` — rather than
    hand back a partial catalogue. Note the page cap counts as a truncation
    here too: falling off the end of the loop is exactly the "there was more and
    we did not fetch it" case.

    A site that sets ``absence_means_unavailable`` and *also* has a legitimate
    quiet no-catalogue state (a shop behind its owner's password gate) must not
    express that by yielding nothing either — it raises
    :class:`~scraper.base.SiteClosed`, which the runner abandons the run on
    without writing state. ``strict`` and ``SiteClosed`` are the two halves of
    the same contract: nothing incomplete is ever mistaken for a full catalogue.

    ``head_only=True`` is the one deliberate exception: the caller wants only
    the first ``max_pages`` pages (**one** unless it says otherwise — a head
    read that silently inherited the 20-page safety cap walked 20 pages of a
    store of singles on every run, lemantcg 2026-11-16) — the root ``/products.json`` lists newest
    first, so its head is a cheap new-listings feed (``sites/poke_geek.py``) —
    and reaching the cap is the plan, not a truncation, so it is not logged.
    It cannot be combined with ``strict``, whose whole point is the opposite.
    """
    if head_only and strict:
        raise ValueError("head_only reads a partial listing; strict forbids one")
    if max_pages is None:
        max_pages = 1 if head_only else MAX_PAGES
    where = f"collection {handle}" if handle else "root catalogue"
    path = f"/collections/{handle}/products.json" if handle else "/products.json"

    def fail(message: str, suffix: str, cause: Exception | None = None) -> None:
        """Raise (``strict``) or log and stop, per the docstring above."""
        if strict:
            raise ValueError(f"{scraper.name}: {message}") from cause
        logger.warning("[%s] %s; %s", scraper.name, message, suffix)

    for page in range(1, max_pages + 1):
        url = f"{scraper.base_url}{path}?limit={page_size}&page={page}"
        try:
            data = json.loads(scraper.get(url))
        except json.JSONDecodeError as exc:
            fail(
                f"non-JSON response for {url}",
                f"skipping rest of {where}",
                exc,
            )
            return
        # Valid JSON that isn't an object (``null``, a bare array — an edge/CDN
        # error page, or an API shape change) slips past the decode guard above
        # and would raise AttributeError out of fetch(), failing the whole site.
        if not isinstance(data, dict):
            fail(
                f"unexpected JSON shape ({type(data).__name__}) for {url}",
                f"skipping rest of {where}",
            )
            return
        products = data.get("products", [])
        yield from products
        if len(products) < page_size:
            return
    if head_only:
        return
    fail(
        f"{where} hit the {max_pages}-page cap",
        "results may be truncated",
    )

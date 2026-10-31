"""HakuCards — Shopify storefront JSON API, no HTML scraping.

Small, dedicated Pokémon/One Piece pre-order shop (10 products at recon time).
The whole catalogue fits on one page of the store-wide
``/products.json?limit=250`` — 1 request/run, the leanest budget in this repo.
See ``specs/hakucards.md``.

**``product_type``/``tags`` are empty on every product** — unlike most other
Shopify sites here, game and the pre-order tell both have to come from the
**title**, normalized with :func:`scraper.filters.normalize` so accents
("Pokémon", "précommande") don't need to be spelled out twice.

**The owner deliberately toggles Shopify's password gate on/off with stock.**
A 401 on ``/products.json`` means "closed right now", a routine, recurring,
owner-driven state — not a scraper failure. ``impersonate = "chrome"`` means
the underlying client is ``curl_cffi``, so the raised exception is
``curl_cffi.requests.exceptions.HTTPError`` (NOT a subclass of
``requests.exceptions.HTTPError`` — it descends from ``OSError``), and
``BaseScraper.get`` (via ``scraper.get()``/``http.py``) calls
``raise_for_status()`` before ``iter_collection_products`` ever sees a body,
so this scraper must catch it itself.

**Why this raises ``SiteClosed`` rather than yielding nothing (overriding
recon's suggestion — see the spec's AMENDMENT):** a closure is not a failure
and must not alarm, but it is not an empty catalogue either. Yielding nothing
tells the runner the shop served a catalogue containing no products, which is a
claim about the world we cannot make while the gate is up; it also produces a
green "0 vus / 0 suivis" board entry indistinguishable from a scraper that
silently stopped finding products, and it would become actively destructive the
day this site (or a copy of it) sets ``absence_means_unavailable``. Raising
``SiteClosed`` makes the runner abandon the run with no state write, no events
and no timing or alarm, so a closure/reopen cycle is invisible everywhere but
the status board, which shows a 🔒 line rather than a failure.

**An empty catalogue is treated exactly like a closed one** (``SiteClosed``,
not an error). A 200 carrying zero products is the same fact — "nothing for
sale right now" — reached by a different door, and the owner asked for that
state to stay silent rather than alarm. See :meth:`Hakucards.fetch`.

**``absence_means_unavailable`` stays False**, the default, because this shop
*shows* its sold-out items rather than hiding them: every product in the recon
fixture carries ``available: false`` and is still listed, so the variant flag
already is the sell-out signal and the OUT_OF_STOCK transition fires from it.
Same call, for the same reason, as ``sites/ironshop.py``. Absence here is an
ordinary fetch gap, and the runner's default carry-forward is right.

**Why ``strict=True`` even so:** a *silently* truncated catalogue (non-JSON
page, non-dict body, page-cap overrun) is real breakage, and the cheap
insurance is to surface it as a ``ValueError`` — which alarms — rather than
quietly scrape a fraction of the shop and report success. Cheap because this
store's whole catalogue fits one page, so the strict paths should never fire.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper, SiteClosed
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

logger = logging.getLogger(__name__)


@register
class Hakucards(BaseScraper):
    name = "hakucards"
    base_url = "https://hakucards.fr"
    # Shopify rate-limits per client IP across every store in the fleet.
    throttle_group = "shopify"
    # Same edge fingerprinting story as every other Shopify site here.
    impersonate = "chrome"
    # absence_means_unavailable stays at its default False: this shop lists its
    # sold-out items (every fixture product is `available: false` and still in
    # the feed), so absence is an ordinary fetch gap, not the sell-out signal.
    # See the module docstring, and sites/ironshop.py for the same call.

    def fetch(self) -> Iterable[Product]:
        """Yield one Product per item of the store-wide catalogue.

        ``iter_collection_products`` with no handle reads the root
        ``/products.json`` — the whole catalogue in one request. It guards a
        200 that isn't real JSON, but not the HTTP layer: ``self.get()`` calls
        ``raise_for_status()`` (``scraper/http.py``), so when the owner has
        the password gate up this raises curl_cffi's ``HTTPError`` with a 401
        before ``iter_collection_products`` ever sees a body. That 401 is
        this site's normal "no stock right now" state, so it is caught here
        and turned into ``SiteClosed`` (see module docstring) rather than left
        to propagate as a generic site failure — and rather than swallowed
        into an empty yield, which would report a catalogue the shop never
        served.

        ``list(...)`` forces the generator to run *inside* the try — the
        request only actually happens once the pagination loop is consumed,
        so wrapping just the call to ``iter_collection_products`` would never
        see the 401.

        ``strict=True``: see module docstring — a truncated read is real
        breakage and should alarm rather than pass for a full catalogue.

        The ``curl_cffi`` import is **local on purpose**. ``scraper/http.py``
        lazy-imports the library and raises ``ImpersonateUnavailable`` so that a
        box without it fails *this one site* loudly rather than the whole fleet;
        ``registry.discover()`` imports every module in ``sites/`` with no
        per-module error isolation, so a module-scope import here would turn a
        missing optional dependency into an ImportError out of ``get_enabled()``
        — killing every site and even ``run.py --list``. Importing inside
        ``fetch`` keeps the blast radius exactly where http.py put it.
        """
        from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

        try:
            raw_products = list(iter_collection_products(self, strict=True))
        except CurlHTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status == 401:
                raise SiteClosed(
                    f"{self.name}: closed right now (password gate, HTTP 401)"
                ) from e
            raise  # a different HTTP failure is a real problem; let it surface

        # An empty catalogue is the *same fact* as a closed shop — "nothing for
        # sale right now" — and is treated identically. It is reachable without
        # the gate: the owner can unpublish everything while restocking, an
        # edge/CDN cache can answer 200 with an empty array, and a password-gate
        # variant could answer 200 rather than 401.
        #
        # Deliberately NOT `allow_empty=False` (woocommerce's flag for this),
        # which raises ValueError — a *failure*, so it would alarm on Discord.
        # For this shop "no products right now" is the normal state the owner
        # asked to stay silent, so it raises SiteClosed instead: nothing sent,
        # nothing red, and no 0-product report to muddy the status board.
        if not raw_products:
            raise SiteClosed(
                f"{self.name}: catalogue is empty right now (0 products)"
            )

        for raw in raw_products:
            product = self._parse_product(raw)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        ``product_type``/``tags`` are empty on every product (verified at
        recon), so both the game and the pre-order tell are read off the
        title, normalized to strip accents/case.
        """
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        name_norm = normalize(common.title)
        is_preorder = "precommande" in name_norm

        # The title's "(Précommande)" wording decides only which *branch* of
        # availability applies (pre-order vs ordinary); orderability itself
        # is always the variant `available` flag — a firm price is shown
        # before an item is orderable on this store, so price is never the
        # orderability signal.
        if is_preorder:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        if "pokemon" in name_norm:
            category = "Pokémon"
        elif "one piece" in name_norm:
            category = "One Piece"
        else:
            category = ""

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=cheapest_orderable_price(variants),
            availability=availability,
            image_url=common.image_url,
            category=category,
        )

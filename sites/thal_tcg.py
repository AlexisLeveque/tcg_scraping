"""Thal_TCG scraper — Supabase PostgREST backend (not Shopify, not WooCommerce).

The storefront (thal-tcg.com) is a client-side-rendered React SPA whose product
grid is populated by the browser calling Supabase's REST API directly with a
public "publishable" (anon) API key baked into the JS bundle. A plain fetch of
the HTML pages returns an empty grid — the listing only runs after hydration —
so this scraper talks to the Supabase host directly instead: two flat tables,
``products`` (the "Précommandes" catalogue, every pre-order lifecycle stage)
and ``shop_products`` (the "Produits" in-stock/buy-now catalogue), each
returned whole in one unpaginated response. See specs/thal_tcg.md for the full
field mapping / availability rules and how the endpoints were found.

``fetch()`` is split from the pure parsing functions (``parse_products`` /
``parse_shop_products``) so tests can feed the saved JSON fixtures straight in,
offline, exactly like the fixture-driven ``ultrajeux`` test parses saved HTML.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

SUPABASE_URL = "https://tfrvcwruyducxzbxlabx.supabase.co"
SUPABASE_ANON_KEY = "sb_publishable_ieBJ7AOGZyBJFx9k9E3JNg_0lYXpcro"

# No `is_draft` filter here, unlike SHOP_PRODUCTS_URL — deliberately. The
# storefront's own pre-order listing queries `visible` only, and a draft row is
# live: /products/franky-promo-round-1-st21-011 (is_draft=true, 2026-09-12)
# renders "Paiement ouvert" and an active "Précommander maintenant" exactly like
# its published sibling. Filtering drafts would drop orderable pre-orders.
PRODUCTS_URL = (
    f"{SUPABASE_URL}/rest/v1/products"
    "?select=*&visible=eq.true&order=created_at.desc&limit=1000"
)
SHOP_PRODUCTS_URL = (
    f"{SUPABASE_URL}/rest/v1/shop_products"
    "?select=*&visible=eq.true&is_draft=eq.false&order=created_at.desc&limit=1000"
)

# `state` -> orderable-now states on the `products` (pre-order) table.
_PREORDER_STATES = {"reservation_open", "payment_open"}
_CLOSED_STATES = {"closed", "awaiting_reception", "shipping", "delivered"}

# Cheap defensive guard: a response this size is a sign the true count may
# exceed the project's `limit=1000` cap and pagination would then be needed.
_ROW_CAP_WARNING = 1000


@register
class ThalTcg(BaseScraper):
    name = "thal_tcg"
    base_url = "https://thal-tcg.com"

    def fetch(self) -> Iterable[Product]:
        products_rows = self.get_json(PRODUCTS_URL, headers={"apikey": SUPABASE_ANON_KEY})
        if not isinstance(products_rows, list):
            raise ValueError(
                f"[{self.name}] products endpoint returned a non-list response "
                f"(likely a PostgREST error object): {products_rows!r}"
            )
        if len(products_rows) >= _ROW_CAP_WARNING:
            logger.warning(
                "[%s] products hit the %d-row cap; response may be truncated",
                self.name,
                _ROW_CAP_WARNING,
            )
        yield from parse_products(products_rows, self.base_url)

        shop_rows = self.get_json(SHOP_PRODUCTS_URL, headers={"apikey": SUPABASE_ANON_KEY})
        if not isinstance(shop_rows, list):
            raise ValueError(
                f"[{self.name}] shop_products endpoint returned a non-list response "
                f"(likely a PostgREST error object): {shop_rows!r}"
            )
        if len(shop_rows) >= _ROW_CAP_WARNING:
            logger.warning(
                "[%s] shop_products hit the %d-row cap; response may be truncated",
                self.name,
                _ROW_CAP_WARNING,
            )
        yield from parse_shop_products(shop_rows, self.base_url)


def parse_products(rows: list[dict], base_url: str) -> Iterable[Product]:
    """Parse the ``products`` (pre-order) table's rows into Products."""
    for row in rows:
        if row.get("is_test"):
            continue
        product_id = row.get("id")
        slug = row.get("slug")
        if not product_id or not slug:
            continue

        yield Product(
            id=f"po-{product_id}",
            name=row.get("name") or "",
            url=f"{base_url}/products/{slug}",
            price=_format_price(row.get("price_cents")),
            release=row.get("release_date"),
            availability=_products_availability(row),
            image_url=row.get("image_url"),
            category=row.get("category") or "",
        )


def parse_shop_products(rows: list[dict], base_url: str) -> Iterable[Product]:
    """Parse the ``shop_products`` (in-stock) table's rows into Products."""
    for row in rows:
        if row.get("is_test"):
            continue
        product_id = row.get("id")
        slug = row.get("slug")
        if not product_id or not slug:
            continue

        stock = row.get("stock_total")
        availability = (
            Availability.OUT_OF_STOCK
            if stock is not None and stock <= 0
            else Availability.IN_STOCK
        )

        yield Product(
            id=f"sp-{product_id}",
            name=row.get("name") or "",
            url=f"{base_url}/shop/{slug}",
            price=_format_price(row.get("price_cents")),
            availability=availability,
            image_url=row.get("image_url"),
            category=row.get("category") or "",
        )


def _products_availability(row: dict) -> Availability:
    """Derive `products`-table availability from `state` (+ `stock_total`).

    ``reservation_open``/``payment_open`` are orderable-now states, but a round
    can be open with nothing left in it — the detail page's "Restants: N" comes
    straight from ``stock_total``, and an open round at 0 is not orderable. So:
    open state + a known non-positive stock -> OUT_OF_STOCK (a restock then
    fires BACK_IN_STOCK); open state + null/positive stock -> PREORDER. The
    four closed states are always OUT_OF_STOCK regardless of stock.
    """
    state = row.get("state")
    if state in _PREORDER_STATES:
        stock = row.get("stock_total")
        if stock is not None and stock <= 0:
            return Availability.OUT_OF_STOCK
        return Availability.PREORDER
    if state in _CLOSED_STATES:
        return Availability.OUT_OF_STOCK
    return Availability.UNKNOWN


def _format_price(cents: int | None) -> str | None:
    if not cents or cents <= 0:
        return None
    euros, remainder = divmod(cents, 100)
    return f"{euros},{remainder:02d} €"

"""Tests for the shared Shopify products.json helper.

These lock in the three safety guards every Shopify site relies on: a page cap so
a misbehaving endpoint can't spin an unbounded request loop, a JSON-decode guard
so a non-JSON body ends one collection cleanly instead of aborting the run, and a
non-object guard for valid JSON that isn't a products object. Plus the two URL
shapes: a named collection, and the store-wide root catalogue (``handle=None``).

The second half covers :func:`cheapest_orderable_price`, the pricing rule the
multi-variant stores share — which variant an alert should quote when a product
is split into Shrink/No-shrink, colour or character options.
"""

import json

from scraper.shopify import (
    MAX_PAGES,
    PAGE_SIZE,
    cheapest_orderable_price,
    iter_collection_products,
)


class FakeScraper:
    """Minimal stand-in exposing the ``name``/``base_url``/``get`` the helper uses."""

    name = "fake"
    base_url = "https://example.test"

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0
        self.urls = []

    def get(self, url):
        self.calls += 1
        self.urls.append(url)
        return self._responses.pop(0)


def _page(n):
    return json.dumps({"products": [{"id": i} for i in range(n)]})


def test_stops_on_short_page():
    scraper = FakeScraper([_page(3)])
    products = list(iter_collection_products(scraper, "h"))
    assert scraper.calls == 1
    assert len(products) == 3


def test_paginates_until_short_page():
    # Two full pages then a short one → three requests, all items yielded.
    scraper = FakeScraper([_page(PAGE_SIZE), _page(PAGE_SIZE), _page(5)])
    products = list(iter_collection_products(scraper, "h"))
    assert scraper.calls == 3
    assert len(products) == 2 * PAGE_SIZE + 5


def test_non_json_body_ends_collection_without_raising():
    # A Cloudflare interstitial / HTML error page must not abort the run.
    scraper = FakeScraper(["<html>Just a moment...</html>"])
    products = list(iter_collection_products(scraper, "h"))
    assert scraper.calls == 1
    assert products == []


def test_valid_json_that_is_not_an_object_ends_collection_without_raising():
    # `null` / a bare array parses fine, so the JSONDecodeError guard never
    # fires — without an explicit shape check .get would raise AttributeError
    # out of fetch() and fail the whole site.
    for body in ("null", "[]", '[{"id": 1}]'):
        scraper = FakeScraper([body])
        products = list(iter_collection_products(scraper, "h"))
        assert scraper.calls == 1
        assert products == []


def test_no_handle_reads_the_store_wide_root_catalogue():
    scraper = FakeScraper([_page(3)])
    products = list(iter_collection_products(scraper))
    assert len(products) == 3
    assert scraper.urls == ["https://example.test/products.json?limit=250&page=1"]


def test_handle_reads_that_collection():
    scraper = FakeScraper([_page(3)])
    list(iter_collection_products(scraper, "preorders"))
    assert scraper.urls == [
        "https://example.test/collections/preorders/products.json?limit=250&page=1"
    ]


def test_head_only_defaults_to_one_page():
    import json as _json

    class _S:
        name = "x"
        base_url = "https://x.test"
        urls: list = []

        def get(self, url, **kw):
            self.urls.append(url)
            return _json.dumps({"products": [{"id": i} for i in range(250)]})

    s = _S()
    assert len(list(iter_collection_products(s, head_only=True))) == 250
    assert s.urls == ["https://x.test/products.json?limit=250&page=1"]


def test_runaway_endpoint_is_bounded_by_max_pages():
    # An endpoint that ignores ?page and always returns a full page must not
    # loop forever — it is capped at MAX_PAGES requests.
    scraper = FakeScraper([_page(PAGE_SIZE)] * (MAX_PAGES + 5))
    products = list(iter_collection_products(scraper, "h"))
    assert scraper.calls == MAX_PAGES
    assert len(products) == MAX_PAGES * PAGE_SIZE


def test_head_only_reads_the_first_pages_without_reporting_a_truncation(caplog):
    # The root listing is newest-first, so its head is a new-listings feed:
    # stopping at the cap is the plan, and must not log a warning every run.
    scraper = FakeScraper([_page(PAGE_SIZE)] * 3)
    with caplog.at_level("WARNING"):
        products = list(
            iter_collection_products(scraper, max_pages=1, head_only=True)
        )
    assert scraper.urls == ["https://example.test/products.json?limit=250&page=1"]
    assert len(products) == PAGE_SIZE
    assert not caplog.records


def test_head_only_cannot_be_strict():
    import pytest

    with pytest.raises(ValueError):
        list(iter_collection_products(FakeScraper([]), head_only=True, strict=True))


# --- cheapest orderable variant --------------------------------------------
# Shared by the nine multi-variant stores (vcollect, snooop, poke_geek, kairyu,
# monpokestore, pokemonshop, relictcg, boostrclub, onepiece-cards), each of
# which used to carry its own near-identical copy of this rule.


def test_single_variant_price_is_just_its_price():
    assert cheapest_orderable_price([{"price": "74.90", "available": True}]) == "74.90 €"


def test_the_dearer_first_variant_does_not_set_the_price():
    """The "Shrink"/"Scellé" variant is listed first on several stores and
    costs 15-20 € more, so variants[0] overstates the price."""
    variants = [
        {"price": "199.00", "available": True},
        {"price": "179.00", "available": True},
    ]
    assert cheapest_orderable_price(variants) == "179.00 €"


def test_a_sold_out_cheap_variant_is_ignored_while_others_are_orderable():
    """A plain min() would quote a price nobody can actually pay."""
    variants = [
        {"price": "99.00", "available": False},
        {"price": "229.90", "available": True},
    ]
    assert cheapest_orderable_price(variants) == "229.90 €"


def test_a_sold_out_first_variant_does_not_hide_the_orderable_ones():
    """snooop lists a sold-out 259,90 Dracaufeu ahead of three at 229,90."""
    variants = [
        {"price": "259.90", "available": False},
        {"price": "229.90", "available": True},
        {"price": "229.90", "available": True},
    ]
    assert cheapest_orderable_price(variants) == "229.90 €"


def test_a_fully_sold_out_product_keeps_the_cheapest_listed_price():
    """Nothing is orderable, so the listed price is the useful preview of what
    it will cost when it comes back."""
    variants = [
        {"price": "39.90", "available": False},
        {"price": "14.90", "available": False},
    ]
    assert cheapest_orderable_price(variants) == "14.90 €"


def test_a_zero_placeholder_reads_as_no_price_yet():
    """Shopify's "0.00" on an announced product: diff._has_price accepts
    "0.00 €" as a real price while deals.parse_price rejects it, so carrying it
    fires a bogus PRICE_APPEARED now and a bogus drop when the real one lands."""
    assert cheapest_orderable_price([{"price": "0.00", "available": True}]) is None


def test_a_zero_variant_does_not_undercut_a_real_one():
    variants = [
        {"price": "0.00", "available": True},
        {"price": "59.90", "available": True},
    ]
    assert cheapest_orderable_price(variants) == "59.90 €"


def test_unparseable_and_missing_prices_are_skipped():
    variants = [
        {"available": True},
        {"price": None, "available": True},
        {"price": "n/a", "available": True},
        {"price": "42.00", "available": True},
    ]
    assert cheapest_orderable_price(variants) == "42.00 €"


def test_no_usable_price_anywhere_is_none():
    assert cheapest_orderable_price([{"price": "abc", "available": True}]) is None
    assert cheapest_orderable_price([]) is None


def test_a_missing_available_key_counts_as_not_orderable():
    """Then nothing is orderable, so every variant is a pricing candidate."""
    assert cheapest_orderable_price([{"price": "10.00"}]) == "10.00 €"


def test_a_non_euro_store_labels_its_own_currency():
    """deals.parse_price reads the currency back off the string to pick the
    threshold, so labelling a US store's prices in euros would judge them
    against GREAT_DEAL_THRESHOLD["EUR"] (6.4) rather than USD's (5.0) and flag
    ordinary US retail pricing as a great deal."""
    variants = [{"price": "114.99", "available": True}]
    assert cheapest_orderable_price(variants, currency="USD") == "114.99 USD"
    assert cheapest_orderable_price(variants, currency="CHF") == "114.99 CHF"


def test_the_currency_round_trips_through_the_deal_engine():
    """The whole point of writing it into the string."""
    from scraper.deals import parse_price

    price = cheapest_orderable_price(
        [{"price": "114.99", "available": True}], currency="USD"
    )
    assert parse_price(price) == (114.99, "USD")


# --- strict / absence_means_unavailable pairing -----------------------------


def test_a_shopify_site_that_hides_sold_out_products_must_fetch_strictly():
    """`absence_means_unavailable` makes a short read actively destructive.

    The Shopify half of the bargain `tests/test_woocommerce.py` already makes
    for its own platform. The runner records any previously-seen product
    missing from a run as OUT_OF_STOCK on such a site, so a silently-truncated
    response marks the shortfall sold out and then alerts the lot as
    BACK_IN_STOCK next run. `iter_collection_products` truncates silently on
    three paths (non-JSON page, non-dict body, page cap), so those sites must
    pass `strict=True` and fail loudly instead. Source-based, so it fires for a
    site *added* without it, offline and without touching the network.

    Deliberately **vacuous today**: no Shopify site sets the flag (hakucards
    was a candidate and settled on False, since it lists its sold-out items).
    It has no counterpart to test_woocommerce.py's "guard the guard" check for
    that reason — this exists so that the *first* Shopify site to set the flag
    cannot forget the pairing, which is exactly when nobody would be looking
    for it.
    """
    import inspect
    from pathlib import Path as _Path

    from scraper import registry

    registry.discover()
    offenders = []
    for scraper in registry._REGISTRY.values():
        if not scraper.absence_means_unavailable:
            continue
        source = _Path(inspect.getsourcefile(scraper)).read_text(encoding="utf-8")
        # Only Shopify sites route through this helper; a site on another
        # platform upholds the same contract its own way.
        if "scraper.shopify" not in source:
            continue
        if "strict=True" not in source:
            offenders.append(scraper.name)
    assert not offenders, (
        f"{offenders} set absence_means_unavailable but call "
        f"iter_collection_products without strict=True, so a truncated read "
        f"would mark the missing products sold out (see scraper/shopify.py)"
    )

"""Tests for the shared Shopify products.json helper.

These lock in the three safety guards every Shopify site relies on: a page cap so
a misbehaving endpoint can't spin an unbounded request loop, a JSON-decode guard
so a non-JSON body ends one collection cleanly instead of aborting the run, and a
non-object guard for valid JSON that isn't a products object. Plus the two URL
shapes: a named collection, and the store-wide root catalogue (``handle=None``).
"""

import json

from scraper.shopify import MAX_PAGES, PAGE_SIZE, iter_collection_products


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


def test_runaway_endpoint_is_bounded_by_max_pages():
    # An endpoint that ignores ?page and always returns a full page must not
    # loop forever — it is capped at MAX_PAGES requests.
    scraper = FakeScraper([_page(PAGE_SIZE)] * (MAX_PAGES + 5))
    products = list(iter_collection_products(scraper, "h"))
    assert scraper.calls == MAX_PAGES
    assert len(products) == MAX_PAGES * PAGE_SIZE

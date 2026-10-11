"""Tests for the shared WooCommerce Store API helper.

The guards live here now rather than in thirteen site plugins, so this is where
they are pinned. Each site's own test file still covers what is genuinely its
own: which listings it fetches, its availability mapping, its game attribution.
"""

from __future__ import annotations

import json

import pytest

from scraper.base import BaseScraper
from scraper.models import Product
from scraper.woocommerce import (
    MAX_PAGES,
    PAGE_SIZE,
    format_price,
    iter_products,
    parse_common_fields,
)

URL = "https://shop.example/wp-json/wc/store/v1/products?per_page={page_size}&page={page}"


class _Stub(BaseScraper):
    """A scraper whose `get` replays canned bodies, one per request."""

    name = "stub"
    base_url = "https://shop.example"

    def __init__(self, bodies):
        super().__init__(http=None)
        self.bodies = list(bodies)
        self.urls: list[str] = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies.pop(0) if self.bodies else "[]"

    def fetch(self):  # pragma: no cover - never called
        return []


def _items(n, start=1):
    return json.dumps(
        [{"id": i, "name": f"p{i}", "permalink": f"/p{i}"} for i in range(start, start + n)]
    )


# --- pagination ------------------------------------------------------------


def test_a_short_page_ends_pagination_without_a_confirming_request():
    """A single-page listing must cost exactly one request, not two."""
    scraper = _Stub([_items(3)])
    assert len(list(iter_products(scraper, URL))) == 3
    assert len(scraper.urls) == 1


def test_a_full_page_is_followed_by_the_next():
    scraper = _Stub([_items(PAGE_SIZE), _items(2, start=PAGE_SIZE + 1)])
    assert len(list(iter_products(scraper, URL))) == PAGE_SIZE + 2
    assert len(scraper.urls) == 2
    assert "page=1" in scraper.urls[0] and "page=2" in scraper.urls[1]


def test_params_are_substituted_into_the_template():
    scraper = _Stub([_items(1)])
    template = URL.replace("?", "?category={slug}&")
    list(iter_products(scraper, template, params={"slug": "pokemon"}))
    assert "category=pokemon" in scraper.urls[0]


def test_the_page_cap_bounds_a_misbehaving_endpoint():
    """An endpoint ignoring ?page would otherwise spin requests forever."""
    scraper = _Stub([_items(PAGE_SIZE)] * (MAX_PAGES + 5))
    list(iter_products(scraper, URL))
    assert len(scraper.urls) == MAX_PAGES


def test_the_page_cap_raises_when_strict():
    scraper = _Stub([_items(PAGE_SIZE)] * (MAX_PAGES + 5))
    with pytest.raises(ValueError, match="page cap"):
        list(iter_products(scraper, URL, strict=True))


# --- malformed responses ---------------------------------------------------


def test_non_json_ends_the_listing_when_lenient():
    scraper = _Stub(["<html>Just a moment...</html>"])
    assert list(iter_products(scraper, URL)) == []


def test_non_json_raises_when_strict():
    """A 200 that isn't JSON is a WAF challenge, never an empty catalogue."""
    scraper = _Stub(["<html>Just a moment...</html>"])
    with pytest.raises(ValueError, match="non-JSON"):
        list(iter_products(scraper, URL, strict=True))


def test_a_json_object_is_not_a_product_array():
    """A WooCommerce error body decodes fine and would crash a parser."""
    scraper = _Stub(['{"code":"rest_invalid_param"}'])
    assert list(iter_products(scraper, URL)) == []
    with pytest.raises(ValueError, match="expected a JSON array"):
        list(iter_products(_Stub(['{"code":"x"}']), URL, strict=True))


def test_a_partial_read_stops_before_parsing_junk():
    """The first page's products are still yielded when page 2 is malformed."""
    scraper = _Stub([_items(PAGE_SIZE), "<html>nope</html>"])
    assert len(list(iter_products(scraper, URL))) == PAGE_SIZE


# --- the empty-first-page guard -------------------------------------------


def test_an_empty_first_page_is_allowed_by_default():
    assert list(iter_products(_Stub(["[]"]), URL)) == []


def test_an_empty_first_page_raises_when_the_listing_is_never_empty():
    with pytest.raises(ValueError, match="empty catalogue"):
        list(iter_products(_Stub(["[]"]), URL, allow_empty=False))


def test_the_empty_guard_names_the_listing():
    """The message must say *which* listing broke, on a site fetching several."""
    with pytest.raises(ValueError, match="cartes-pokemon"):
        list(
            iter_products(
                _Stub(["[]"]), URL, allow_empty=False, what="cartes-pokemon"
            )
        )


def test_a_later_empty_page_is_ordinary_pagination():
    """Only page 1 is guarded — a listing running out mid-way is normal."""
    scraper = _Stub([_items(PAGE_SIZE), "[]"])
    assert len(list(iter_products(scraper, URL, allow_empty=False))) == PAGE_SIZE


# --- prices ----------------------------------------------------------------


def test_price_is_built_from_minor_units():
    assert format_price({"price": "2750", "currency_minor_unit": 2}) == "27,50 €"


def test_a_currency_minor_unit_other_than_two_is_honoured():
    assert format_price({"price": "2750", "currency_minor_unit": 3}) == "2,750 €"


def test_swiss_prices_carry_their_currency_and_a_dot():
    """deals.parse_price reads the currency back off the string to pick the
    right threshold, so a Swiss item must not read as euros."""
    assert (
        format_price({"price": "4990", "currency_code": "CHF"}) == "49.90 CHF"
    )


def test_the_default_currency_covers_a_trimmed_prices_block():
    assert format_price({"price": "4990"}, default_currency="CHF") == "49.90 CHF"
    assert format_price({"price": "4990"}) == "49,90 €"


def test_currency_code_wins_over_the_default():
    assert (
        format_price({"price": "100", "currency_code": "EUR"}, default_currency="CHF")
        == "1,00 €"
    )


@pytest.mark.parametrize("value", [None, "", "0", 0, "000", "-5"])
def test_no_usable_price_reads_as_no_price_yet(value):
    """A zero or absent amount must be None, not "0,00 €" — otherwise
    diff._has_price sees a price where deals.parse_price sees none, firing a
    bogus PRICE_APPEARED and then a bogus drop."""
    assert format_price({"price": value}) is None


@pytest.mark.parametrize("value", ["abc", "27.50", {}, []])
def test_a_present_but_unparseable_price_raises(value):
    """It must NOT degrade to "no price yet".

    The thirteen hand-rolled copies this replaced all called int() unguarded,
    so a shop serving decimal prices or a corrupted price field failed the site
    — red on the status board, alarmed after ALARM_MIN_FAILING_HOURS.
    Swallowing it instead would leave every product on the site silently
    priceless (no price events, no deal detection, no per-booster line) while
    everything still looked healthy.
    """
    with pytest.raises((ValueError, TypeError)):
        format_price({"price": value})


def test_a_missing_prices_block_is_no_price():
    assert format_price(None) is None
    assert format_price({}) is None


def test_a_corrupt_minor_unit_falls_back_to_two():
    assert format_price({"price": "2750", "currency_minor_unit": "x"}) == "27,50 €"


# --- common fields ---------------------------------------------------------


def test_common_fields_extracts_what_every_site_reads():
    fields = parse_common_fields(
        {
            "id": 42,
            "name": "Display Pok&eacute;mon",
            "permalink": "https://shop.example/p/42",
            "prices": {"price": "12900", "currency_minor_unit": 2},
            "categories": [
                {"name": "Pok&eacute;mon", "slug": "pokemon"},
                {"name": "Display", "slug": "display"},
            ],
            "images": [{"src": "https://cdn.example/a.jpg"}],
        },
        _Stub([]),
    )
    assert fields.id == "42"
    assert fields.name == "Display Pokémon"
    assert fields.url == "https://shop.example/p/42"
    assert fields.price == "129,00 €"
    assert fields.category == "Pokémon, Display"
    assert fields.slugs == {"pokemon", "display"}
    assert fields.image_url == "https://cdn.example/a.jpg"


def test_a_product_without_an_id_is_skipped():
    """No stable dedup key, so emitting it would be junk."""
    assert parse_common_fields({"name": "x", "permalink": "/x"}, _Stub([])) is None


@pytest.mark.parametrize("permalink", [None, "", 0])
def test_a_product_without_a_permalink_is_skipped(permalink):
    """absolute("") is the shop homepage, so the product would alert with a
    link that goes nowhere — the worst outcome on a hot pre-order. The Shopify
    helper makes the same call about a missing handle."""
    assert parse_common_fields({"id": 1, "permalink": permalink}, _Stub([])) is None


def test_every_category_is_joined_not_just_the_first():
    """Two consumers read Product.category — the keyword gate needs the game,
    deal detection needs the type — and the game-level term is not always
    first."""
    fields = parse_common_fields(
        {
            "id": 1,
            "permalink": "/x",
            "categories": [
                {"name": "Cartes gradées"},
                {"name": "Cartes pokémon"},
            ],
        },
        _Stub([]),
    )
    assert fields.category == "Cartes gradées, Cartes pokémon"


def test_a_json_null_field_does_not_crash():
    """`.get(k, "")` returns None for a present-but-null key, and
    html.unescape(None) raises out of fetch(), discarding the whole site."""
    fields = parse_common_fields(
        {"id": 7, "name": None, "permalink": "/x", "categories": [{"name": None}]},
        _Stub([]),
    )
    assert fields.name == ""
    assert fields.category == ""


def test_a_relative_permalink_is_resolved():
    fields = parse_common_fields({"id": 1, "permalink": "/produit/x"}, _Stub([]))
    assert fields.url == "https://shop.example/produit/x"


def test_an_image_entry_without_a_src_is_no_image():
    """urljoin(base, None) raises TypeError, which would fail the whole site."""
    fields = parse_common_fields(
        {"id": 1, "permalink": "/x", "images": [{}]}, _Stub([])
    )
    assert fields.image_url is None


def test_a_site_that_hides_sold_out_products_must_fetch_strictly():
    """`absence_means_unavailable` makes a short read actively destructive.

    The runner records any previously-seen product missing from a run as
    OUT_OF_STOCK on such a site, so a silently-truncated response marks the
    shortfall sold out and then alerts the lot as BACK_IN_STOCK next run. Those
    sites must therefore raise rather than yield a partial catalogue — which is
    what `strict=True` does. Nothing but this test enforces the pairing, the
    same bargain `tests/test_throttle_groups.py` makes for Shopify's
    `throttle_group`: source-based, so it fires for a site *added* without it,
    offline and without touching the network.
    """
    import inspect
    from pathlib import Path

    from scraper import registry

    registry.discover()
    offenders = []
    for scraper in registry._REGISTRY.values():
        if not scraper.absence_means_unavailable:
            continue
        source = Path(inspect.getsourcefile(scraper)).read_text(encoding="utf-8")
        # Only WooCommerce sites route through this helper; a site on another
        # platform upholds the same contract its own way.
        if "scraper.woocommerce" not in source:
            continue
        if "strict=True" not in source:
            offenders.append(scraper.name)
    assert not offenders, (
        f"{offenders} set absence_means_unavailable but call iter_products "
        f"without strict=True, so a truncated read would mark the missing "
        f"products sold out (see scraper/woocommerce.py)"
    )


def test_the_strict_guard_actually_matches_some_sites():
    """Guard the guard: a broken marker would make the check vacuous."""
    from scraper import registry

    registry.discover()
    strict_sites = [
        s.name for s in registry._REGISTRY.values() if s.absence_means_unavailable
    ]
    assert len(strict_sites) >= 2


def test_the_fields_feed_a_product_unchanged():
    """The helper's output is what sites hand to Product, so it must fit."""
    fields = parse_common_fields(
        {"id": 5, "name": "x", "permalink": "/x", "prices": {"price": "100"}},
        _Stub([]),
    )
    product = Product(
        id=fields.id, name=fields.name, url=fields.url, price=fields.price
    )
    assert product.id == "5" and product.price == "1,00 €"


# --- password-protected products -------------------------------------------


def test_a_password_protected_item_is_recorded_as_locked():
    """The Store API serves a password-protected product as in stock and
    purchasable; only `is_password_protected` says the cart will refuse it."""
    body = json.dumps([
        {"id": 25180, "name": "UPC", "permalink": "/upc", "is_in_stock": True,
         "is_password_protected": True},
        {"id": 22981, "name": "ETB", "permalink": "/etb", "is_in_stock": True,
         "is_password_protected": False},
        {"id": 3, "name": "old shop", "permalink": "/old"},  # field absent
    ])
    scraper = _Stub([body])
    assert len(list(iter_products(scraper, URL))) == 3
    assert scraper.locked_ids == {"25180"}


def test_the_shared_fields_request_the_lock():
    """Sites that trim the payload build on FIELDS; without the flag in it the
    lock is never seen and the product alerts as orderable."""
    from scraper.woocommerce import FIELDS

    assert "is_password_protected" in FIELDS.split(",")

import json
from pathlib import Path

import pytest

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.thal_tcg import PRODUCTS_URL, SHOP_PRODUCTS_URL, ThalTcg, parse_products, parse_shop_products

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PRODUCTS_FIXTURE = FIXTURES / "thal_tcg_products.json"
SHOP_PRODUCTS_FIXTURE = FIXTURES / "thal_tcg_shop_products.json"

BASE_URL = "https://thal-tcg.com"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text())


def _scraper(products_payload, shop_payload) -> ThalTcg:
    """A scraper whose `get_json` serves the two fixed payloads — so `fetch`
    itself is exercised, not just the pure `parse_*` helpers."""

    def fake_get_json(url: str, **kwargs):
        if url == PRODUCTS_URL:
            return products_payload
        if url == SHOP_PRODUCTS_URL:
            return shop_payload
        raise AssertionError(f"unexpected URL: {url}")

    scraper = ThalTcg(http=None)  # fake_get_json replaces the only network call
    scraper.get_json = fake_get_json  # type: ignore[method-assign]
    return scraper


def test_parses_all_preorder_rows():
    rows = _load(PRODUCTS_FIXTURE)
    assert len(rows) == 68
    products = list(parse_products(rows, BASE_URL))
    assert len(products) == 68


def test_parses_all_shop_rows():
    rows = _load(SHOP_PRODUCTS_FIXTURE)
    assert len(rows) == 16
    products = list(parse_shop_products(rows, BASE_URL))
    assert len(products) == 16


def test_preorder_payment_open_row():
    rows = _load(PRODUCTS_FIXTURE)
    products = {p.id: p for p in parse_products(rows, BASE_URL)}
    row = next(r for r in rows if r["name"] == "OP18 EN — Display")
    p = products[f"po-{row['id']}"]
    assert p.name == "OP18 EN — Display"
    assert p.price == "170,00 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "2026-11-20"
    assert p.url == f"{BASE_URL}/products/op18-en-display"
    assert p.category == "One Piece TCG"


def test_closed_row_maps_to_out_of_stock():
    rows = _load(PRODUCTS_FIXTURE)
    products = {p.id: p for p in parse_products(rows, BASE_URL)}
    row = next(r for r in rows if r["state"] == "closed")
    p = products[f"po-{row['id']}"]
    assert p.availability == Availability.OUT_OF_STOCK


def test_preorder_ids_are_prefixed():
    rows = _load(PRODUCTS_FIXTURE)
    products = list(parse_products(rows, BASE_URL))
    assert all(p.id.startswith("po-") for p in products)


def test_shop_product_in_stock():
    rows = _load(SHOP_PRODUCTS_FIXTURE)
    products = {p.id: p for p in parse_shop_products(rows, BASE_URL)}
    row = next(r for r in rows if r["stock_total"] > 0)
    p = products[f"sp-{row['id']}"]
    assert p.availability == Availability.IN_STOCK
    assert p.id.startswith("sp-")
    assert p.release is None


def test_shop_product_zero_stock_is_out_of_stock():
    row = {
        "id": "zzz-zero-stock",
        "name": "Test Zero Stock Shop Item",
        "slug": "test-zero-stock-shop-item",
        "category": "One Piece TCG",
        "image_url": None,
        "price_cents": 1000,
        "stock_total": 0,
        "is_test": False,
    }
    products = list(parse_shop_products([row], BASE_URL))
    assert len(products) == 1
    assert products[0].availability == Availability.OUT_OF_STOCK


def test_is_test_rows_are_skipped():
    row = {
        "id": "test-row-id",
        "name": "Should be skipped",
        "slug": "should-be-skipped",
        "category": "One Piece TCG",
        "price_cents": 1000,
        "state": "payment_open",
        "stock_total": 10,
        "is_test": True,
    }
    assert list(parse_products([row], BASE_URL)) == []
    assert list(parse_shop_products([row], BASE_URL)) == []


def test_rows_missing_id_or_slug_are_skipped():
    no_id = {"slug": "x", "name": "No id", "is_test": False}
    no_slug = {"id": "abc", "name": "No slug", "is_test": False}
    assert list(parse_products([no_id, no_slug], BASE_URL)) == []
    assert list(parse_shop_products([no_id, no_slug], BASE_URL)) == []


def test_open_round_with_zero_stock_is_out_of_stock():
    """A round can be 'open' (payment_open) with nothing left to sell."""
    row = {
        "id": "zzz-sold-out-preorder",
        "name": "Test Sold Out Preorder",
        "slug": "test-sold-out-preorder",
        "category": "One Piece TCG",
        "image_url": None,
        "price_cents": 5000,
        "release_date": "2026-12-01",
        "state": "payment_open",
        "stock_total": 0,
        "is_test": False,
    }
    products = list(parse_products([row], BASE_URL))
    assert len(products) == 1
    assert products[0].availability == Availability.OUT_OF_STOCK


def test_open_round_with_null_stock_is_preorder():
    row = {
        "id": "zzz-null-stock-preorder",
        "name": "Test Null Stock Preorder",
        "slug": "test-null-stock-preorder",
        "category": "One Piece TCG",
        "image_url": None,
        "price_cents": 5000,
        "release_date": "2026-12-01",
        "state": "reservation_open",
        "stock_total": None,
        "is_test": False,
    }
    products = list(parse_products([row], BASE_URL))
    assert len(products) == 1
    assert products[0].availability == Availability.PREORDER


def test_price_formatting_none_for_missing_or_nonpositive():
    row_none = {
        "id": "zzz-no-price",
        "name": "No Price Item",
        "slug": "no-price-item",
        "category": "One Piece TCG",
        "price_cents": None,
        "state": "payment_open",
        "stock_total": 5,
        "is_test": False,
    }
    row_zero = {
        "id": "zzz-zero-price",
        "name": "Zero Price Item",
        "slug": "zero-price-item",
        "category": "One Piece TCG",
        "price_cents": 0,
        "state": "payment_open",
        "stock_total": 5,
        "is_test": False,
    }
    products = list(parse_products([row_none, row_zero], BASE_URL))
    assert all(p.price is None for p in products)


def test_non_list_response_raises():
    """A PostgREST error object must raise, not be treated as an empty catalogue."""
    error_response = {"message": "invalid input", "code": "PGRST100"}
    scraper = _scraper(error_response, [])
    with pytest.raises(ValueError):
        list(scraper.fetch())


def test_fetch_over_real_fixtures_yields_combined_catalogue():
    """The real `fetch()`, driven through both saved fixtures."""
    products_rows = _load(PRODUCTS_FIXTURE)
    shop_rows = _load(SHOP_PRODUCTS_FIXTURE)
    scraper = _scraper(products_rows, shop_rows)
    products = list(scraper.fetch())
    assert len(products) == 68 + 16


def test_targeted_products_count_matches_spec():
    """~79 rows (One Piece + Pokémon) of the combined 84 should pass is_target."""
    products_rows = _load(PRODUCTS_FIXTURE)
    shop_rows = _load(SHOP_PRODUCTS_FIXTURE)
    items = list(parse_products(products_rows, BASE_URL)) + list(
        parse_shop_products(shop_rows, BASE_URL)
    )
    assert len(items) == 84
    targeted = [p for p in items if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(targeted) == 79

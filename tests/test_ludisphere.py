"""Offline tests for the Ludisphere scraper.

The fixture ``fixtures/ludisphere_api.json`` was captured from:
  https://ludisphere.fr/collections/one-piece-card-game-precommande/products.json?limit=250

All tests call ``_parse_product()`` directly — no network access is required.
"""

from pathlib import Path
import json

import pytest

from scraper.models import Availability
from sites.ludisphere import Ludisphere

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ludisphere_api.json"


def _load_products() -> list:
    """Load the JSON fixture and parse every product through the scraper."""
    scraper = Ludisphere(http=None)
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    results = []
    for p in data.get("products", []):
        parsed = scraper._parse_product(p)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_all_products_in_fixture():
    """All 53 products in the One Piece collection fixture are parsed."""
    products = _load_products()
    assert len(products) == 53


def test_oos_regular_product_fields():
    """A product without the 'precommande' tag and available=false → OUT_OF_STOCK."""
    products = _load_products()
    # First product in fixture: One Piece OP17 Double pack
    p = next(p for p in products if p.id == "10724871733581")
    assert p.name == "One Piece OP17 Double pack - 2 boosters JCC FR"
    assert p.url == "https://ludisphere.fr/products/one-piece-op17-double-pack-2-boosters-jcc-fr"
    assert p.price == "12.00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "One Piece"
    assert p.image_url is not None


def test_oos_preorder_product_fields():
    """A product with 'precommande' tag and available=false → OUT_OF_STOCK (quota filled)."""
    products = _load_products()
    # This product has precommande + available=false in the fixture
    p = next(p for p in products if p.id == "10572806390093")
    assert p.name == "One Piece Card Game – Premium Card Collection: Best Selection Vol. 6"
    assert p.url == (
        "https://ludisphere.fr/products/"
        "one-piece-card-game-premium-card-collection-best-selection-vol-6"
    )
    assert p.price == "37.50 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "One Piece"


def test_category_set_to_one_piece_from_tags():
    """Every product in the One Piece collection fixture has category='One Piece'."""
    products = _load_products()
    for p in products:
        assert p.category == "One Piece", (
            f"Expected category='One Piece' for {p.name!r}, got {p.category!r}"
        )


def test_preorder_availability_mapping():
    """Synthetic: precommande tag + available=true → PREORDER."""
    scraper = Ludisphere(http=None)
    synthetic = {
        "id": 999999999,
        "title": "Test One Piece Preorder Product",
        "handle": "test-one-piece-preorder",
        "product_type": "JCC/JCE",
        "tags": ["One Piece", "precommande", "tcg"],
        "variants": [{"price": "49.90", "available": True}],
        "images": [],
    }
    p = scraper._parse_product(synthetic)
    assert p is not None
    assert p.id == "999999999"
    assert p.price == "49.90 €"
    assert p.availability == Availability.PREORDER
    assert p.category == "One Piece"


def test_sold_out_preorder_reopening_fires_preorder_open_event():
    """End-to-end guard: a quota-exhausted pre-order (available:false →
    OUT_OF_STOCK) whose SD PreOrder slots re-open (available:true → PREORDER)
    must emit a PREORDER_OPEN event, so the user is alerted it's orderable
    again."""
    from scraper.diff import diff_product
    from scraper.events import EventType

    scraper = Ludisphere(http=None)
    base = {
        "id": 777777777,
        "title": "One Piece OP-17 Booster Display",
        "handle": "one-piece-op17-display",
        "product_type": "JCC/JCE",
        "tags": ["One Piece", "precommande", "tcg"],
        "images": [],
    }
    sold_out = scraper._parse_product({**base, "variants": [{"price": "89.90", "available": False}]})
    reopened = scraper._parse_product({**base, "variants": [{"price": "89.90", "available": True}]})
    assert sold_out.availability == Availability.OUT_OF_STOCK
    assert reopened.availability == Availability.PREORDER

    # No event while it stays sold out (OUT_OF_STOCK → OUT_OF_STOCK is silent).
    assert diff_product(sold_out.snapshot(), sold_out) == []
    # The re-open transition fires exactly PREORDER_OPEN.
    events = diff_product(sold_out.snapshot(), reopened)
    assert [e.type for e in events] == [EventType.PREORDER_OPEN]


def test_in_stock_availability_mapping():
    """Synthetic: no precommande tag + available=true → IN_STOCK."""
    scraper = Ludisphere(http=None)
    synthetic = {
        "id": 888888888,
        "title": "One Piece Released Product",
        "handle": "one-piece-released",
        "product_type": "JCC/JCE",
        "tags": ["One Piece", "réel", "tcg"],
        "variants": [{"price": "24.99", "available": True}],
        "images": [],
    }
    p = scraper._parse_product(synthetic)
    assert p is not None
    assert p.availability == Availability.IN_STOCK


def test_product_with_no_id_returns_none():
    """A product dict with no id is skipped."""
    scraper = Ludisphere(http=None)
    bad = {
        "id": "",
        "title": "Ghost product",
        "handle": "ghost",
        "product_type": "JCC/JCE",
        "tags": [],
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_product_with_no_variants_returns_none():
    """A product dict with no variants is skipped."""
    scraper = Ludisphere(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless product",
        "handle": "variantless",
        "product_type": "JCC/JCE",
        "tags": [],
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad) is None

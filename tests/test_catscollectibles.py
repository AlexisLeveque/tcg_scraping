"""Offline tests for the Cat's Collectibles scraper.

Fixtures were captured from the Shopify root ``products.json`` API (whole
catalogue, not scoped to a collection):
  - fixtures/catscollectibles_products_page1.json (page=1, 250 products)
  - fixtures/catscollectibles_products_page2.json (page=2, 103 products)

All tests call ``_parse_product()`` directly — no network access is required.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from scraper.filters import is_target
from scraper.models import Availability
from sites.catscollectibles import CatsCollectibles

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PAGE1 = FIXTURES / "catscollectibles_products_page1.json"
PAGE2 = FIXTURES / "catscollectibles_products_page2.json"


@lru_cache(maxsize=None)
def _load(fixture_path: Path) -> list:
    """Parse a fixture page into Products.

    Cached: page 1 is 464 KB and most tests below assert on a single product,
    so without this the suite re-reads and re-parses the largest fixture in the
    repo once per test. Products are never mutated by these tests, so sharing
    the parsed list across them is safe.
    """
    scraper = CatsCollectibles(http=None)  # _parse_product doesn't touch the network
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    results = []
    for p in data.get("products", []):
        parsed = scraper._parse_product(p)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_all_page1_products():
    assert len(_load(PAGE1)) == 250


def test_parses_all_page2_products():
    assert len(_load(PAGE2)) == 103


def test_language_hint_is_english():
    """Gotcha #2: this is a US/English store; untagged names would otherwise
    default to French via scraper.filters.is_french."""
    assert CatsCollectibles.language_hint == "en"


def test_category_folds_in_tags_so_title_without_game_word_still_matches():
    """Gotcha #1: the game is only carried by tags, not the title. A product
    titled without "pokemon"/"one piece" must still pass the central
    is_target() keyword filter thanks to tags folded into category."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15099728953714")
    assert p.name == "Terapagos UPC (Spanish)"
    assert "pokemon" not in p.name.lower()
    assert p.category == "Trading Cards, Pokemon, Pokemon tcg"
    assert is_target(p, ["one piece", "pokemon"], ["event", "evenement", "tournoi"])


def test_second_no_title_match_example_one_piece():
    """Same gotcha, One Piece side: "OP12 - Legacy of the Master" carries no
    game word in the title either."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "14930776392050")
    assert p.name == "OP12 - Legacy of the Master"
    assert p.category == "Trading Cards, Luffy, One Piece"
    assert is_target(p, ["one piece", "pokemon"], ["event", "evenement", "tournoi"])


def test_preorder_pending_marker_and_unavailable_is_coming_soon():
    """Title has the pre-order marker, available:false -> COMING_SOON."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15109185405298")
    assert p.name == "*Pre-order* Naruto - Special Collector Box Ninja Age"
    assert p.price == "114.99 USD"
    assert p.availability == Availability.COMING_SOON
    assert p.release == "Approx. August 03"


def test_preorder_marker_and_available_is_open_preorder():
    """Title has the pre-order marker, available:true -> PREORDER (open)."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15096049697138")
    assert p.name == "*PREORDER* LORCANA Disney Booster box : Attack of the Vine (JAPANESE)"
    assert p.price == "114.99 USD"
    assert p.availability == Availability.PREORDER


def test_no_marker_and_available_is_in_stock():
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15127829676402")
    assert p.name == "Pitch Black Elite Trainer Box + Booster Bundle Combo"
    assert p.price == "109.99 USD"
    assert p.availability == Availability.IN_STOCK
    assert p.url == (
        "https://www.catscollectiblestcg.com/products/"
        "pitch-black-elite-trainer-box-booster-bundle-combo"
    )
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0937/7772/3762/files/"
        "CopyofCopyofProduct_1.png?v=1784547710"
    )


def test_no_marker_and_unavailable_is_out_of_stock():
    """An ordinary sold-out item, not a pre-order."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15116247335282")
    assert p.name == (
        "Riftbound Secret Garden Limited Edition Gift Box - "
        "Ivern and Lillia (Chinese)"
    )
    assert p.price == "64.99 USD"
    assert p.availability == Availability.OUT_OF_STOCK


def test_release_extracted_with_strict_colon_anchored_regex():
    """Gotcha #5: only a handful of products carry a clean, colon-anchored
    Release(s)/(d) prose line in body_html."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15098783990130")
    assert p.name == "*Pre-Order* ONE PIECE × ROUND 1 Promo 1 Pack"
    assert p.release == "Saturday, July 18, 2026"


def test_release_is_none_when_no_colon_anchored_match():
    """The majority of products have no clean Release: line -> release=None."""
    products = _load(PAGE1)
    p = next(p for p in products if p.id == "15099728953714")
    assert p.release is None


def test_product_with_no_id_returns_none():
    scraper = CatsCollectibles(http=None)
    bad = {
        "id": "",
        "title": "Ghost product",
        "handle": "ghost",
        "product_type": "Trading Cards",
        "tags": ["Pokemon"],
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_product_with_no_variants_returns_none():
    scraper = CatsCollectibles(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless product",
        "handle": "variantless",
        "product_type": "Trading Cards",
        "tags": ["Pokemon"],
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_fetch_dedupes_by_id_across_pages(monkeypatch):
    """Accumulate-by-id gotcha (spec "Dedup note"): if an id appears on both
    pages within a single run, the later page wins. Page 1 is a full 250-item
    page (so pagination actually continues to page 2, per PAGE_SIZE)."""
    scraper = CatsCollectibles(http=None)

    def _product(i, **overrides):
        base = {
            "id": i,
            "title": f"Product {i}",
            "handle": f"product-{i}",
            "body_html": "",
            "product_type": "Trading Cards",
            "tags": ["Pokemon"],
            "variants": [{"price": "9.99", "available": True}],
            "images": [],
        }
        base.update(overrides)
        return base

    page1_products = [_product(i) for i in range(1, 250)] + [
        _product(
            111,
            title="Duplicate Product (page1 view)",
            variants=[{"price": "29.99", "available": False}],
        )
    ]
    page1_payload = {"products": page1_products}
    page2_payload = {
        "products": [
            _product(
                111,
                title="Duplicate Product (page2 view)",
                variants=[{"price": "29.99", "available": True}],
            )
        ]
    }

    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url:
            return json.dumps(page1_payload)
        if "page=2" in url:
            return json.dumps(page2_payload)
        return json.dumps({"products": []})

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())
    dup = next(p for p in products if p.id == "111")
    assert dup.name == "Duplicate Product (page2 view)"
    assert dup.availability == Availability.IN_STOCK
    # 249 unique ids: range(1, 250) already includes id 111 once, and the
    # appended page1 "page1 view" duplicate collapses onto it; page2's
    # "page2 view" then overwrites that same id rather than adding a new one.
    assert len(products) == 249
    # Exactly 2 requests: full page1 (250, continues) then short page2 (1, stops).
    assert calls == [
        "https://www.catscollectiblestcg.com/products.json?limit=250&page=1",
        "https://www.catscollectiblestcg.com/products.json?limit=250&page=2",
    ]


def test_fetch_stops_after_short_page(monkeypatch):
    """A page returning fewer than PAGE_SIZE products is the last one — no
    page-3 request is made."""
    scraper = CatsCollectibles(http=None)

    full_page = {
        "products": [
            {
                "id": i,
                "title": f"Product {i}",
                "handle": f"product-{i}",
                "body_html": "",
                "product_type": "Trading Cards",
                "tags": ["Pokemon"],
                "variants": [{"price": "9.99", "available": True}],
                "images": [],
            }
            for i in range(250)
        ]
    }
    short_page = {
        "products": [
            {
                "id": 9999,
                "title": "Last Product",
                "handle": "last-product",
                "body_html": "",
                "product_type": "Trading Cards",
                "tags": ["Pokemon"],
                "variants": [{"price": "9.99", "available": True}],
                "images": [],
            }
        ]
    }

    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url:
            return json.dumps(full_page)
        if "page=2" in url:
            return json.dumps(short_page)
        return json.dumps({"products": []})

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())
    assert len(products) == 251
    assert calls == [
        "https://www.catscollectiblestcg.com/products.json?limit=250&page=1",
        "https://www.catscollectiblestcg.com/products.json?limit=250&page=2",
    ]


def test_non_json_response_ends_fetch_cleanly(monkeypatch):
    """A non-JSON body (WAF interstitial, HTML error page) must not raise out
    of fetch(); it should log and stop, yielding whatever was already parsed."""
    scraper = CatsCollectibles(http=None)

    monkeypatch.setattr(scraper, "get", lambda url, **kwargs: "<html>not json</html>")

    products = list(scraper.fetch())
    assert products == []

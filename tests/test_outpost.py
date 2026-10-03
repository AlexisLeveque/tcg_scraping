"""Offline tests for the Outpost Brussels scraper.

Fixtures were captured from the Shopify ``products.json`` API:
  - fixtures/outpost_precommande_pokemon.json  (collections/precommande-pokemon)
  - fixtures/outpost_one_piece.json            (collections/one-piece-1)
  - fixtures/outpost_pokemon_catalog.json      (collections/pokemon, sample page)
  - fixtures/outpost_root_me3_etb.json         (the two ME3 ETBs, 2026-10-03)

The scraper now reads the root ``/products.json``; every endpoint serves the
same product shape, so the collection captures remain valid parse fixtures.

All tests call ``_parse_product()`` directly — no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.outpost import Outpost

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PRECOMMANDE_POKEMON = FIXTURES / "outpost_precommande_pokemon.json"
ONE_PIECE = FIXTURES / "outpost_one_piece.json"
POKEMON_CATALOG = FIXTURES / "outpost_pokemon_catalog.json"


def _load(fixture_path: Path) -> list:
    scraper = Outpost(http=None)  # _parse_product doesn't touch the network
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    results = []
    for p in data.get("products", []):
        parsed = scraper._parse_product(p)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_all_precommande_pokemon_products():
    products = _load(PRECOMMANDE_POKEMON)
    assert len(products) == 14


def test_parses_all_one_piece_products():
    products = _load(ONE_PIECE)
    # 67 in the fixture, one of which is an "Accessories"-typed acrylic case.
    assert len(products) == 66


def test_parses_all_pokemon_catalog_products():
    products = _load(POKEMON_CATALOG)
    assert len(products) == 15


def test_preorder_product_with_available_false_is_pending():
    """A Preorder-tagged item at `available: false` is announced but not yet
    orderable (shown "out of stock" on the site) → COMING_SOON, not PREORDER.

    This is what lets a PREORDER_OPEN event fire when it later flips to
    `available: true` (COMING_SOON → PREORDER); see scraper/diff.py."""
    products = _load(PRECOMMANDE_POKEMON)
    p = next(p for p in products if p.id == "15842936389966")
    assert p.name == "Pokémon - ME05 - Display Boosters Nuit Noire (36) - FR"
    assert p.url == (
        "https://outpostbrussels.be/products/"
        "pokemon-me05-display-boosters-nuit-noire-36-fr"
    )
    assert p.price == "204.99 €"
    assert p.availability == Availability.COMING_SOON
    assert p.release == "2026-07-17"
    assert p.category == "Pokemon"


def test_preorder_product_with_available_true_is_open():
    """Preorder tag + `available: true` = pre-order open (orderable now)."""
    products = _load(PRECOMMANDE_POKEMON)
    p = next(p for p in products if p.id == "15842803319118")
    assert p.name == "Pokémon - Mega Greninja ex Premium Collection Box - EN"
    assert p.price == "54.99 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "2026-07-03"


def test_one_piece_pending_preorder_product():
    """One Piece pre-orders live inside one-piece-1 itself (no dedicated
    collection); this one is announced but not yet orderable → COMING_SOON."""
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "10891331436878")
    assert p.name == "One Piece - OP-17 - The World's Strongest Warriors Booster Display (24) - EN"
    assert p.price == "99.99 €"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "One Piece"


def test_one_piece_in_stock_product():
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "10803479150926")
    assert p.availability == Availability.IN_STOCK
    assert p.price == "34.99 €"


def test_one_piece_out_of_stock_product():
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "10769811931470")
    assert p.name == "One Piece - ST-22 Starter Deck - Ace & Newgate - EN"
    assert p.price == "17.99 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_pokemon_catalog_has_no_preorders():
    """Pre-order items are absent from the `pokemon` catalogue until released."""
    products = _load(POKEMON_CATALOG)
    assert all(p.availability != Availability.PREORDER for p in products)


def test_image_url_extracted():
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "10769811931470")
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0274/7154/4387/files/"
        "OnePiece-st22-aCEnEWGATE-EN_747d2806-a217-40ec-9f47-1e08279cda59.jpg"
        "?v=1757061194"
    )


def test_product_with_no_id_returns_none():
    scraper = Outpost(http=None)
    bad = {
        "id": "",
        "title": "Ghost product",
        "handle": "ghost",
        "product_type": "Pokemon",
        "tags": [],
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_product_with_no_variants_returns_none():
    scraper = Outpost(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless product",
        "handle": "variantless",
        "product_type": "Pokemon",
        "tags": [],
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_fetch_reads_the_root_catalogue_paginated_and_deduped(monkeypatch):
    """The shop's `pokemon` collection stopped holding every Pokémon product
    (2026-10-03: the in-stock ME3 ETBs, 19 "30e Anniversaire" items), so the
    whole catalogue is read from the root /products.json instead. A full page
    is followed by the next; an id served twice (a page boundary shifting
    mid-read) is yielded once, last wins."""
    scraper = Outpost(http=None)
    me3 = json.loads((FIXTURES / "outpost_root_me3_etb.json").read_text(encoding="utf-8"))

    def row(i, available=False):
        return {
            "id": i, "title": f"Item {i}", "handle": f"item-{i}", "body_html": "",
            "product_type": "Magic", "tags": [],
            "variants": [{"price": "9.99", "available": available}], "images": [],
        }

    page1 = [row(i) for i in range(1, 251)]
    page2 = me3["products"] + [row(250, available=True)]
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url:
            return json.dumps({"products": page1})
        if "page=2" in url:
            return json.dumps({"products": page2})
        return json.dumps({"products": []})

    monkeypatch.setattr(scraper, "get", fake_get)
    products = list(scraper.fetch())

    assert [u.split("?")[0] for u in calls] == [f"{Outpost.base_url}/products.json"] * 2
    assert len(products) == 252
    dup = next(p for p in products if p.id == "250")
    assert dup.availability == Availability.IN_STOCK


def test_accessory_shelf_is_dropped():
    """The root catalogue serves accessories too; one named "Pokémon - …"
    would pass the keyword gate, so the "Accessories" type is dropped."""
    scraper = Outpost(http=None)
    raw = {
        "id": 333,
        "title": "Pokémon - Arkane Shield - Protection Acrylique ETB EU/US Anti UV",
        "handle": "arkane-etb", "body_html": "", "product_type": "Accessories",
        "tags": [], "variants": [{"price": "24.99", "available": True}], "images": [],
    }
    assert scraper._parse_product(raw) is None
    assert scraper._parse_product({**raw, "product_type": "Pokemon"}) is not None


def test_me3_etbs_from_the_root_catalogue_are_tracked():
    """The two in-stock ME3 ETBs the old collections never served are kept by
    the central gate (FR and EN alike)."""
    import config
    from scraper.filters import is_target

    products = _load(FIXTURES / "outpost_root_me3_etb.json")
    assert len(products) == 2
    for p in products:
        assert p.availability == Availability.IN_STOCK
        assert p.category == "Pokemon"
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_pending_preorder_opening_fires_preorder_open_event():
    """End-to-end guard: a pending pre-order (available:false → COMING_SOON)
    that opens (available:true → PREORDER) must emit a PREORDER_OPEN event, so
    the user is alerted the moment it becomes orderable."""
    from scraper.diff import diff_product
    from scraper.events import EventType

    scraper = Outpost(http=None)
    base = {
        "id": 222,
        "title": "Pokémon - ME05 - Booster Display (36) - FR",
        "handle": "me05-display",
        "body_html": "",
        "product_type": "Pokemon",
        "tags": ["Preorder", "pokemon"],
        "images": [],
    }
    pending = scraper._parse_product({**base, "variants": [{"price": "204.99", "available": False}]})
    opened = scraper._parse_product({**base, "variants": [{"price": "204.99", "available": True}]})
    assert pending.availability == Availability.COMING_SOON
    assert opened.availability == Availability.PREORDER

    # No event while it stays pending (COMING_SOON → COMING_SOON is silent).
    assert diff_product(pending.snapshot(), pending) == []
    # The open transition fires exactly PREORDER_OPEN.
    events = diff_product(pending.snapshot(), opened)
    assert [e.type for e in events] == [EventType.PREORDER_OPEN]

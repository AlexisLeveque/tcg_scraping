"""Offline tests for the DeriveGeek scraper.

Fixtures were captured from the Shopify ``products.json`` API:
  - fixtures/derivegeek_pokemon.json     (collections/pokemon, 73 items)
  - fixtures/derivegeek_one_piece.json   (collections/one-piece, 35 items)
  - fixtures/derivegeek_products.json    (full catalogue, 145 items)

All tests call ``_parse_product()`` / ``_classify()`` directly — no network
access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.derivegeek import DeriveGeek, _classify

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "derivegeek_pokemon.json"
ONE_PIECE = FIXTURES / "derivegeek_one_piece.json"
PRODUCTS = FIXTURES / "derivegeek_products.json"


def _load_raw(fixture_path: Path) -> list[dict]:
    return json.loads(fixture_path.read_text(encoding="utf-8")).get("products", [])


def _parse_all(fixture_path: Path, forced_category: str) -> list:
    scraper = DeriveGeek(http=None)  # _parse_product doesn't touch the network
    results = []
    for p in _load_raw(fixture_path):
        parsed = scraper._parse_product(p, forced_category=forced_category)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_all_pokemon_collection_products():
    products = _parse_all(POKEMON, "Pokémon")
    assert len(products) == 73
    assert all(p.category == "Pokémon" for p in products)


def test_parses_all_one_piece_collection_products():
    products = _parse_all(ONE_PIECE, "One Piece")
    assert len(products) == 35
    assert all(p.category == "One Piece" for p in products)


def test_parses_all_full_catalogue_products():
    products = _parse_all(PRODUCTS, "")
    assert len(products) == 145


def test_fetch_merges_three_listings_by_id(monkeypatch):
    """End-to-end fetch(): collections are authoritative, the full catalogue
    only gap-fills ids not already seen, and duplicate ids across listings
    collapse to a single Product."""
    scraper = DeriveGeek(http=None)

    pokemon_raw = _load_raw(POKEMON)
    one_piece_raw = _load_raw(ONE_PIECE)
    products_raw = _load_raw(PRODUCTS)

    payloads = {
        "collections/pokemon": pokemon_raw,
        "collections/one-piece": one_piece_raw,
    }

    def fake_get(url, **kwargs):
        if "page=2" in url:
            return json.dumps({"products": []})
        for handle, products in payloads.items():
            if handle in url:
                return json.dumps({"products": products})
        return json.dumps({"products": products_raw})

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())
    by_id = {p.id for p in products}

    # No duplicate ids: every product id in the merged output is unique.
    assert len(by_id) == len(products)

    # Every id present in either collection ends up tracked, with the
    # authoritative category from that collection (not overwritten by the
    # full-catalogue gap-fill pass).
    pokemon_ids = {str(p["id"]) for p in pokemon_raw}
    one_piece_ids = {str(p["id"]) for p in one_piece_raw}
    by_pid = {p.id: p for p in products}
    for pid in pokemon_ids:
        assert by_pid[pid].category == "Pokémon"
    for pid in one_piece_ids:
        assert by_pid[pid].category == "One Piece"

    # Full-catalogue-only ids (gap-fill) are present too.
    full_ids = {str(p["id"]) for p in products_raw}
    gap_fill_ids = full_ids - pokemon_ids - one_piece_ids
    assert gap_fill_ids <= by_pid.keys()


def test_json_decode_error_yields_nothing_from_that_listing(monkeypatch, caplog):
    """Gotcha #1: the store intermittently returns a non-JSON HTTP 200 error
    page. This must be handled defensively — log a warning, yield nothing
    from that listing, never raise."""
    scraper = DeriveGeek(http=None)

    def fake_get(url, **kwargs):
        return "<html>Something went wrong</html>"

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert products == []
    assert "Non-JSON response" in caplog.text


def test_preorder_open_vs_coming_soon_pair():
    """The textbook pending-vs-open pair from the spec: same product family,
    same announced release date, differing only by `available`."""
    products = _parse_all(PRODUCTS, "")
    by_id = {p.id: p for p in products}

    open_preorder = by_id["16097137492303"]
    assert open_preorder.name == "Bundle 6 boosters - ME05 Nuit Noire - FR"
    assert open_preorder.price == "39.90 €"
    assert open_preorder.availability == Availability.PREORDER
    assert open_preorder.release == "17/07/2026"

    pending = by_id["16097071137103"]
    assert pending.name == "Coffret Dresseur d'Elite - ME05 Nuit Noire - ETB-FR"
    assert pending.price == "64.90 €"
    assert pending.availability == Availability.COMING_SOON
    assert pending.release == "17/07/2026"


def test_in_stock_product():
    products = _parse_all(PRODUCTS, "")
    p = next(p for p in products if p.id == "16196640244047")
    assert p.name == "One Piece Display - OP13 Carrying on his will - US"
    assert p.price == "360.00 €"
    assert p.availability == Availability.IN_STOCK


def test_out_of_stock_product():
    products = _parse_all(PRODUCTS, "")
    p = next(p for p in products if p.id == "16094294540623")
    assert p.name == "Display OP15-EB04 - EN"
    assert p.price == "144.90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_image_url_extracted():
    products = _parse_all(PRODUCTS, "")
    p = next(p for p in products if p.id == "16097137492303")
    assert p.image_url is not None
    assert p.image_url.startswith("https://cdn.shopify.com/")


def test_product_with_no_id_returns_none():
    scraper = DeriveGeek(http=None)
    bad = {
        "id": "",
        "title": "Ghost product",
        "handle": "ghost",
        "body_html": "",
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad, forced_category="Pokémon") is None


def test_product_with_no_variants_returns_none():
    scraper = DeriveGeek(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless product",
        "handle": "variantless",
        "body_html": "",
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad, forced_category="Pokémon") is None


def test_product_with_no_handle_returns_none():
    """No handle -> no working product URL, so skip rather than emit an item
    that links to a dead /products/ page."""
    scraper = DeriveGeek(http=None)
    bad = {
        "id": 12345,
        "title": "Handleless product",
        "handle": "",
        "body_html": "",
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad, forced_category="Pokémon") is None


def test_product_with_malformed_image_does_not_crash():
    """An image entry missing "src" must not raise — image_url falls back to
    None (only json decode errors are caught in fetch(), so a KeyError here
    would kill the whole site for the run)."""
    scraper = DeriveGeek(http=None)
    p = {
        "id": 12345,
        "title": "Imageless product",
        "handle": "imageless",
        "body_html": "",
        "variants": [{"price": "9.99", "available": True}],
        "images": [{}],
    }
    product = scraper._parse_product(p, forced_category="Pokémon")
    assert product is not None
    assert product.image_url is None


# --- classifier -------------------------------------------------------------


def test_classifier_pokemon_expansion_code_no_literal_pokemon_word():
    assert _classify("Display ME05 - Nuit Noire - FR") == "Pokémon"


def test_classifier_pokemon_etb_word():
    assert _classify("Coffret Dresseur d'Elite - ME05 Nuit Noire - ETB-FR") == "Pokémon"


def test_classifier_one_piece_set_code():
    assert _classify("Display OP15-EB04 - EN") == "One Piece"


def test_classifier_eb_fallback_collision_resolved_as_pokemon():
    """EB<digits> is ambiguous — used for One Piece Extra Booster codes, but
    also once for a Pokémon item with its own internal numbering. Pokémon
    checks (ETB/Dresseur d'Elite) run first, so this resolves correctly."""
    title = "Coffret Dresseur D'Elite V2 - ETB Evolution Céleste - EB07 - FR"
    assert _classify(title) == "Pokémon"


def test_classifier_accented_dresseur_delite_is_pokemon():
    """Regression: the standard French accented spelling "Dresseur d'Élite"
    must classify as Pokémon. Matching the raw title would miss it (IGNORECASE
    folds case but not accents) and let the "EB<digits>" One Piece fallback
    mislabel it — the patterns run against the accent-stripped title instead."""
    assert _classify("Coffret Dresseur d'Élite - EB07 - FR") == "Pokémon"
    # ... and without any other game signal, still Pokémon (not dropped).
    assert _classify("Coffret Dresseur d'Élite - FR") == "Pokémon"


def test_classifier_ambiguous_title_left_unclassified():
    """No game signal at all -> safe default of "" (silently dropped by the
    central engine filter)."""
    assert _classify("Pack Display+") == ""


def test_classifier_unrelated_game_left_unclassified():
    """Titles for other games (no Pokémon/One Piece signal) must not be
    misclassified."""
    assert _classify("Display Lorcana chapitre 5") == ""
    assert _classify("Coffret Naruto Mythos FR") == ""

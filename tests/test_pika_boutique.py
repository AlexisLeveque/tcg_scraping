"""Offline tests for the Pika-boutique scraper.

Fixture (fixtures/pika_boutique.json) is a curated 11-product subset of the
real 414-product catalogue, hand-picked to cover every classification /
availability branch documented in specs/pika_boutique.md. All tests parse it
directly via ``_parse_product()`` — no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

import config
from scraper.filters import detect_game, is_target
from scraper.models import Availability, Game
from sites.pika_boutique import PikaBoutique

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "pika_boutique.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all():
    scraper = PikaBoutique(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in _load_raw()
        if (p := scraper._parse_product(raw)) is not None
    ]


def test_parses_all_products():
    """9 of the fixture's 11 products: the 2 single cards are skipped."""
    assert len(_parse_all()) == 9


def test_no_duplicate_ids():
    ids = {p.id for p in _parse_all()}
    assert len(ids) == 9


def test_in_stock_pokemon_booster():
    p = next(p for p in _parse_all() if p.id == "12104571650312")
    assert p.name == "Booster Nuit Noire - ME05"
    assert p.url == "https://pika-boutique.fr/products/booster-nuit-noire-me05"
    assert p.price == "6.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0683/2711/2968/files/"
        "pikaboutique-ME05-nuit-noire-booster.png?v=1784027033"
    )


def test_out_of_stock_pokemon_booster():
    p = next(p for p in _parse_all() if p.id == "12104531411208")
    assert p.name == "Booster Héros Transcendants - ME02.5"
    assert p.price == "9.90 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon"


def test_single_cards_are_not_yielded():
    """Single cards outnumber sealed product ~4.5:1 on this site (326 vs 73),
    so they are skipped outright rather than burying the sealed pre-order
    alerts this project exists for."""
    ids = {p.id for p in _parse_all()}
    assert "10198237315336" not in ids  # "181 - PSA9 DRACO - Carte gradée -"
    assert "12025048269064" not in ids  # "Carte unité ME04 - Ultra Rare"


def test_single_named_pokemon_is_still_skipped():
    """Category alone can't exclude these: ~4 singles are titled "POKEMON EB07
    - Carte unité ULTRA RARE", and the central filter matches on name too, so
    they'd be tracked whatever the category said."""
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 4,
        "title": "POKEMON EB07 - Carte unité ULTRA RARE",
        "handle": "pokemon-eb07-ultra-rare",
        "tags": [],
        "variants": [{"available": True, "price": "5.00"}],
        "images": [],
    }
    assert scraper._parse_product(raw) is None


def test_accessoire_tagged_item_is_excluded():
    p = next(p for p in _parse_all() if p.id == "12038636667144")
    assert p.name == "Lot de 100 protèges-cartes"
    assert p.category != "Pokémon"
    assert p.category == "accessoire"


def test_yugi_tagged_item_is_excluded():
    p = next(p for p in _parse_all() if p.id == "12021528822024")
    assert p.category != "Pokémon"
    assert p.category == "YUGI"
    assert p.availability == Availability.OUT_OF_STOCK


def test_naruto_tagged_item_is_excluded():
    p = next(p for p in _parse_all() if p.id == "12055982866696")
    assert p.category != "Pokémon"
    assert p.category == "naruto"


def test_riftbound_precommande_open_maps_to_preorder_and_is_excluded():
    """[PRECOMMANDE] + available:true -> PREORDER, but this is a Riftbound
    item (tag "Riftbound"), so category must NOT be Pokémon."""
    p = next(p for p in _parse_all() if p.id == "12046326333704")
    assert p.name == "[PRECOMMANDE] Display Riftbound Esprit"
    assert p.category == "Riftbound"
    assert p.availability == Availability.PREORDER


def test_multi_variant_product_uses_variants_zero():
    """Product 12038636667144 has 2 variants (x1 available, x5 not); the
    scraper must use variants[0] for price/availability, not enumerate both."""
    p = next(p for p in _parse_all() if p.id == "12038636667144")
    assert p.price == "1.49 €"
    assert p.availability == Availability.IN_STOCK


def test_category_makes_pokemon_products_pass_the_central_filter():
    """The load-bearing check: titles like 'Booster Nuit Noire - ME05' carry
    no literal 'pokemon' text, so only the injected category makes
    is_target()/detect_game() correctly classify these as Pokémon."""
    pokemon_ids = {
        "12104571650312",  # Booster Nuit Noire - ME05
        "12104531411208",  # Booster Héros Transcendants - ME02.5
        "8457985655048",   # Display SV5a Crimson Haze
        "12004141334792",  # Display Nuit Noire - ME05
        "10219902861576",  # ETB Evolution Prismatique
    }
    for p in _parse_all():
        if p.id in pokemon_ids:
            assert is_target(p, ["one piece", "pokemon"], []), p.name
            assert (
                detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS)
                == Game.POKEMON
            ), p.name

    excluded_ids = {
        "12038636667144",  # accessoire
        "12021528822024",  # YUGI
        "12055982866696",  # naruto
        "12046326333704",  # Riftbound
    }
    for p in _parse_all():
        if p.id in excluded_ids:
            assert not is_target(p, ["one piece", "pokemon"], []), p.name


def test_product_without_id_is_skipped():
    scraper = PikaBoutique(http=None)
    assert scraper._parse_product({"title": "No id", "variants": [{"available": True}]}) is None


def test_product_without_variants_is_skipped():
    scraper = PikaBoutique(http=None)
    assert scraper._parse_product(
        {"id": 1, "title": "No variants", "handle": "h", "variants": []}
    ) is None


def test_product_without_handle_is_skipped():
    """No handle -> no working /products/ URL, so skip rather than emit an
    alert linking to a dead page."""
    scraper = PikaBoutique(http=None)
    raw = {"id": 1, "title": "No handle", "variants": [{"available": True, "price": "1.00"}]}
    assert scraper._parse_product(raw) is None
    assert scraper._parse_product({**raw, "handle": None}) is None


def test_exclude_tag_wins_even_when_not_first():
    """The excluded category must be the tag that actually matched: returning
    tags[0] blindly would leak a "pokemon"-containing tag past the filter."""
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 2,
        "title": "Lot de 50 protège-cartes",
        "handle": "sleeves",
        "tags": ["pokemon-sleeves", "accessoire"],
        "variants": [{"available": True, "price": "1.00"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.category == "accessoire"
    assert "pokemon" not in p.category.lower()
    assert not is_target(p, ["one piece", "pokemon"], [])


def test_product_type_is_appended_to_category():
    """21 of the 28 products with a product_type name a type absent from the
    title, and deals/deal_alert match on name + category."""
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 3,
        "title": "Duopack Rafflesia",
        "handle": "duopack-rafflesia",
        "product_type": "Coffrets",
        "tags": [],
        "variants": [{"available": True, "price": "24.90"}],
        "images": [],
    }
    assert scraper._parse_product(raw).category == "Pokémon Coffrets"


def test_pending_preorder_maps_to_coming_soon():
    """No live Pokémon example exists on this site (both real Riftbound
    [PRECOMMANDE] items are already available:true) — this exercises the
    documented, forward-looking COMING_SOON branch directly."""
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 999,
        "title": "[PRECOMMANDE] Display Pokémon Test",
        "handle": "precommande-test",
        "body_html": "",
        "tags": [],
        "variants": [{"available": False, "price": "89.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon"


def test_release_regex_extracts_date_from_body_html():
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 1000,
        "title": "[PRECOMMANDE] Display Riftbound Test",
        "handle": "riftbound-test",
        "body_html": "<p>Sortie officielle : 24 juillet 2026</p>",
        "tags": ["Riftbound"],
        "variants": [{"available": True, "price": "119.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.release == "24 juillet 2026"


def test_release_regex_does_not_false_positive_on_sortie_de_display():
    scraper = PikaBoutique(http=None)
    raw = {
        "id": 1001,
        "title": "Booster Test",
        "handle": "booster-test",
        "body_html": "<p>100% des boosters sont sortie de display.</p>",
        "tags": [],
        "variants": [{"available": True, "price": "6.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.release is None


def test_fetch_paginates_and_stops_on_short_page(monkeypatch):
    scraper = PikaBoutique(http=None)
    calls: list[str] = []
    page1 = {"products": [{"id": i, "title": f"P{i}", "handle": f"p{i}",
                            "tags": [], "variants": [{"available": True, "price": "1.00"}],
                            "images": []} for i in range(1, 251)]}
    page2 = {"products": [{"id": 251, "title": "P251", "handle": "p251",
                            "tags": [], "variants": [{"available": True, "price": "1.00"}],
                            "images": []}]}

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url:
            return json.dumps(page1)
        return json.dumps(page2)

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    assert len(calls) == 2
    assert len(products) == 251
    assert all("limit=250" in u for u in calls)


def _full_page(start: int) -> dict:
    return {"products": [
        {"id": i, "title": f"P{i}", "handle": f"p{i}", "tags": [],
         "variants": [{"available": True, "price": "1.00"}], "images": []}
        for i in range(start, start + 250)
    ]}


def test_fetch_stops_at_page_cap_and_warns(monkeypatch, caplog):
    """A catalogue that outgrows MAX_PAGES must say so — silently truncating
    would drop products out of tracking with nothing in the log."""
    scraper = PikaBoutique(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return json.dumps(_full_page(len(calls) * 1000))

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert len(calls) == 5  # MAX_PAGES
    assert len(products) == 1250
    assert "page cap" in caplog.text


def test_fetch_survives_non_json_page(monkeypatch, caplog):
    """The runner materialises fetch() with list(), so raising on a bad page
    would discard the products already yielded from the good ones."""
    scraper = PikaBoutique(http=None)

    def fake_get(url, **kwargs):
        if "page=1" in url:
            return json.dumps(_full_page(1))
        return "<html>Just a moment...</html>"  # Cloudflare interstitial, HTTP 200

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert len(products) == 250  # page 1 survived
    assert "non-JSON" in caplog.text

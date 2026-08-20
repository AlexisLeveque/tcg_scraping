import json
from datetime import date
from pathlib import Path

from scraper.models import Availability, Game
from sites.boostrclub import BoostrClub

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURE_DIR / "boostrclub_pokemon.json"
ONE_PIECE_FIXTURE = FIXTURE_DIR / "boostrclub_one_piece.json"


def _parse(fixture: Path, game: Game):
    scraper = BoostrClub(http=None)  # _parse_item doesn't touch the network
    data = json.loads(fixture.read_text())
    return [
        p
        for item in data["products"]
        if (p := scraper._parse_item(item, game)) is not None
    ]


def _parse_pokemon():
    return _parse(POKEMON_FIXTURE, Game.POKEMON)


def _parse_one_piece():
    return _parse(ONE_PIECE_FIXTURE, Game.ONE_PIECE)


def test_parses_all_pokemon_products():
    products = _parse_pokemon()
    assert len(products) == 45


def test_parses_all_one_piece_products():
    products = _parse_one_piece()
    assert len(products) == 12


def test_not_available_past_release_is_out_of_stock():
    """available=False + past release -> OUT_OF_STOCK."""
    p = next(p for p in _parse_pokemon() if p.id == "10493911335251")
    assert p.name == "Pokémon - Bundle ME2.5 - Héros Transcendants [FR]"
    assert p.url == (
        "https://www.boostrclub.com/products/pokemon-bundle-me2-5-heros-transcendants"
    )
    assert p.price == "49.90 €"
    assert p.release == "24 avril 2026"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Bundle"
    assert p.game == Game.POKEMON


def test_preorder_available_future_release():
    """available=True + future release -> PREORDER (the COMING_SOON -> PREORDER flip).

    Synthetic item: a fixture product's release date eventually falls into the
    past, which would flip this branch to IN_STOCK and break CI on a date.
    """
    scraper = BoostrClub(http=None)
    item = {
        "id": 456,
        "title": "Pokémon - Test PREORDER [FR]",
        "handle": "pokemon-test-preorder",
        "variants": [{"price": "19.90", "available": True}],
        "body_html": "Sortie : 1 janvier 2099",
        "images": [],
        "product_type": "Coffret",
    }
    p = scraper._parse_item(item, Game.POKEMON)
    assert p.price == "19.90 €"
    assert p.release == "1 janvier 2099"
    assert p.availability == Availability.PREORDER


def test_fixture_product_fields():
    """Field mapping on a real fixture item (no date-dependent assertion)."""
    p = next(p for p in _parse_pokemon() if p.id == "10649375768915")
    assert "Coffret Badges Evolitions CSV9.5C" in p.name
    assert p.price == "19.90 €"
    assert p.release == "31 juillet 2026"


def test_coming_soon_not_available_future_release():
    """available=False + future release -> COMING_SOON (never PREORDER)."""
    scraper = BoostrClub(http=None)
    item = {
        "id": 123,
        "title": "Pokémon - Test COMING_SOON [FR]",
        "handle": "pokemon-test-coming-soon",
        "variants": [{"price": "10.00", "available": False}],
        "body_html": "Sortie : 1 janvier 2099",
        "images": [],
        "product_type": "Coffret",
    }
    p = scraper._parse_item(item, Game.POKEMON)
    assert p.availability == Availability.COMING_SOON
    assert p.release == "1 janvier 2099"


def test_multi_variant_uses_cheapest_buyable():
    """A dearer variant listed first must not set the price nor hide availability."""
    scraper = BoostrClub(http=None)
    item = {
        "id": 789,
        "title": "Pokémon - Test multi-variant [FR]",
        "handle": "pokemon-test-multi",
        "variants": [
            {"price": "199.00", "available": False},  # Shrink, sold out
            {"price": "29.90", "available": True},
            {"price": "39.90", "available": True},
        ],
        "body_html": "",
        "images": [],
    }
    p = scraper._parse_item(item, Game.POKEMON)
    assert p.price == "29.90 €"
    assert p.availability == Availability.IN_STOCK


def test_zero_price_reads_as_no_price_yet():
    """A Shopify "0.00" placeholder is "no price set yet", not a 0 € product.

    This is the project-wide rule (scraper.shopify.cheapest_orderable_price and
    parse_common_fields, scraper.deals.parse_price): "0.00 €" reads as a real
    price to diff._has_price but not to deals.parse_price, so carrying it fires
    a PRICE_APPEARED on the run the placeholder shows up and then a bogus
    "drop" when the real price lands. Reporting None instead means the single
    PRICE_APPEARED fires when the price actually appears, which is the event
    the reader wants. No live product on this store carries one — the case is
    synthetic, and this pins the shared behaviour.
    """
    scraper = BoostrClub(http=None)
    item = {
        "id": 790,
        "title": "Pokémon - Test gratuit [FR]",
        "handle": "pokemon-test-gratuit",
        "variants": [{"price": "0.00", "available": True}],
        "body_html": "",
        "images": [],
    }
    assert scraper._parse_item(item, Game.POKEMON).price is None


def test_release_day_sellout_is_out_of_stock():
    """available=False + release date == today -> OUT_OF_STOCK, not COMING_SOON."""
    scraper = BoostrClub(http=None)
    today = date.today()
    months = {v: k for k, v in (
        ("janvier", 1), ("février", 2), ("mars", 3), ("avril", 4), ("mai", 5),
        ("juin", 6), ("juillet", 7), ("août", 8), ("septembre", 9),
        ("octobre", 10), ("novembre", 11), ("décembre", 12),
    )}
    item = {
        "id": 791,
        "title": "Pokémon - Test jour de sortie [FR]",
        "handle": "pokemon-test-jour-sortie",
        "variants": [{"price": "10.00", "available": False}],
        "body_html": f"Sortie : {today.day} {months[today.month]} {today.year}",
        "images": [],
    }
    assert scraper._parse_item(item, Game.POKEMON).availability == Availability.OUT_OF_STOCK


def test_malformed_image_entry_does_not_raise():
    scraper = BoostrClub(http=None)
    item = {
        "id": 792,
        "title": "Pokémon - Test image [FR]",
        "handle": "pokemon-test-image",
        "variants": [{"price": "10.00", "available": True}],
        "body_html": "",
        "images": [{}],
    }
    assert scraper._parse_item(item, Game.POKEMON).image_url is None


def test_image_url_present():
    p = next(p for p in _parse_pokemon() if p.id == "10493911335251")
    assert p.image_url is not None
    assert p.image_url.startswith("https://cdn.shopify.com/")

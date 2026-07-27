import json
from pathlib import Path

from scraper.models import Availability, Game
from sites.parkage import Parkage

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES / "parkage_pokemon.json"
ONE_PIECE_FIXTURE = FIXTURES / "parkage_one_piece.json"


def _parse_fixture(path: Path, game: Game):
    scraper = Parkage(http=None)  # _parse_item doesn't touch the network
    data = json.loads(path.read_text())
    return [
        p
        for item in data["data"]["list"]
        if (p := scraper._parse_item(item, game)) is not None
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    assert len(products) == 100
    assert all(p.game == Game.POKEMON for p in products)


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    assert len(products) == 100
    assert all(p.game == Game.ONE_PIECE for p in products)


def test_in_stock_product_fields():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "1131855")
    assert p.name.startswith("Coffret Pokémon Bundle Booster")
    assert p.price == "39.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.url.startswith("https://www.parkage.com/fr/1131855-")


def test_out_of_stock_product():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "1135244")
    assert p.price == "95.00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_coming_soon_product_with_real_price_not_orderable():
    """isPreorder=True, canSelling=False must map to COMING_SOON, never PREORDER,
    even though a real (non-zero) price is present."""
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1120116")
    assert "IB-08" in p.name
    assert p.price == "39.90 €"
    assert p.availability == Availability.COMING_SOON


def test_preorder_product_open_for_sale():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116914")
    assert "ST-36" in p.name
    assert p.price == "19.00 €"
    assert p.availability == Availability.PREORDER


def test_image_url_built_from_embedded_subdomain():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116914")
    assert p.image_url == (
        "https://embedded.parkage.com/files/img/"
        "products/autres_tcg/one_piece/deck/opbd003_box3dbis6_20260708.png"
    )


def test_zero_price_maps_to_none():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116908")
    assert p.price is None

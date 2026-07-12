import json
from pathlib import Path

from scraper.models import Availability
from sites.vegastore import RELEASE_RE, VegaStore

POKEMON_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "vegastore_pokemon.json"
ONE_PIECE_FIXTURE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "vegastore_one_piece.json"
)


def _parse_fixture(path: Path):
    scraper = VegaStore(http=None)  # _parse_product doesn't touch the network
    data = json.loads(path.read_text())
    return [
        product
        for p in data["products"]
        if (product := scraper._parse_product(p)) is not None
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE)
    assert len(products) == 33


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE)
    assert len(products) == 4


def test_available_in_stock_product():
    p = next(p for p in _parse_fixture(POKEMON_FIXTURE) if p.id == "15151262105948")
    assert p.name == "Booster cs2bC Vivid Portrayals - Chinois"
    assert p.url == "https://www.vegastore.fr/products/booster-cs2bc-vivid-portrayals-chinois"
    assert p.price == "3.00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"


def test_unavailable_out_of_stock_product():
    p = next(p for p in _parse_fixture(ONE_PIECE_FIXTURE) if p.id == "14918608683356")
    assert p.name == "Display One piece OP-10 - boite de 24 boosters - Français"
    assert p.url == "https://www.vegastore.fr/products/one-piece-op10-booster-fr"
    assert p.price == "129.99 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "One piece"


def test_one_piece_available_item_still_in_stock():
    p = next(p for p in _parse_fixture(ONE_PIECE_FIXTURE) if p.id == "15158082666844")
    assert p.availability == Availability.IN_STOCK
    assert p.price == "11.99 €"


def test_release_regex_does_not_false_positive_on_sortie_de_display():
    # "Chinois sortie de display" means "pulled from a display box", not a
    # release date — the regex requires a date group (day + month/slash date)
    # to follow, so it must NOT match here.
    p = next(p for p in _parse_fixture(POKEMON_FIXTURE) if p.id == "15051881709916")
    assert p.release is None
    assert p.availability == Availability.IN_STOCK


def test_release_re_rejects_sortie_de_display_directly():
    assert RELEASE_RE.search("Chinois sortie de display") is None
    assert RELEASE_RE.search("Sortie le 13 Novembre") is not None
    assert RELEASE_RE.search("Disponible le 24/04/2026") is not None

import json
from pathlib import Path

from scraper.models import Availability
from sites.fuji_store import FujiStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _load(name):
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    scraper = FujiStore(http=None)  # _parse_product doesn't touch the network
    return [p for p in (scraper._parse_product(item) for item in data) if p is not None]


def test_parses_pokemon_fixture():
    products = _load("fuji_store_pokemon.json")
    assert len(products) == 1
    p = products[0]
    assert p.id == "98358"
    assert p.name == "TRIPACK NUIT NOIRE – ME05 – FRANCAIS 2026 POKEMON"
    assert p.url == (
        "https://fuji-store.fr/produit/tripack-nuit-noire-me05-francais-2026-pokemon/"
    )
    assert p.price == "21.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"


def test_parses_one_piece_fixture():
    products = _load("fuji_store_one_piece.json")
    assert len(products) == 100
    ids = {p.id for p in products}
    assert len(ids) == 100


def test_coming_soon_no_price():
    products = _load("fuji_store_preorder_sample.json")
    p = next(p for p in products if p.id == "97862")
    assert p.name == (
        "DISPLAY SHINOBI SHIREN 1ST ED – SET 2 – FRANCAIS 2026 NARUTO MYTHOS "
        "BIENTOT EN PRECOMMANDE"
    )
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_in_stock_with_past_release_date_and_stale_precommande_tag():
    """Sample 97858: priced, in stock, past release date -> IN_STOCK despite the
    stale 'precommande' tag left on the product from before its release."""
    products = _load("fuji_store_preorder_sample.json")
    p = next(p for p in products if p.id == "97858")
    assert p.price == "24.90 €"
    assert p.release is not None
    assert p.availability == Availability.IN_STOCK


def test_release_keeps_only_a_real_date_not_marketing_prose():
    """"sortie" appears in free prose ("sortie avec seulement tres peu de
    displays..."), which must not be surfaced as a release date."""
    assert FujiStore._extract_release("Sortie le 5 septembre 2025 en boutique") == (
        "5 septembre 2025"
    )
    assert (
        FujiStore._extract_release(
            "sortie avec seulement tres peu de displays par boutique"
        )
        is None
    )


def test_coming_soon_no_price_second_sample():
    products = _load("fuji_store_preorder_sample.json")
    p = next(p for p in products if p.id == "97856")
    assert p.price is None
    assert p.availability == Availability.COMING_SOON

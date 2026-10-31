import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.fuji_store import FujiStore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _load(name, game=Game.POKEMON):
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    scraper = FujiStore(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for p in (scraper._parse_product(item, game) for item in data)
        if p is not None
    ]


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
    assert p.game == Game.POKEMON


def test_parses_one_piece_fixture():
    products = _load("fuji_store_one_piece.json", game=Game.ONE_PIECE)
    assert len(products) == 100
    ids = {p.id for p in products}
    assert len(ids) == 100
    # Every product is stamped with the category's game, not name-detected.
    assert all(p.game == Game.ONE_PIECE for p in products)


def test_price_suffix_is_html_unescaped():
    # WooCommerce commonly formats the suffix as "&nbsp;€"; it must not leak
    # the raw entity into the price string.
    assert FujiStore._format_price(
        "2190", {"currency_minor_unit": 2, "currency_suffix": "&nbsp;€"}
    ) == "21.90 €"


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


def _scraper_answering(body):
    scraper = FujiStore(http=None)
    scraper.urls = []

    def get(url):
        scraper.urls.append(url)
        return body

    scraper.get = get
    return scraper


def test_fetches_through_rest_route_not_the_refused_path():
    scraper = _scraper_answering("[" + json.dumps({"id": 1}) + "]")
    list(scraper._scrape_category(16, Game.POKEMON))
    url = scraper.urls[0]
    assert url.startswith("https://fuji-store.fr/?rest_route=/wc/store/v1/products&")
    assert "/wp-json/" not in url
    assert url.count("?") == 1
    assert "category=16&orderby=id&order=asc&per_page=100&page=1" in url


def test_homepage_served_instead_of_json_raises():
    scraper = _scraper_answering("<!DOCTYPE html><html></html>")
    with pytest.raises(ValueError):
        list(scraper._scrape_category(16, Game.POKEMON))


def test_coming_soon_no_price_second_sample():
    products = _load("fuji_store_preorder_sample.json")
    p = next(p for p in products if p.id == "97856")
    assert p.price is None
    assert p.availability == Availability.COMING_SOON

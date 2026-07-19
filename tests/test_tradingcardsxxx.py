import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

import scraper.dates_fr as dates_fr
from scraper.models import Availability
from sites.tradingcardsxxx import TradingCardsXxx

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "tradingcardsxxx_pokemon.json"
ONE_PIECE = FIXTURES / "tradingcardsxxx_one_piece.json"

# The fixtures were captured on this date (2026-07-19, per
# specs/tradingcardsxxx.md); freeze "today" so the future/past release
# comparison stays deterministic in CI.
FROZEN_TODAY = date(2026, 7, 19)


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: FROZEN_TODAY)


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text())["products"]


def _parse(products: list[dict], game_label: str):
    scraper = TradingCardsXxx(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in products
        if (p := scraper._parse_product(raw, game_label)) is not None
    ]


def _pokemon_products():
    return _parse(_load(POKEMON), "Pokémon")


def _one_piece_products():
    return _parse(_load(ONE_PIECE), "One Piece")


def test_pokemon_fixture_parses_all_products():
    assert len(_pokemon_products()) == 119


def test_one_piece_fixture_parses_all_products():
    assert len(_one_piece_products()) == 45


def test_pokemon_in_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "15669608317276")
    assert p.name == "Pokémon - [Master Pack] Méga Évolution ME05 : Nuit Noire"
    assert (
        p.url
        == "https://tradingcardsxxx.fr/products/pokemon-master-pack-mega-evolution-me05-nuit-noire"
    )
    assert p.price == "349.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Master Packs"
    assert p.release == "17/07/2026"  # past relative to FROZEN_TODAY


def test_pokemon_out_of_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "15489594622300")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.release == "20/03/2026"
    assert p.category == "Pokémon Coffrets"
    assert p.price == "49.90 €"


def test_one_piece_live_preorder_example():
    """The one confirmed-live PREORDER example from recon (spec 'Field mapping'
    sample): future release date + available:true."""
    p = next(p for p in _one_piece_products() if p.id == "15612158247260")
    assert p.name == "One Piece - Deck de Démarrage EX ST30 : Luffy et Ace"
    assert p.price == "29.90 €"
    assert p.release == "12/09/2026"
    assert p.availability == Availability.PREORDER
    assert p.category == "One Piece Decks"
    assert (
        p.url
        == "https://tradingcardsxxx.fr/products/one-piece-deck-de-demarrage-ex-st30-luffy-et-ace"
    )


def test_category_carries_both_game_label_and_product_type():
    pokemon = _pokemon_products()
    assert any(p.category == "Pokémon Master Packs" for p in pokemon)
    one_piece = _one_piece_products()
    assert any(p.category == "One Piece Decks" for p in one_piece)


def test_availability_counts_across_both_collections():
    counts = Counter(
        p.availability for p in _pokemon_products() + _one_piece_products()
    )
    assert counts[Availability.IN_STOCK] == 117
    assert counts[Availability.OUT_OF_STOCK] == 46
    assert counts[Availability.PREORDER] == 1
    assert counts[Availability.COMING_SOON] == 0


def test_coming_soon_and_preorder_branches_are_reachable():
    """COMING_SOON is unexercised by live data (spec gotcha #3); prove the
    mechanism works for the next real one this store lists."""
    scraper = TradingCardsXxx(http=None)

    pending = {
        "id": 1,
        "title": "Pokémon - Future Set",
        "handle": "future-set",
        "body_html": "<li>Date de sortie : 01/01/2099</li>",
        "variants": [{"price": "39.90", "available": False}],
    }
    p = scraper._parse_product(pending, "Pokémon")
    assert p.availability == Availability.COMING_SOON

    open_preorder = {**pending, "id": 2, "handle": "future-set-open"}
    open_preorder["variants"] = [{"price": "39.90", "available": True}]
    p2 = scraper._parse_product(open_preorder, "Pokémon")
    assert p2.availability == Availability.PREORDER


def test_product_without_id_is_skipped():
    scraper = TradingCardsXxx(http=None)
    raw = {"title": "No id", "handle": "no-id", "variants": [{"price": "1.00"}]}
    assert scraper._parse_product(raw, "Pokémon") is None


def test_product_without_variants_is_skipped():
    scraper = TradingCardsXxx(http=None)
    raw = {"id": 99, "title": "No variants", "handle": "no-variants", "variants": []}
    assert scraper._parse_product(raw, "Pokémon") is None


def test_product_without_image_src_is_still_parsed():
    scraper = TradingCardsXxx(http=None)
    raw = {
        "id": 3,
        "title": "Pokémon - Test",
        "handle": "test-product",
        "images": [{}],
        "variants": [{"price": "5.00", "available": True}],
    }
    p = scraper._parse_product(raw, "Pokémon")
    assert p.image_url is None


def test_fetch_dedupes_same_run_duplicate_ids(monkeypatch):
    """A product surfacing in both collections yields once, not twice."""
    import sites.tradingcardsxxx as tradingcardsxxx

    scraper = TradingCardsXxx(http=None)
    shared = {
        "id": 42,
        "title": "Pokémon - Crossover",
        "handle": "crossover",
        "variants": [{"price": "10.00", "available": True}],
    }
    monkeypatch.setattr(
        tradingcardsxxx,
        "iter_collection_products",
        lambda scraper, handle: iter([shared]),
    )
    products = list(scraper.fetch())
    assert [p.id for p in products] == ["42"]

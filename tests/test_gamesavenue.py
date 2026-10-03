import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

import scraper.dates_fr as dates_fr
import sites.gamesavenue as gamesavenue
from scraper.models import Availability
from sites.gamesavenue import GamesAvenue

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "gamesavenue_pokemon.json"
ONE_PIECE_P1 = FIXTURES / "gamesavenue_one_piece_p1.json"
ONE_PIECE_P2 = FIXTURES / "gamesavenue_one_piece_p2.json"

# The fixtures were captured on this date and their pre-orders release
# 31/07/2026. Availability is a function of "today", so freeze it: otherwise
# every COMING_SOON assertion below silently turns red on 2026-08-01.
FROZEN_TODAY = date(2026, 7, 18)


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: FROZEN_TODAY)


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text())["products"]


def _parse(products: list[dict]):
    scraper = GamesAvenue(http=None)  # _parse_product doesn't touch the network
    return [p for raw in products if (p := scraper._parse_product(raw)) is not None]


def _pokemon_products():
    return _parse(_load(POKEMON))


def _one_piece_products():
    return _parse(_load(ONE_PIECE_P1) + _load(ONE_PIECE_P2))


def test_pokemon_fixture_parses_all_products():
    # fixtures/gamesavenue_pokemon.json (page 1 of the "pokemon" collection) has
    # 119 products, page 2 is empty so only this one page is needed. 12 of them
    # are playmats, dropped as accessories.
    assert len(_pokemon_products()) == 119 - 12


def test_one_piece_fixtures_parse_all_products_across_both_pages():
    # 250 (page 1, the Shopify page-size cap) + 87 (page 2) = 337 raw products,
    # of which 208 are singles, sleeves, playmats, deck boxes and the like.
    assert len(_one_piece_products()) == 337 - 208


def test_pokemon_in_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "11444734427477")
    assert p.name == (
        'Pokémon ! Booster sous Blister de 10 cartes ME05 "Nuit Noire" - Français !'
    )
    assert p.url == (
        "https://gamesavenue.fr/products/"
        "pokemon-booster-sous-blister-de-10-cartes-me05-nuit-noire-francais"
    )
    assert p.price == "6.00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "pokémon"


def test_pokemon_out_of_stock_product_exists():
    products = _pokemon_products()
    out_of_stock = [p for p in products if p.availability == Availability.OUT_OF_STOCK]
    assert len(out_of_stock) == 69
    # Every out-of-stock item still carries a stable id/name/url.
    sample = out_of_stock[0]
    assert sample.id
    assert sample.name
    assert sample.url.startswith("https://gamesavenue.fr/products/")


def test_one_piece_coming_soon_products_via_preco_tag_and_release_date():
    products = {p.id: p for p in _one_piece_products()}

    ib08 = products["11442561384789"]
    assert ib08.name == "One Piece Card Game ! Illustration Box [IB-08] - Version Anglaise"
    assert ib08.price == "29.90 €"
    assert ib08.release == "31 juillet 2026"
    assert ib08.availability == Availability.COMING_SOON
    assert ib08.category == "One Piece"

    ib07 = products["11442556567893"]
    assert ib07.availability == Availability.COMING_SOON
    assert ib07.release == "31 juillet 2026"

    best_selection = products["10650322796885"]
    assert best_selection.name == (
        "One Piece ! Premium Card Collection Best Selection Vol.6 - Anglais !"
    )
    assert best_selection.price == "49.90 €"
    assert best_selection.release == "31/07/2026"
    assert best_selection.availability == Availability.COMING_SOON

    coming_soon = [p for p in products.values() if p.availability == Availability.COMING_SOON]
    assert len(coming_soon) == 3


def test_one_piece_availability_counts():
    counts = Counter(p.availability for p in _one_piece_products())
    assert counts[Availability.IN_STOCK] == 26
    assert counts[Availability.OUT_OF_STOCK] == 100
    assert counts[Availability.COMING_SOON] == 3


def test_is_future_parses_numeric_and_french_dates():
    assert dates_fr.is_future("31/07/2026") is True
    assert dates_fr.is_future("31 juillet 2026") is True
    # A clearly past date is not future.
    assert dates_fr.is_future("25/05/2024") is False
    # Malformed input never raises — just resolves to "not future".
    assert dates_fr.is_future("not a date") is False
    # An impossible calendar date degrades the same way.
    assert dates_fr.is_future("31 juin 2026") is False


def test_is_future_parses_the_ordinal_first_of_the_month(monkeypatch):
    """French never writes "1 août": the 1st is always the ordinal "1er". Miss
    it and a future release reads as past, so PREORDER_OPEN never fires — and
    the 1st comes round every month."""
    monkeypatch.setattr(dates_fr, "today", lambda: date(2025, 7, 15))
    assert dates_fr.is_future("1er août 2025") is True
    assert dates_fr.is_future("1er juillet 2025") is False
    # The plain form keeps working, and the suffix isn't required.
    assert dates_fr.is_future("2 août 2025") is True


def test_preorder_tag_match_is_accent_insensitive():
    """Staff tag by hand, so "Precommande"/"PRECOMMANDE" must count too."""
    scraper = GamesAvenue(http=None)
    for tag in ("précommande", "Précommande", "PRECOMMANDE", "precommande"):
        raw = {
            "id": 1,
            "title": "One Piece ! Booster",
            "handle": "op-booster",
            "tags": [tag],
            "variants": [{"price": "5.00", "available": False}],
        }
        p = scraper._parse_product(raw)
        assert p.availability == Availability.COMING_SOON, tag


def test_open_preorder_maps_to_preorder():
    """The forward-looking branch no live product exercises yet (spec gotcha #1)."""
    scraper = GamesAvenue(http=None)
    raw = {
        "id": 2,
        "title": "One Piece ! Display",
        "handle": "op-display",
        "tags": ["précommande"],
        "variants": [{"price": "89.00", "available": True}],
    }
    assert scraper._parse_product(raw).availability == Availability.PREORDER


def test_product_without_image_src_is_still_parsed():
    """A malformed image entry must not raise out of fetch()."""
    scraper = GamesAvenue(http=None)
    raw = {
        "id": 3,
        "title": "Pokémon ! Booster",
        "handle": "pk-booster",
        "images": [{}],
        "variants": [{"price": "5.00", "available": True}],
    }
    p = scraper._parse_product(raw)
    assert p.image_url is None


def test_fetch_dedupes_same_run_duplicate_ids(monkeypatch):
    """A product surfacing in both collections yields once, not twice."""
    scraper = GamesAvenue(http=None)
    shared = {
        "id": 42,
        "title": "One Piece ! Crossover",
        "handle": "crossover",
        "variants": [{"price": "10.00", "available": True}],
    }
    monkeypatch.setattr(
        gamesavenue, "iter_collection_products", lambda scraper, handle: iter([shared])
    )
    products = list(scraper.fetch())
    assert [p.id for p in products] == ["42"]


def _raw(title: str) -> dict:
    return {
        "id": 7,
        "title": title,
        "handle": "x",
        "variants": [{"price": "10.00", "available": True}],
    }


@pytest.mark.parametrize(
    "title",
    [
        # Singles: the collector number is the tell, with or without "Carte".
        "One Piece Card Game ! Carte Boa Hancock OP16-032 (SR/AA) - Anglais !",
        "One Piece Card Game !  Carte Hina ST06-008",
        "One Piece Card Game ! Carte Ryuma P-072",
        "One Piece Card Game ! Lightning Dragon OP15-077 (Rare/AA) Anglais !",
        # Accessories, as this store spells them.
        'One Piece Card Game ! 70 Sleeves "Monkey D. Luffy" V.5 !',
        'One Piece Card Game ! 70 Protèges cartes "Crocodile" !',
        "Pokémon ! Playmat Dracaufeu (Charizard) !",
        "One Piece Card Game ! Playmat et Storage Box Shanks !",
        "One Piece Card Game ! Deck Box Standard Bleu",
        "One Piece ! Dés et étui à dés officiels du jeu de cartes One Piece !",
        "TCGlab - Étui de protection premium pour booster box One Piece en plexiglas magnétique !",
    ],
)
def test_singles_and_accessories_are_dropped(title):
    """55% of what this site tracked was singles and accessories (audit
    2026-10-03): the master collections are catch-alls."""
    assert GamesAvenue(http=None)._parse_product(_raw(title)) is None


@pytest.mark.parametrize(
    "title",
    [
        # Sealed products whose title carries an accessory word or a set code.
        'Pokémon ! Portfolio + Booster EV08 "Etincelles Déferlantes" - Version Française',
        # A sealed container always wins over an accessory word (review).
        "Pokémon ! Coffret Ultra Premium Amphinobi EX – 16 Boosters + Tapis – Français !",
        "Pokémon ! Coffret Collection Premium Tapis de jeu avec 6 boosters - Français !",
        "Pokémon ! Coffret Illustration Rare Metal Deck Box Set - Français !",
        "Pokémon ! Collection Classeur 30e Anniversaire - Français !",
        "One Piece Card Game ! Premium Card Collection Game Fest 23/24 - Anglais !",
        'One Piece ! Deck pour Débutants "ST31" Rouge - Français !',
        'One Piece ! Display OP17 "Les Guerriers Les Plus Puissants Au Monde" - Français !',
        "One Piece ! Illustration Box [IB-09] - Version Anglaise !",
        "One Piece ! DF01 Devil Fruits Collection Vol.1 - Gum-Gum Fruits Anglais !",
    ],
)
def test_sealed_products_are_kept(title):
    assert GamesAvenue(http=None)._parse_product(_raw(title)) is not None

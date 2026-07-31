import json
from collections import Counter
from pathlib import Path

from scraper.models import Availability, Game
from sites.lantredepo import Lantredepo

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
COMBINED = FIXTURES / "lantredepo_pokemon_one_piece.json"


def _load() -> list[dict]:
    return json.loads(COMBINED.read_text(encoding="utf-8"))


def _parse():
    scraper = Lantredepo(http=None)  # _parse_item doesn't touch the network
    return [p for raw in _load() if (p := scraper._parse_item(raw)) is not None]


def test_fixture_parses_to_expected_counts():
    products = _parse()
    assert len(products) == 15
    counts = Counter(p.game for p in products)
    assert counts[Game.POKEMON] == 7
    assert counts[Game.ONE_PIECE] == 8


def test_no_duplicate_ids():
    products = _parse()
    ids = {p.id for p in products}
    assert len(ids) == len(products)


def test_coming_soon_preorder_sample():
    """id 5362: 'Précommande – ' prefix + is_in_stock False -> COMING_SOON."""
    products = _parse()
    p = next(p for p in products if p.id == "5362")
    assert p.name == "Précommande – One Piece Card Game OP-17 – Display de 24 Boosters (FR)"
    assert p.url == "https://lantredepo.com/one-piece-card-game-op-17-display-de-24-boosters-fr/"
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"
    assert p.price == "249,98 €"
    assert p.availability == Availability.COMING_SOON
    assert p.image_url == (
        "https://lantredepo.com/wp-content/uploads/2026/03/Display_One_Piece_OP_17.webp"
    )


def test_in_stock_product_fields():
    """id 5361: no 'Précommande' prefix, is_in_stock True -> IN_STOCK."""
    products = _parse()
    p = next(p for p in products if p.id == "5361")
    assert p.name == "Coffret Pokémon Méga-Amphinobi (FR)"
    assert p.url == "https://lantredepo.com/coffret-pokemon-mega-amphinobi-fr/"
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.price == "69,98 €"
    assert p.availability == Availability.IN_STOCK


def test_out_of_stock_product_fields():
    """id 5083: no 'Précommande' prefix, is_in_stock False -> OUT_OF_STOCK."""
    products = _parse()
    p = next(p for p in products if p.id == "5083")
    assert p.name == "Display Pokémon : EV10 Rivalités Destinées (FR)"
    assert p.game == Game.POKEMON
    assert p.price == "339,98 €"
    assert p.availability == Availability.OUT_OF_STOCK


# Expected availability per product id, written out by hand from the fixture so
# the assertion is an independent oracle — not a re-run of _parse_item's own
# branch. Inverting the PREORDER/COMING_SOON mapping in the scraper would flip
# 5362 here and fail. (No PREORDER example exists in the fixture: the only
# 'Précommande'-prefixed item, 5362, is out of stock -> COMING_SOON.)
_EXPECTED_AVAILABILITY = {
    "5362": Availability.COMING_SOON,  # 'Précommande –' + out of stock
    "5361": Availability.IN_STOCK,
    "5358": Availability.IN_STOCK,
    "5084": Availability.IN_STOCK,
    "5083": Availability.OUT_OF_STOCK,
    "5071": Availability.IN_STOCK,
    "5085": Availability.IN_STOCK,
    "5086": Availability.IN_STOCK,
    "4501": Availability.OUT_OF_STOCK,
    "4498": Availability.OUT_OF_STOCK,
    "4373": Availability.OUT_OF_STOCK,
    "4301": Availability.OUT_OF_STOCK,
    "4298": Availability.OUT_OF_STOCK,
    "3042": Availability.OUT_OF_STOCK,
    "3056": Availability.OUT_OF_STOCK,
}


def test_availability_matches_expected_for_every_product():
    """Every fixture product's availability, checked against a hand-written
    table rather than a copy of the production branch."""
    products = _parse()
    assert {p.id for p in products} == set(_EXPECTED_AVAILABILITY), (
        "fixture ids drifted from the expected-availability table; update both"
    )
    for p in products:
        assert p.availability == _EXPECTED_AVAILABILITY[p.id], p.name


def test_html_entities_are_unescaped_in_name():
    products = _parse()
    for p in products:
        assert "&#8211;" not in p.name
        assert "&rsquo;" not in p.name


def test_product_without_id_is_skipped():
    scraper = Lantredepo(http=None)
    assert scraper._parse_item({"name": "No id", "categories": []}) is None


def test_product_with_no_target_category_is_skipped():
    scraper = Lantredepo(http=None)
    raw = {
        "id": 999,
        "name": "Unrelated product",
        "permalink": "https://lantredepo.com/produit/unrelated/",
        "categories": [{"name": "Autre", "slug": "autre"}],
    }
    assert scraper._parse_item(raw) is None

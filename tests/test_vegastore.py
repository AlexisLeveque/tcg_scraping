import json
from pathlib import Path

import config
from scraper.filters import is_target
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


# --- 2026-10-03 coverage audit -------------------------------------------------

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
# A slice of the live `carte_pokemon_francaises` collection: a display, an ETB,
# a UPC, a blister, a "Display de 10 Bundles", a battle deck typed as a single,
# one ungraded and one graded single.
FRANCAISES_FIXTURE = FIXTURES / "vegastore_francaises.json"
# Two live products with empty tags and no game word in the title: the in-stock
# "Pokébox - Méga Puissances FR" (`booster`) and a "Pack … 30 ans".
UNTAGGED_FIXTURE = FIXTURES / "vegastore_untagged.json"


def _parse(path: Path, game_label):
    scraper = VegaStore(http=None)
    data = json.loads(path.read_text())
    return [
        product
        for p in data["products"]
        if (product := scraper._parse_product(p, game_label)) is not None
    ]


def _tracked(products):
    return [p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]


def test_french_sealed_collection_is_fetched():
    # The shop's French sealed stock lives in this collection alone; it was
    # never in the list, so none of it was ever read.
    assert VegaStore._collections["carte_pokemon_francaises"] == "Pokémon"
    assert VegaStore._collections["30-ans-pokemon"] == "Pokémon"
    assert "displays-cases-fr" in VegaStore._collections
    assert "boosters-bundle-fr-cn-jpn" in VegaStore._collections
    # A One Piece listing holds a stray Pokémon display: never force-labelled.
    assert VegaStore._collections["booster-display-japonais"] is None


def test_single_and_graded_cards_are_dropped_but_battle_decks_kept():
    names = {p.name for p in _parse(FRANCAISES_FIXTURE, "Pokémon")}
    # "Carte à l'unité": an ungraded and a graded single — dropped.
    assert not any(n.startswith("Carte Pokémon") for n in names)
    # Same product type, but a sealed 40-card battle deck — kept.
    assert "Deck prêt à jouer de 40 cartes - Vrombotor Stamp SVP008" in names
    assert "Display Faille Paradoxe EV04 x36 Booster FR" in names
    assert "Coffret Pokémon Dresseur d'élite - ME2.5 - Héros Transcendants" in names
    assert len(names) == 6


def test_untagged_pokemon_products_are_tracked_via_collection_label():
    products = _parse(UNTAGGED_FIXTURE, "Pokémon")
    assert {p.name for p in _tracked(products)} == {
        "Pokébox - Méga Puissances FR",
        "Pack Duopack 30 ans",
    }
    pokebox = next(p for p in products if p.name.startswith("Pokébox"))
    assert pokebox.availability == Availability.IN_STOCK
    # The label is prepended; the shop's own product_type still follows it.
    assert pokebox.category == "Pokémon, pokebox"
    # Without the label (the old behaviour) the gate drops both.
    assert _tracked(_parse(UNTAGGED_FIXTURE, None)) == []


def test_label_leaves_a_tagged_category_untouched():
    # A product whose tags already name the game keeps its category verbatim.
    p = next(p for p in _parse(POKEMON_FIXTURE, "Pokémon") if p.id == "15151262105948")
    assert p.category == "Pokémon"

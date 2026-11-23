"""Offline tests for the gmcardsandtoys Shopify scraper."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.gmcardsandtoys import GmCardsAndToys

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "gmcardsandtoys.json"


def _parse_all() -> list:
    s = GmCardsAndToys(http=None)
    raw = json.loads(FIXTURE.read_bytes())["products"]
    return [p for p in (s._parse_product(r) for r in raw) if p]


def _item(title="ME5 - Display - FRANCAIS", tags=("Articles scellés",), available=True):
    return {
        "id": 1, "title": title, "handle": "x", "body_html": "", "tags": list(tags),
        "images": [],
        "variants": [{"id": 2, "price": "100.00", "available": available}],
    }


def test_fixture_count_and_unique_ids():
    ps = _parse_all()
    # 71 - 9 accessories - 6 lorcana - 2 harry potter (damaged-but-sealed "defaut" kept)
    assert len(ps) == 54
    assert len({p.id for p in ps}) == len(ps)


def test_known_product():
    p = next(p for p in _parse_all() if p.id == "10884410999130")
    assert p.name == "EV6 - Mascarade Crépusculaire - ETB - FRANCAIS"
    assert p.url == "https://gmcardsandtoys.com/products/ev6-mascarade-crepusculaire-etb-francais"
    assert p.price == "69.00 €"
    assert p.category == "Pokémon ETB"
    assert p.language == "fr"
    assert p.availability in (Availability.IN_STOCK, Availability.OUT_OF_STOCK)


def test_scoped_out_classes():
    names = " ".join(p.name.lower() for p in _parse_all())
    for bad in ("sleeves", "protection acrylique", "harry potter", "chapitre"):
        assert bad not in names
    # Damaged but sealed is still a sealed product: kept, the core decides.
    assert "avec defaut - ev1 - ecarlate et violet - display - francais" in names
    # A title date is read into ``release`` and cut from the name.
    assert "(28/08/26)" not in names


def test_availability_and_language_values():
    ps = _parse_all()
    assert {p.availability for p in ps} == {Availability.IN_STOCK, Availability.OUT_OF_STOCK}
    assert Counter(p.language for p in ps)["en"] == 3
    assert all(p.category.startswith("Pokémon") for p in ps)


def test_preco_tag_synthetic():
    s = GmCardsAndToys(http=None)
    assert s._parse_product(_item(tags=("PRECO",), available=True)).availability is Availability.PREORDER
    assert s._parse_product(_item(tags=("preco",), available=False)).availability is Availability.COMING_SOON
    assert s._parse_product(_item(available=False)).availability is Availability.OUT_OF_STOCK


def test_one_piece_title_labelled():
    p = GmCardsAndToys(http=None)._parse_product(_item("One Piece OP09 Display"))
    assert p.category == "One Piece Display"


def test_language_words():
    s = GmCardsAndToys(http=None)
    assert s._parse_product(_item("Coffret Truc : FRANCAIS")).language == "fr"
    assert s._parse_product(_item("Display Truc ANGLAIS")).language == "en"
    assert s._parse_product(_item("Duopack Truc")).language is None


def test_tracked_count():
    tracked = [p for p in _parse_all() if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(tracked) == 54


def test_other_game_gets_no_game_even_untagged():
    s = GmCardsAndToys(http=None)
    p = s._parse_product(_item("Chapitre 13 - Invasion Epineuse - Display - FRANCAIS", tags=()))
    assert p.category == "Display"
    assert not is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_display_of_mini_tins_is_typed_mini_tin():
    p = GmCardsAndToys(http=None)._parse_product(_item("Display mini tins Ville d'Illumis"))
    assert p.category == "Pokémon Mini Tin"


def test_preorder_spellings_and_title_date():
    s = GmCardsAndToys(http=None)
    for tags, title in ((("Précommande",), "ME6 - Display - FRANCAIS"),
                        (("PRECOMMANDE",), "ME6 - Display - FRANCAIS"),
                        ((), "PRÉCO ME6 - Display - FRANCAIS")):
        assert s._parse_product(_item(title, tags=tags)).availability == Availability.PREORDER
    p = s._parse_product(_item("Pokébox Darkrai ALEATOIRE - FRANCAIS (28/08/26)"))
    assert p.release == "28/08/26"

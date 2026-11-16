"""Offline tests for the sakuro Shopify scraper."""

from __future__ import annotations

import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.sakuro import Sakuro

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sakuro.json"


def _parse_all() -> list:
    s = Sakuro(http=None)
    out = [s._parse_product(r) for r in json.loads(FIXTURE.read_bytes())["products"]]
    return [p for p in out if p]


def _by_name(name: str):
    return next(p for p in _parse_all() if p.name == name)


def test_fixture_counts():
    ps = _parse_all()
    assert len(ps) == 119  # fixture products minus singles/goodies
    assert len({p.id for p in ps}) == len(ps)
    tracked = [p for p in ps if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(tracked) == 70


def test_known_product_and_brand_strip():
    p = _by_name("Display Pokémon - Règne Delta - FR")
    assert p.url == "https://sakuro.fr/products/display-pokemon-regne-delta-fr-sakuro"
    assert p.category == "Display Pokémon"
    assert p.language == "fr"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price and p.price.startswith("289.99")
    assert not any(p.name.endswith("SAKURO") for p in _parse_all())


def test_in_stock_and_category_with_game_and_type():
    p = _by_name("Booster One Piece - PRB01 - FR")
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Booster One Piece"


def test_languages_from_title_code():
    assert _by_name("Booster Pokémon - Chasing Glory Together - csv10c - CH").language == "cn"
    assert _by_name("Booster Pokémon - Eevee Heroes Rocket - S6a - KR").language == "kr"
    assert _by_name("Booster Pokémon - 30 ans - m6a - JP").language == "jp"
    # "Collection KO" is a product name, not a Korean tag.
    assert _by_name("Duopack Pokémon - Collection KO 30 ans - FR").language == "fr"
    assert _by_name("Coffret Pokémon - Métamorph 30 ans").language is None


def test_singles_and_goodies_scoped_out_but_sealed_coffrets_kept():
    names = {p.name for p in _parse_all()}
    assert not any(n.startswith(("Carte ", "Peluche", "Sticker", "Mug", "Sleeves")) for n in names)
    assert "Coffret Figurine Pokémon - 8.5 Evolutions Prismatiques - FR" in names
    assert "Coffret Pochette Pokémon - Evolutions Prismatiques - FR" in names


def test_valisette_kept_and_tagged_accessory_dropped():
    names = {p.name for p in _parse_all()}
    assert "Valisette Pokémon - Faille Paradoxe - FR" in names
    assert not any(n.startswith("Set One Piece - 1st Anniversary") for n in names)
    item = {
        "id": 1, "title": "Porte-clés Pikachu - JP", "handle": "x", "body_html": "",
        "tags": [], "images": [], "product_type": "",
        "variants": [{"id": 2, "price": "9.99", "available": True}],
    }
    assert Sakuro(http=None)._parse_product(item) is None

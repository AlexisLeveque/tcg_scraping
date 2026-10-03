import json
from pathlib import Path

import pytest

from scraper.woocommerce import FIELDS

from scraper.models import Availability, Game
from sites.pokemagique import Pokemagique

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "pokemagique.json"


def _parse() -> dict:
    scraper = Pokemagique(http=None)
    items = json.loads(FIXTURE.read_text(encoding="utf-8"))
    out = {}
    for item in items:
        p = scraper._parse_item(item)
        if p is not None:
            out[p.id] = p
    return out


def test_all_parsed_and_game_split():
    products = _parse()
    assert len(products) == 51
    tcg = [p for p in products.values() if p.game in (Game.POKEMON, Game.ONE_PIECE)]
    assert len(tcg) == 27
    assert sum(p.game == Game.ONE_PIECE for p in tcg) == 1
    for pid in ("18047", "4550", "17931", "18262", "18323", "17726"):
        assert products[pid].game == Game.OTHER
        assert "Pokémon" not in products[pid].category


def test_display_out_of_stock_no_shelf_noise():
    p = _parse()["18196"]
    assert p.name == "Display Nuit Noire | ME05"
    assert p.url == "https://tanchocards.fr/produit/display-nuit-noire/"
    assert p.price == "219,95 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon, Nuit Noire"
    assert p.language == "fr"
    assert p.game == Game.POKEMON


def test_booster_shelves_dropped_from_category():
    p = _parse()["18191"]
    assert p.availability == Availability.IN_STOCK
    assert "booster" not in p.category.lower()
    assert p.category.startswith("Pokémon")


def test_placeholder_is_coming_soon_jp():
    p = _parse()["18336"]
    assert p.price is None
    assert p.availability == Availability.COMING_SOON
    assert p.language == "jp"


def test_chinese_and_japanese_languages():
    products = _parse()
    assert products["18453"].language == "cn"
    assert products["18067"].language == "jp"
    assert products["18061"].language == "jp"


def test_one_piece_sale_price():
    p = _parse()["18291"]
    assert p.game == Game.ONE_PIECE
    assert p.price == "16,95 €"
    assert p.availability == Availability.IN_STOCK


def test_whitespace_collapsed():
    assert _parse()["18509"].name == "Coffret | Premiers Partenaires | Série 3"


def test_backorder_maps_to_preorder():
    f = Pokemagique._availability
    assert f({"is_in_stock": True, "is_on_backorder": True,
              "prices": {"price": "100"}}) == Availability.PREORDER


class _Stub(Pokemagique):
    def __init__(self, body):
        super().__init__(http=None)
        self.body = body
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        return self.body


def test_fetch_end_to_end_one_request():
    s = _Stub(FIXTURE.read_text(encoding="utf-8"))
    products = list(s.fetch())
    assert len(s.urls) == 1
    assert "short_description" in s.urls[0] and "is_purchasable" in s.urls[0]
    assert len(products) == 51


def test_fetch_raises_on_waf_page():
    with pytest.raises(ValueError):
        list(_Stub("<html>challenge</html>").fetch())


def test_missing_hand_added_field_raises():
    item = dict(json.loads(FIXTURE.read_text(encoding="utf-8"))[0])
    del item["short_description"]
    with pytest.raises(ValueError, match="short_description"):
        Pokemagique(http=None)._parse_item(item)


def test_fixture_has_exactly_the_requested_fields():
    allowed = set(FIELDS.split(",")) | {"short_description", "is_purchasable"}
    for item in json.loads(FIXTURE.read_text(encoding="utf-8")):
        assert set(item) <= allowed


def _item(slugs, name="Booster | Set"):
    return {
        "id": 1, "name": name, "permalink": "https://tanchocards.fr/p/1/",
        "prices": {"price": "500", "currency_minor_unit": 2, "currency_code": "EUR"},
        "is_in_stock": True, "is_on_backorder": False, "is_purchasable": True,
        "short_description": "", "images": [],
        "categories": [{"id": i, "name": s, "slug": s} for i, s in enumerate(slugs)],
    }


def test_generic_shelf_is_not_pokemon_for_another_game():
    p = Pokemagique(http=None)._parse_item(_item(["booster-fr-x", "riftbound"]))
    assert p.game == Game.OTHER and "Pokémon" not in p.category


def test_one_piece_on_generic_shelf_gets_no_pokemon_word():
    p = Pokemagique(http=None)._parse_item(_item(["booster-fr-x", "one-piece"]))
    assert p.game == Game.ONE_PIECE and "Pokémon" not in p.category

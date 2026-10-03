import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.nexthobby import LISTINGS, NextHobby

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "nexthobby.json"


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _is_op(item: dict) -> bool:
    return any(c["slug"] == "one-piece-cartes-a-collectionner" for c in item["categories"])


def _parse() -> dict:
    scraper = NextHobby(http=None)
    out = {}
    for item in _raw():
        _, label, game = LISTINGS[1] if _is_op(item) else LISTINGS[0]
        p = scraper._parse_item(item, label, game)
        if p is not None:
            out[p.id] = p
    return out


def test_sealed_only_counts():
    products = _parse()
    assert len(products) == 11
    for pid in ("20389", "31032", "29530", "22406", "27380", "3555"):
        assert pid not in products


def test_in_stock_japanese_display():
    p = _parse()["113"]
    assert p.name.startswith("Pokémon sv3 Ruler of the Black Flame – DIsplay")
    assert p.url.startswith("https://nexthobby.fr/produit/")
    assert p.price == "139,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert p.category.startswith("Pokémon, ")
    assert p.language == "jp"


def test_out_of_stock_and_variable_price():
    products = _parse()
    assert products["480"].availability == Availability.OUT_OF_STOCK
    assert products["30992"].availability == Availability.OUT_OF_STOCK
    assert products["11147"].price == "79,90 €"


def test_languages_and_one_piece():
    products = _parse()
    assert products["1425"].language == "fr"
    assert products["17489"].language == "cn"
    assert products["12522"].language == "en"
    assert products["19449"].language == "fr"
    p = products["487"]
    assert p.game == Game.ONE_PIECE
    assert p.category.startswith("One Piece, ")
    assert p.language == "jp"


def test_rupture_suffix_stripped():
    products = _parse()
    assert products["480"].name == "Pokémon sv4a Shiny Treasure – Display 10 Boosters (Japonais)"
    assert products["30992"].name.endswith("Coffret Dresseur d’Élite")


def test_conflicting_language_terms_give_none():
    f = NextHobby._language
    assert f({"produits-scelles-jp", "displays"}) == "jp"
    assert f({"produits-scelles-fr", "produits-scelles-jp"}) is None
    assert f({"displays"}) is None


def test_preorder_and_coming_soon():
    f = NextHobby._availability
    assert f({"is_in_stock": True}, "[Précommande] Yu-Gi-Oh! Tuckbox", set()) == Availability.PREORDER
    # any pre-order signal + sold out -> COMING_SOON, prefix or term alike
    assert f({"is_in_stock": False}, "[Précommande] X", set()) == Availability.COMING_SOON
    assert f({"is_in_stock": False}, "Display", {"precommandes"}) == Availability.COMING_SOON
    # [À Venir] opened for ordering before being renamed
    assert f({"is_in_stock": True}, "[À Venir] Pokémon ME06 Display", set()) == Availability.PREORDER
    for spelling in ("[Précommandes] X", "[Pré-commande] X", "[Préco] X", "Display [PRECOMMANDE]"):
        assert f({"is_in_stock": True}, spelling, set()) == Availability.PREORDER
    # the term is also matched by id (1871), whatever its slug
    item = {"is_in_stock": True, "categories": [{"id": 1871, "slug": "x"}]}
    assert f(item, "Display", set()) == Availability.PREORDER
    assert f({"is_in_stock": False}, "Display (Rupture)", set()) == Availability.OUT_OF_STOCK
    assert f({"is_in_stock": False}, "[À Venir] Final Fantasy Display", set()) == Availability.COMING_SOON
    assert f({"is_in_stock": False}, "[A venir] X", set()) == Availability.COMING_SOON
    assert f({"is_in_stock": True}, "Display", {"precommandes"}) == Availability.PREORDER
    assert f({"is_in_stock": True, "is_on_backorder": True}, "X", set()) == Availability.PREORDER
    assert f({"is_in_stock": True}, "X", set()) == Availability.IN_STOCK


class _StubScraper(NextHobby):
    def __init__(self, bodies):
        super().__init__(http=None)
        self.bodies = bodies
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        return self.bodies[url.split("category=")[1].split("&")[0]]


def _bodies():
    raw = _raw()
    return {
        "1384": json.dumps([i for i in raw if not _is_op(i)]),
        "1385": json.dumps([i for i in raw if _is_op(i)]),
    }


def test_fetch_end_to_end():
    scraper = _StubScraper(_bodies())
    products = list(scraper.fetch())
    assert len(scraper.urls) == 2
    assert len(products) == 11
    assert len({p.id for p in products}) == 11


def test_fetch_raises_on_waf_page():
    bodies = _bodies()
    bodies["1384"] = "<html>Too Many Requests</html>"
    with pytest.raises(ValueError):
        list(_StubScraper(bodies).fetch())

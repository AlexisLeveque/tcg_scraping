import copy
import json
from pathlib import Path

import config
import pytest
from scraper.filters import is_target
from scraper.models import Availability, Game
from sites.kiracartes import KiraCartes, is_excluded

FIX = Path(__file__).resolve().parent.parent / "fixtures"
CATALOGUE = json.loads((FIX / "kiracartes_products.json").read_text())
ONE_PIECE = (FIX / "kiracartes_one_piece.json").read_text()
CHINESE = (FIX / "kiracartes_pokemon_chinois.json").read_text()


class StubHttp:
    def __init__(self):
        self.urls = []

    def get_text(self, url, **kw):
        self.urls.append(url)
        if "/collections/one-piece/" in url:
            return ONE_PIECE
        if "/collections/pokemon-chinois/" in url:
            return CHINESE
        return json.dumps(CATALOGUE)


def _fetch():
    scraper = KiraCartes(http=StubHttp())
    return scraper, list(scraper.fetch())


def test_two_requests_and_sealed_only():
    scraper, products = _fetch()
    assert len(scraper.http.urls) == 3
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids))
    names = " | ".join(p.name for p in products)
    for gone in ("Lot de 10", "ACRY", "Chopper Barbe", "carte promo", "promo card"):
        assert gone not in names
    assert "Booster Promo 4th anniversary" in names
    assert len(products) == 13


def test_game_attribution():
    _, products = _fetch()
    by = {p.name: p for p in products}
    op = by["Booster Promo 4th anniversary"]
    assert op.game == Game.ONE_PIECE and op.category == "One Piece"
    d = by["Display CSV9C Slim Pack : Stellar Cristal"]
    assert d.game == Game.POKEMON and d.category == "Pokémon"


def test_fields_in_stock_and_sold_out():
    _, products = _fetch()
    by = {p.name: p for p in products}
    p = by["Display M6 Storm emerald Shrink"]
    assert p.id == "11160816943442"
    assert p.url == "https://kiracartes.com/products/display-m6-storm-emerald-shrink"
    assert p.price == "99.99 €"
    assert p.availability == Availability.IN_STOCK
    assert p.image_url
    assert by["Display abyss eye"].availability == Availability.OUT_OF_STOCK


def test_preorder_marker_split():
    scraper, products = _fetch()
    pre = next(p for p in products if p.name.startswith("PRÉCOMMANDE"))
    assert pre.price == "130.00 €"
    assert pre.availability == Availability.COMING_SOON
    raw = copy.deepcopy(
        next(x for x in CATALOGUE["products"] if str(x["id"]) == pre.id)
    )
    for v in raw["variants"]:
        v["available"] = True
    assert scraper._parse_product(raw, set()).availability == Availability.PREORDER


def test_language_from_chinese_collection_else_hint():
    scraper, products = _fetch()
    by = {p.name: p for p in products}
    assert by["Display CSV9C Slim Pack : Stellar Cristal"].language == "cn"
    assert by["Display Gem Pack Volume 4"].language == "cn"
    # not in the Chinese collection: left to the class-level hint (jp)
    assert by["Display M6 Storm emerald Shrink"].language is None
    assert scraper.language_hint == "jp"


def test_one_piece_by_title_when_not_yet_in_collection():
    raw = copy.deepcopy(CATALOGUE["products"][0])
    raw["title"] = "Booster One-Piece OP-15 Japonais"
    p = KiraCartes(http=None)._parse_product(raw, set())
    assert p.game == Game.ONE_PIECE


def test_failed_lookup_raises():
    class Broken(StubHttp):
        def get_text(self, url, **kw):
            if "/collections/one-piece/" in url:
                return "<html>challenge</html>"
            return super().get_text(url, **kw)

    with pytest.raises(ValueError):
        list(KiraCartes(http=Broken()).fetch())


def test_preco_anywhere_is_preorder_marker():
    raw = copy.deepcopy(CATALOGUE["products"][0])
    raw["title"] = "Display CSV11C (Préco)"
    assert KiraCartes(http=None)._parse_product(raw, set()).availability in (
        Availability.PREORDER, Availability.COMING_SOON,
    )


def test_is_excluded():
    assert is_excluded("Lot de 10 AR/CHR jap différentes")
    assert is_excluded("Luffy Natsucomi meta foil promo card")
    assert not is_excluded("Booster Promo 4th anniversary")
    assert not is_excluded("Promo Booster Pack One Piece Film Red")
    assert is_excluded("Lot 3 promo cards Luffy")
    assert is_excluded("Promo Chopper Barbe à Papa")
    assert not is_excluded("Display CSV8C Slim Pack : Brilliant Fantasy")

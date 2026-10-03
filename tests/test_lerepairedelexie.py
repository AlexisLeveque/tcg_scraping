import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.lerepairedelexie import LISTINGS, LeRepaireDeLexie

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse() -> dict:
    scraper = LeRepaireDeLexie(http=None)
    out = {}
    for cat, label, game in LISTINGS:
        raw = json.loads(
            (FIXTURES / f"lerepairedelexie_cat{cat}.json").read_text(encoding="utf-8")
        )
        for item in raw:
            p = scraper._parse_item(item, label, game)
            if p is not None:
                out[p.id] = p
    return out


def test_sealed_only_counts():
    products = _parse()
    assert len(products) == 11
    # no singles, no accessories, no loose-card mystery lot
    for pid in ("7167", "7175", "7178", "2169", "7581", "7667", "6895"):
        assert pid not in products


def test_etb_out_of_stock_with_game_category():
    p = _parse()["7644"]
    assert p.name == "ETB ME05 – Nuit Noire [FR]"
    assert p.url == "https://www.lerepairedelexie.fr/produit/etb-me05-nuit-noire-fr/"
    assert p.price == "70,00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category.startswith("Pokémon, ")
    assert "ETB" in p.category
    assert p.game == Game.POKEMON


def test_coffret_in_stock():
    p = _parse()["7635"]
    assert p.availability == Availability.IN_STOCK
    assert p.price == "50,00 €"


def test_one_piece_listing_prefix():
    p = _parse()["7258"]
    assert p.category.startswith("One Piece, ")
    assert p.game == Game.ONE_PIECE
    assert "Displays" in p.category
    assert p.price == "168,00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert "’" in p.name  # entity unescaped


def test_backorder_maps_to_preorder():
    f = LeRepaireDeLexie._availability
    assert f({"is_in_stock": True, "is_on_backorder": True}) == Availability.PREORDER


class _StubScraper(LeRepaireDeLexie):
    """Serves the category fixtures by URL, so fetch() runs end to end."""

    def __init__(self, bodies):
        super().__init__(http=None)
        self.bodies = bodies
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        cat = url.split("category=")[1].split("&")[0]
        return self.bodies[cat]


def _bodies():
    return {
        str(cat): (FIXTURES / f"lerepairedelexie_cat{cat}.json").read_text(encoding="utf-8")
        for cat, _, _ in LISTINGS
    }


def test_fetch_end_to_end_two_requests():
    scraper = _StubScraper(_bodies())
    products = list(scraper.fetch())
    assert len(scraper.urls) == 2
    assert len(products) == 11
    assert len({p.id for p in products}) == len(products)


def test_fetch_raises_on_waf_page():
    bodies = _bodies()
    bodies["28"] = "<html>challenge</html>"
    with pytest.raises(ValueError):
        list(_StubScraper(bodies).fetch())

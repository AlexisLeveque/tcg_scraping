import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.mgsshop import MgsShop

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def _parse(name):
    scraper = MgsShop(http=None)  # _parse_item doesn't touch the network
    items = json.loads((FIX / name).read_text(encoding="utf-8"))
    return [p for i in items if (p := scraper._parse_item(i)) is not None]


def _by_id(products, pid):
    return next(p for p in products if p.id == pid)


def test_counts():
    assert len(_parse("mgsshop_instock.json")) == 30
    assert len(_parse("mgsshop_newest.json")) == 100
    assert len(_parse("mgsshop_onepiece.json")) == 69


def test_preorder_open():
    p = _by_id(_parse("mgsshop_newest.json"), "49536")
    assert p.availability == Availability.PREORDER
    assert p.price == "229,00 €"
    assert p.url.startswith("https://mgs-shop.fr/")
    assert "Pokémon" in p.category and "Precommande" in p.category


def test_preorder_announced_is_coming_soon():
    p = _by_id(_parse("mgsshop_newest.json"), "49532")
    assert p.availability == Availability.COMING_SOON
    assert p.price == "79,90 €"


def test_preorder_by_category_without_name_tag():
    # 49256 has the precommande category but no name prefix.
    p = _by_id(_parse("mgsshop_newest.json"), "49256")
    assert p.availability == Availability.COMING_SOON  # is_in_stock: false


def test_chinese_language_and_cn_preorder():
    p = _by_id(_parse("mgsshop_newest.json"), "50983")
    assert p.language == "cn"
    assert p.price == "139,00 €"
    assert p.name.startswith("[PRECOMMANDE] Pokemon - Display")


def test_zero_price_is_none():
    p = _by_id(_parse("mgsshop_instock.json"), "44986")
    assert p.price is None
    assert p.availability == Availability.IN_STOCK


def test_one_piece_category_and_oos():
    products = _parse("mgsshop_onepiece.json")
    assert all(p.category.startswith("One Piece") for p in products)
    assert all(p.availability == Availability.OUT_OF_STOCK for p in products)


def test_pokemon_category_carries_game():
    for p in _parse("mgsshop_instock.json"):
        assert p.category.startswith("Pokémon")


def test_one_piece_preorder_term_and_child_slug():
    item = json.loads((FIX / "mgsshop_onepiece.json").read_text(encoding="utf-8"))[0]
    item = dict(item, name="Display OP-15 Les Empereurs", is_in_stock=True)
    item["categories"] = [
        {"id": 1, "name": "Precommande OP", "slug": "precommande-op"},
        {"id": 2, "name": "Booster", "slug": "booster-jcc-one-piece"},
    ]
    p = MgsShop(http=None)._parse_item(item)
    assert p.availability == Availability.PREORDER
    assert p.category.startswith("One Piece")


class _Stub(MgsShop):
    """Serves the A (orderable) and B (newest) fixtures by URL."""

    def __init__(self, newest=None):
        super().__init__(http=None)
        self.urls = []
        self.newest = newest

    def get(self, url):
        self.urls.append(url)
        if "stock_status=" in url:
            return (FIX / "mgsshop_instock.json").read_text(encoding="utf-8")
        if self.newest is not None:
            return self.newest
        return (FIX / "mgsshop_newest.json").read_text(encoding="utf-8")


def test_fetch_two_requests_deduped():
    scraper = _Stub()
    products = list(scraper.fetch())
    assert len(scraper.urls) == 2
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids))
    a = {str(i["id"]) for i in json.loads((FIX / "mgsshop_instock.json").read_text(encoding="utf-8"))}
    b = {str(i["id"]) for i in json.loads((FIX / "mgsshop_newest.json").read_text(encoding="utf-8"))}
    assert set(ids) == a | b


@pytest.mark.parametrize("body", ["<html>challenge</html>", "{}", "[]"])
def test_fetch_newest_guards_raise(body):
    with pytest.raises(ValueError):
        list(_Stub(newest=body).fetch())

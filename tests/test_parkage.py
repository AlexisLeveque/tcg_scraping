import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.parkage import MAX_PAGES, Parkage

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES / "parkage_pokemon.json"
ONE_PIECE_FIXTURE = FIXTURES / "parkage_one_piece.json"


def _parse_fixture(path: Path, game: Game):
    scraper = Parkage(http=None)  # _parse_item doesn't touch the network
    data = json.loads(path.read_text())
    return [
        p
        for item in data["data"]["list"]
        if (p := scraper._parse_item(item, game)) is not None
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    assert len(products) == 100
    assert all(p.game == Game.POKEMON for p in products)


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    assert len(products) == 100
    assert all(p.game == Game.ONE_PIECE for p in products)


def test_in_stock_product_fields():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "1131855")
    assert p.name.startswith("Coffret Pokémon Bundle Booster")
    assert p.price == "39.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.url.startswith("https://www.parkage.com/fr/1131855-")


def test_out_of_stock_product():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "1135244")
    assert p.price == "95.00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_coming_soon_product_with_real_price_not_orderable():
    """isPreorder=True, canSelling=False must map to COMING_SOON, never PREORDER,
    even though a real (non-zero) price is present."""
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1120116")
    assert "IB-08" in p.name
    assert p.price == "39.90 €"
    assert p.availability == Availability.COMING_SOON


def test_preorder_product_open_for_sale():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116914")
    assert "ST-36" in p.name
    assert p.price == "19.00 €"
    assert p.availability == Availability.PREORDER


def test_image_url_built_from_embedded_subdomain():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116914")
    assert p.image_url == (
        "https://embedded.parkage.com/files/img/"
        "products/autres_tcg/one_piece/deck/opbd003_box3dbis6_20260708.png"
    )


def test_zero_price_maps_to_none():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "1116908")
    assert p.price is None


# --- pagination (2026-10-03: offset=0 alone hid 400+ Pokémon sealed products) --

POKEMON_PAGE2_FIXTURE = FIXTURES / "parkage_pokemon_page2.json"  # offset=100
POKEMON_LAST_FIXTURE = FIXTURES / "parkage_pokemon_last_page.json"  # offset=500, 12 items


class _FakeHttp:
    def __init__(self, pages: dict[int, Path]):
        self.pages = pages
        self.calls: list[str] = []

    def get_json(self, url, **_):
        self.calls.append(url)
        offset = int(url.rsplit("offset=", 1)[1])
        if "category_id=4&" in url and offset in self.pages:
            return json.loads(self.pages[offset].read_text())
        # One Piece: a single short page.
        return json.loads(POKEMON_LAST_FIXTURE.read_text())


def test_fetch_pages_by_offset_until_a_short_page():
    http = _FakeHttp({
        0: POKEMON_FIXTURE,
        100: POKEMON_PAGE2_FIXTURE,
        200: POKEMON_LAST_FIXTURE,
    })
    products = list(Parkage(http=http).fetch())
    assert [c.split("?", 1)[1] for c in http.calls] == [
        "category_id=4&type=sealed&limit=100&offset=0",
        "category_id=4&type=sealed&limit=100&offset=100",
        "category_id=4&type=sealed&limit=100&offset=200",
        "category_id=9883&type=sealed&limit=100&offset=0",
    ]
    ids = {p.id for p in products}
    # Past the first 100: the ME03 FR display the audit found missing.
    me03 = next(p for p in products if p.id == "1120595")
    assert "ME03" in me03.name and me03.game == Game.POKEMON
    # The One Piece page repeats the Pokémon last page's ids: deduped, not
    # yielded twice.
    assert len(products) == len(ids)


def test_page_cap_stops_a_runaway_walk():
    http = _FakeHttp({i * 100: POKEMON_FIXTURE for i in range(50)})
    list(Parkage(http=http).fetch())
    assert sum("category_id=4&" in c for c in http.calls) == MAX_PAGES


def test_empty_first_page_raises():
    class _Empty:
        def get_json(self, url, **_):
            return {"data": {"list": [], "count": -1}}

    with pytest.raises(ValueError, match="no products on the first page"):
        list(Parkage(http=_Empty()).fetch())

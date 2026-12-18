import json
from collections import Counter
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.pokemoncarte import LISTINGS, QUERY, PokemonCarte

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "pokemoncarte.json"
BASE = "https://www.pokemoncarte.com"


def _parse_fixture():
    scraper = PokemonCarte(http=None)  # _parse_block doesn't touch the network
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    flagged = scraper._flagged_out_of_stock(data)
    return [
        p
        for row in data["products"]
        if (p := scraper._parse_block(row, "Booster", flagged)) is not None
    ]


def test_parses_all_products_and_pins_availability_counts():
    products = _parse_fixture()
    assert len(products) == 42
    counts = Counter(p.availability for p in products)
    assert counts == {Availability.IN_STOCK: 39, Availability.OUT_OF_STOCK: 3}


def test_in_stock_product_fields():
    p = _parse_fixture()[0]
    assert p.id == "11483"
    assert p.name == "1 Booster sous blister Pokémon - Méga-Évolution – Nuit Noire - FR"
    assert p.price == "8,60 €"
    assert p.availability == Availability.IN_STOCK
    # the product page (link), never the tokenised add-to-cart URL
    assert p.url.startswith(BASE + "/booster-pokemon/11483-")
    assert p.url.endswith(".html")
    assert "panier" not in p.url
    assert p.image_url.startswith(BASE + "/13814-home_default/")
    assert p.category == "Pokémon Booster"


def test_sold_out_product_fields():
    p = _parse_fixture()[-1]
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price and "\xa0" not in p.price
    assert p.url.startswith(BASE)


def test_scraper_attributes():
    assert PokemonCarte.game_hint is Game.POKEMON
    assert PokemonCarte.absence_means_unavailable is True


class StubHttp:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get_json(self, url, **kw):
        self.urls.append(url)
        assert kw["headers"]["X-Requested-With"] == "XMLHttpRequest"
        return self.pages[url]


def _row(i, in_stock=True):
    return {
        "id_product": i,
        "name": f"Pokemon {i}",
        "price": "9,99\xa0€",
        "link": f"{BASE}/booster-pokemon/{i}-x.html",
        "url": f"{BASE}/panier?add=1&id_product={i}&token=t",
        "add_to_cart_url": f"{BASE}/panier?add=1&id_product={i}" if in_stock else None,
        "cover": {"bySize": {"home_default": {"url": f"{BASE}/{i}-home_default/x.jpg"}}},
    }


def _tiles(rows, unflagged=()):
    """rendered_products: a sold-out row's tile carries the stock flag."""
    out = []
    for r in rows:
        oos = not r.get("add_to_cart_url") and r["id_product"] not in unflagged
        flag = '<li class="out_of_stock">Rupture de stock</li>' if oos else ""
        out.append(
            f'<article class="product-miniature" data-id-product="{r["id_product"]}">'
            f'<ul class="product-flags">{flag}</ul></article>'
        )
    return "".join(out)


def _page(rows, next_url=None, as_list=False, unflagged=()):
    pages = {"1": {"type": "page", "clickable": False, "url": "x"}}
    if next_url:
        pages["2"] = {"type": "next", "clickable": True, "url": next_url}
    if as_list:  # json_encode of a dense PHP array (page 2 onwards)
        pages = [{"type": "previous", "clickable": True, "url": "p"}, *pages.values()]
    return {
        "products": rows,
        "pagination": {"pages": pages},
        "rendered_products": _tiles(rows, unflagged),
    }


def _urls():
    return [f"{BASE}{path}{QUERY}" for path, _ in LISTINGS]


def test_fetch_dedupes_across_listings_one_request_each():
    u = _urls()
    # u = pokébox, starter, coffret, booster (most specific first)
    pages = {
        u[0]: _page([_row(5)]),
        u[1]: _page([_row(6)]),
        u[2]: _page([_row(2), _row(4)]),
        u[3]: _page([_row(1), _row(2), _row(3, False)]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    products = list(s.fetch())
    assert [p.id for p in products] == ["5", "6", "2", "4", "1", "3"]
    assert s.http.urls == u
    # a coffret also on the booster shelf keeps its specific type
    assert next(p for p in products if p.id == "2").category == "Pokémon Coffret"
    assert next(p for p in products if p.id == "1").category == "Pokémon Booster"


def test_page_two_followed_until_last_product_sold_out():
    u = _urls()
    p2 = u[0] + "&page=2"
    pages = {
        u[0]: _page([_row(1), _row(2)], p2),
        p2: _page([_row(3), _row(4, False)], p2 + "3"),  # sold-out tail: stop
        u[1]: _page([_row(10), _row(11, False)], p2),  # last sold out: no page 2
        u[2]: _page([_row(20)]),
        u[3]: _page([_row(30)]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    ids = [p.id for p in s.fetch()]
    assert ids == ["1", "2", "3", "4", "10", "11", "20", "30"]
    assert s.http.urls == [u[0], p2, u[1], u[2], u[3]]


def test_ignored_sort_raises():
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: _page([_row(1, False), _row(2)])}))
    with pytest.raises(RuntimeError, match="stock sort was not applied"):
        list(s.fetch())


def test_page_cap_with_orderable_tail_raises(monkeypatch):
    from sites import pokemoncarte

    monkeypatch.setattr(pokemoncarte, "MAX_PAGES", 1)
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: _page([_row(1)], u[0] + "&page=2")}))
    with pytest.raises(RuntimeError, match="page cap"):
        list(s.fetch())


def test_products_none_parsed_raises():
    u = _urls()
    row = _row(1)
    del row["link"]
    s = PokemonCarte(http=StubHttp({u[0]: _page([row])}))
    with pytest.raises(RuntimeError, match="none parsed"):
        list(s.fetch())


def test_non_listing_json_raises():
    u = _urls()
    for bad in ({"error": "x"}, ["x"], {"products": [_row(1)]}):
        s = PokemonCarte(http=StubHttp({u[0]: bad}))
        with pytest.raises(RuntimeError, match="did not return the JSON listing"):
            list(s.fetch())


def test_empty_page_raises():
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: _page([])}))
    with pytest.raises(RuntimeError, match="no products"):
        list(s.fetch())


def _rest(u, start=100):
    """Pages for the remaining grids, one orderable product each."""
    return {url: _page([_row(start + i)]) for i, url in enumerate(u)}


def test_list_shaped_pagination_on_page_two_is_followed():
    u = _urls()
    p2, p3 = u[0] + "&page=2", u[0] + "&page=3"
    pages = {
        u[0]: _page([_row(1)], p2),
        p2: _page([_row(2)], p3, as_list=True),
        p3: _page([_row(3), _row(4, False)], as_list=True),
        **_rest(u[1:]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    ids = [p.id for p in s.fetch()]
    assert ids[:4] == ["1", "2", "3", "4"]
    assert s.http.urls[:3] == [u[0], p2, p3]


def test_unrecognised_pagination_shape_raises():
    u = _urls()
    page = _page([_row(1)])
    page["pagination"]["pages"] = "x"
    s = PokemonCarte(http=StubHttp({u[0]: page}))
    with pytest.raises(RuntimeError, match="neither an object nor a list"):
        list(s.fetch())


def test_missing_add_to_cart_key_raises():
    u = _urls()
    row = _row(1)
    del row["add_to_cart_url"]
    s = PokemonCarte(http=StubHttp({u[0]: _page([row])}))
    with pytest.raises(RuntimeError, match="no add_to_cart_url key"):
        list(s.fetch())


def test_every_grid_sold_out_raises():
    u = _urls()
    pages = {url: _page([_row(i, False)]) for i, url in enumerate(u, 1)}
    s = PokemonCarte(http=StubHttp(pages))
    with pytest.raises(RuntimeError, match="no orderable product in any grid"):
        list(s.fetch())


def test_missing_rendered_products_raises():
    u = _urls()
    page = _page([_row(1)])
    del page["rendered_products"]
    s = PokemonCarte(http=StubHttp({u[0]: page}))
    with pytest.raises(RuntimeError, match="no rendered_products"):
        list(s.fetch())


def test_null_cart_url_without_stock_flag_is_unknown_not_sold_out():
    # A product with combinations: PrestaShop withholds the cart URL although
    # it is in stock, and the tile shows no "Rupture de stock" flag. It must
    # neither read sold out nor trip the sort check after a sold-out product.
    u = _urls()
    pages = {
        u[0]: _page([_row(1), _row(2, False), _row(3, False)], unflagged={3}),
        **_rest(u[1:]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    by_id = {p.id: p for p in s.fetch()}
    assert by_id["2"].availability == Availability.OUT_OF_STOCK
    assert by_id["3"].availability == Availability.UNKNOWN

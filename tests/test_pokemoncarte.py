from collections import Counter
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.pokemoncarte import LISTINGS, QUERY, PokemonCarte

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "pokemoncarte.html"
BASE = "https://www.pokemoncarte.com"


def _parse_fixture():
    scraper = PokemonCarte(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("div.product_list > div.ajax_block_product")
        if (p := scraper._parse_block(block, "Booster")) is not None
    ]


def test_parses_all_products_and_pins_availability_counts():
    products = _parse_fixture()
    assert len(products) == 18
    counts = Counter(p.availability for p in products)
    assert counts == {Availability.IN_STOCK: 10, Availability.OUT_OF_STOCK: 8}


def test_in_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "11481")
    assert p.name == "Bundle 6 Boosters - Méga-Évolution – Nuit Noire - FR"
    assert p.price == "54,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.url.startswith(BASE + "/booster-pokemon/11481-")
    assert p.image_url.startswith("https://cdn2.pokemoncarte.com/")
    assert p.category == "Pokémon Booster"


def test_sold_out_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "423")
    assert p.name == "Booster Noir & Blanc : Explosion Plasma Illustration Palkia"
    assert p.price == "30,00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_scraper_attributes():
    assert PokemonCarte.game_hint is Game.POKEMON
    assert PokemonCarte.absence_means_unavailable is True


def test_precommande_label_is_defensive():
    s = PokemonCarte(http=None)
    html = (
        '<div class="ajax_block_product"><a class="product-name" '
        'href="/booster-pokemon/5-x.html" title="X"></a>'
        '<span class="availability"><span class="label-info">Précommande</span></span>'
        '<a class="ajax_add_to_cart_button" href="/panier?add=1">c</a></div>'
    )
    p = s._parse_block(s.soup(html).select_one("div.ajax_block_product"))
    assert p.availability is Availability.PREORDER
    html = html.replace('<a class="ajax_add_to_cart_button" href="/panier?add=1">c</a>',
                        '<span class="ajax_add_to_cart_button disabled">c</span>')
    p = s._parse_block(s.soup(html).select_one("div.ajax_block_product"))
    assert p.availability is Availability.COMING_SOON


class StubHttp:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get_text(self, url, **kw):
        self.urls.append(url)
        return self.pages[url]


def _tile(i, in_stock=True):
    if in_stock:
        label = ""
        cart = '<a class="ajax_add_to_cart_button" href="/panier?add=1">c</a>'
    else:
        label = '<span class="availability"><span class="label-danger">En rupture de stock</span></span>'
        cart = '<span class="ajax_add_to_cart_button disabled">c</span>'
    return (
        f'<div class="ajax_block_product">{label}'
        f'<a class="product-name" href="{BASE}/booster-pokemon/{i}-x.html" title="Pokemon {i}">P</a>'
        f'<span class="price product-price">9,99 €</span>{cart}</div>'
    )


def _page(tiles, next_href=None):
    nxt = f'<ul><li id="pagination_next"><a href="{next_href}">s</a></li></ul>' if next_href else ""
    return f'<html><body><div class="product_list">{"".join(tiles)}</div>{nxt}</body></html>'


def _urls():
    return [f"{BASE}{path}{QUERY}" for path, _ in LISTINGS]


def test_fetch_dedupes_across_listings_one_request_each():
    u = _urls()
    # u = pokébox, starter, coffret, booster (most specific first)
    pages = {
        u[0]: _page([_tile(5)]),
        u[1]: _page([_tile(6)]),
        u[2]: _page([_tile(2), _tile(4)]),
        u[3]: _page([_tile(1), _tile(2), _tile(3, False)]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    products = list(s.fetch())
    assert [p.id for p in products] == ["5", "6", "2", "4", "1", "3"]
    assert s.http.urls == u
    # a coffret also on the booster shelf keeps its specific type
    assert next(p for p in products if p.id == "2").category == "Pokémon Coffret"
    assert next(p for p in products if p.id == "1").category == "Pokémon Booster"


def test_page_two_followed_until_last_block_sold_out():
    u = _urls()
    p2 = f"{BASE}/13-pokebox-pokemon?n=60&orderby=quantity&orderway=desc&p=2"
    pages = {
        u[0]: _page([_tile(1), _tile(2)], p2),
        p2: _page([_tile(3), _tile(4, False)], p2 + "3"),  # sold-out tail: stop
        u[1]: _page([_tile(10), _tile(11, False)], p2),  # last sold out: no page 2
        u[2]: _page([_tile(20)]),
        u[3]: _page([_tile(30)]),
    }
    s = PokemonCarte(http=StubHttp(pages))
    ids = [p.id for p in s.fetch()]
    assert ids == ["1", "2", "3", "4", "10", "11", "20", "30"]
    assert s.http.urls == [u[0], p2, u[1], u[2], u[3]]


def test_bottom_pagination_is_followed():
    u = _urls()
    p2 = u[0] + "&p=2"
    page1 = _page([_tile(1)]).replace(
        "</body>", f'<ul><li id="pagination_next_bottom"><a href="{p2}">s</a></li></ul></body>'
    )
    pages = {u[0]: page1, p2: _page([_tile(2, False)]),
             u[1]: _page([_tile(3)]), u[2]: _page([_tile(4)]), u[3]: _page([_tile(5)])}
    s = PokemonCarte(http=StubHttp(pages))
    assert [p.id for p in s.fetch()] == ["1", "2", "3", "4", "5"]


def test_ignored_sort_raises():
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: _page([_tile(1, False), _tile(2)])}))
    with pytest.raises(RuntimeError, match="stock sort was not applied"):
        list(s.fetch())


def test_page_cap_with_orderable_tail_raises(monkeypatch):
    from sites import pokemoncarte

    monkeypatch.setattr(pokemoncarte, "MAX_PAGES", 1)
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: _page([_tile(1)], u[0] + "&p=2")}))
    with pytest.raises(RuntimeError, match="page cap"):
        list(s.fetch())


def test_tiles_none_parsed_raises():
    u = _urls()
    html = _page([_tile(1)]).replace('class="product-name"', 'class="renamed"')
    s = PokemonCarte(http=StubHttp({u[0]: html}))
    with pytest.raises(RuntimeError, match="none parsed"):
        list(s.fetch())


def test_id_read_from_path_despite_fragment():
    html = _page([_tile(7)]).replace("7-x.html", "7-x.html#/21-langue-fr")
    s = PokemonCarte(http=None)
    p = s._parse_block(s.soup(html).select_one("div.ajax_block_product"), "Booster")
    assert p.id == "7"


def test_empty_page_raises():
    u = _urls()
    s = PokemonCarte(http=StubHttp({u[0]: "<html><body>502 Bad Gateway</body></html>"}))
    with pytest.raises(RuntimeError, match="no product blocks"):
        list(s.fetch())

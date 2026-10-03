from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.troll2jeux import Troll2Jeux

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "troll2jeux.html"

# Measured on the fixture (2026-10-04): 35 orderable, 12 sold out, 4 pre-orders.
IN_STOCK_COUNT = 35
OUT_OF_STOCK_COUNT = 12


def _parse_fixture():
    """Each article parsed as its own listing would: One Piece by its URL."""
    scraper = Troll2Jeux(http=None)
    soup = scraper.soup(FIXTURE.read_bytes())
    out = []
    for art in soup.select("article.js-product-miniature"):
        href = art.select_one("h3 a")["href"]
        game, word = (
            (Game.ONE_PIECE, "One Piece") if "/one-piece/" in href
            else (Game.POKEMON, "Pokémon")
        )
        if (p := scraper._parse_block(art, game, word)) is not None:
            out.append(p)
    return out


def _by_id(pid):
    return next(p for p in _parse_fixture() if p.id == pid)


def test_parses_all_products():
    products = _parse_fixture()
    assert len(products) == 51
    assert len({p.id for p in products}) == 51


def test_in_stock_booster():
    p = _by_id("10062917")
    assert p.name == "Pokémon ME04 : Chaos Ascendant Booster"
    assert p.price == "6,50 €"
    assert p.availability == Availability.IN_STOCK
    assert p.url.startswith("https://troll2jeux.com/pokemon/10062917-")
    assert p.image_url.startswith("https://troll2jeux.com/")
    assert "Pokémon" in p.category


def test_preorder():
    p = _by_id("10060087")
    assert p.name == "Peluche Pokémon : Bulbizarre"
    assert p.availability == Availability.PREORDER


def test_out_of_stock_keeps_price():
    p = _by_id("10063413")
    assert p.name == "One Piece : Starter Deck ST-32 Roronoa Zoro FR"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price
    assert p.game == Game.ONE_PIECE and p.category.startswith("One Piece")


def test_one_piece_attribution_on_real_markup():
    op = [p for p in _parse_fixture() if p.game == Game.ONE_PIECE]
    assert len(op) == 16
    assert all(p.category.startswith("One Piece") for p in op)


def test_availability_counts():
    products = _parse_fixture()
    counts = {a: sum(p.availability == a for p in products) for a in Availability}
    assert counts[Availability.PREORDER] == 4
    assert counts[Availability.IN_STOCK] == IN_STOCK_COUNT
    assert counts[Availability.OUT_OF_STOCK] == OUT_OF_STOCK_COUNT
    assert counts[Availability.UNKNOWN] == 0


def test_view_button_on_product_with_combinations_is_unknown():
    html = (
        '<article class="js-product-miniature" data-id-product="1" '
        'data-id-product-attribute="42"><div class="act_box_cart">'
        '<a class="view_button">Afficher plus</a></div></article>'
    )
    s = Troll2Jeux(http=None)
    assert s._availability(s.soup(html).select_one("article")) == Availability.UNKNOWN


def test_name_keeps_spaces_between_child_tags():
    html = (
        '<article class="js-product-miniature" data-id-product="1"><h3>'
        '<a href="https://troll2jeux.com/pokemon/1-x.html">Pokémon<span>ME05</span>Display</a>'
        "</h3></article>"
    )
    s = Troll2Jeux(http=None)
    p = s._parse_block(s.soup(html).select_one("article"), Game.POKEMON, "Pokémon")
    assert p.name == "Pokémon ME05 Display"


def test_japanese_title_kept():
    assert "(japonais)" in _by_id("10063068").name


def _page(ids, nxt=None):
    arts = "".join(
        f'<article class="js-product-miniature" data-id-product="{i}">'
        f'<h3><a href="https://troll2jeux.com/x/{i}-p-{i}.html">Produit {i}</a></h3>'
        f'<span class="price">1,00 €</span>'
        f'<div class="act_box_cart"><a class="ajax_add_to_cart_button"></a></div>'
        f"</article>"
        for i in ids
    )
    link = f'<link rel="next" href="{nxt}">' if nxt else ""
    return f"<html><head>{link}</head><body>{arts}</body></html>"


PK = "https://troll2jeux.com/10000057-pokemon?resultsPerPage=100"
PK2 = "https://troll2jeux.com/10000057-pokemon?resultsPerPage=100&page=2"
OP = "https://troll2jeux.com/10002430-one-piece?resultsPerPage=100"


def _stubbed(monkeypatch, pages):
    scraper = Troll2Jeux(http=None)
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return pages[url]

    monkeypatch.setattr(scraper, "get", fake_get)
    return scraper, calls


def test_fetch_paginates_and_attributes_games(monkeypatch):
    scraper, calls = _stubbed(
        monkeypatch, {PK: _page([1, 2], nxt=PK2), PK2: _page([3]), OP: _page([4])}
    )
    products = list(scraper.fetch())
    assert calls == [PK, PK2, OP]
    assert [p.id for p in products] == ["1", "2", "3", "4"]
    assert [p.game for p in products] == [
        Game.POKEMON, Game.POKEMON, Game.POKEMON, Game.ONE_PIECE,
    ]
    assert products[3].category.startswith("One Piece")


def test_empty_linked_page_raises(monkeypatch):
    pk2 = "https://troll2jeux.com/p2"
    scraper, _ = _stubbed(
        monkeypatch, {PK: _page([1], nxt=pk2), pk2: "<html></html>"}
    )
    with pytest.raises(RuntimeError):
        list(scraper.fetch())


def test_empty_first_page_raises(monkeypatch):
    # one game dark must not hide behind the other's products
    scraper, _ = _stubbed(monkeypatch, {PK: _page([1]), OP: "<html></html>"})
    with pytest.raises(RuntimeError):
        list(scraper.fetch())


def test_repeated_page_stops_pagination(monkeypatch):
    scraper, calls = _stubbed(
        monkeypatch,
        {PK: _page([1, 2], nxt=PK2), PK2: _page([1, 2], nxt=PK + "&page=3"), OP: _page([4])},
    )
    assert [p.id for p in scraper.fetch()] == ["1", "2", "4"]
    assert calls == [PK, PK2, OP]

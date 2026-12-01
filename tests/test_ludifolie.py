from collections import Counter
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.ludifolie import Ludifolie

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ludifolie.html"
BASE = "https://www.ludifolie.com"
LISTING = BASE + "/59-cartes-pokemon?resultsPerPage=100"


def _products():
    s = Ludifolie(http=None)
    soup = s.soup(FIXTURE.read_bytes())
    blocks = soup.select("article[data-id-product]")
    return len(blocks), [p for p in map(s._parse_block, blocks) if p]


def test_parses_every_article_and_pins_availability():
    n, products = _products()
    assert n == 18 and len(products) == 18
    assert Counter(p.availability for p in products) == {
        Availability.OUT_OF_STOCK: 12,
        Availability.IN_STOCK: 4,
        Availability.PREORDER: 2,
    }
    assert all(p.category == "Pokémon" for p in products)
    assert Ludifolie.game_hint is Game.POKEMON
    assert all(p.price and p.image_url for p in products)


def test_sold_out_product():
    _, products = _products()
    p = next(p for p in products if p.id == "24554")
    assert p.name == "Pokemon ME04 : Chaos Ascendant - 36 Boosters"
    assert p.url == BASE + "/24554-pokemon-me04-chaos-ascendant-36-boosters.html"
    assert p.price == "209,90 €"
    assert p.availability is Availability.OUT_OF_STOCK
    assert p.release is None


def test_in_stock_and_last_remaining():
    _, products = _products()
    by_id = {p.id: p for p in products}
    assert by_id["25293"].availability is Availability.IN_STOCK
    assert by_id["18168"].availability is Availability.IN_STOCK


def test_preorder_with_and_without_date():
    _, products = _products()
    by_id = {p.id: p for p in products}
    assert by_id["24456"].availability is Availability.PREORDER
    assert by_id["24456"].release == "30/10/2026"
    assert by_id["24468"].availability is Availability.PREORDER
    assert by_id["24468"].release is None


def test_unknown_class_is_unknown():
    html = (
        '<article data-id-product="1"><a class="product-miniature__title" '
        'href="/1-x.html">X</a><p class="product-miniature__stock ludi-availability '
        'ludi-availability--weird"></p></article>'
    )
    s = Ludifolie(http=None)
    p = s._parse_block(s.soup(html).select_one("article"))
    assert p.availability is Availability.UNKNOWN


class StubHttp:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get_text(self, url, **kw):
        self.urls.append(url)
        return self.pages[url]


def _page(ids, next_href=None):
    arts = "".join(
        f'<article class="js-product-miniature" data-id-product="{i}">'
        f'<a class="product-miniature__title" '
        f'href="/{i}-x.html">Pokemon {i}</a>'
        f'<div class="product-miniature__price">9,99 €</div>'
        f'<p class="product-miniature__stock ludi-availability ludi-availability--in_stock"></p>'
        f"</article>"
        for i in ids
    )
    nxt = f'<link rel="next" href="{next_href}">' if next_href else ""
    return f"<html><head>{nxt}</head><body>{arts}</body></html>"


FULL = list(range(1, 101))  # a page served at the requested size


def test_fetch_follows_next_then_stops():
    # the shop's own rel=next omits the page size; it must be carried over
    p2 = BASE + "/59-cartes-pokemon?page=2&resultsPerPage=100"
    nxt = BASE + "/59-cartes-pokemon?page=2#js-product-list"
    s = Ludifolie(http=StubHttp({LISTING: _page(FULL, nxt), p2: _page([101])}))
    assert [p.id for p in s.fetch()] == [str(i) for i in range(1, 102)]
    assert s.http.urls == [LISTING, p2]


def test_page_size_redirected_away_follows_the_shops_own_links():
    # 2026-11-30: page 1's ?resultsPerPage=100 is 302'd to the bare category
    # (24 a page) while ?page=2&resultsPerPage=100 is honoured -- forcing the
    # size onto the next link skipped 25-100 and hit an empty page (80 total).
    cat = BASE + "/59-cartes-pokemon"
    s = Ludifolie(http=StubHttp({
        LISTING: _page(range(1, 25), cat + "?page=2"),
        cat + "?page=2": _page(range(25, 49), cat + "?page=3"),
        cat + "?page=3": _page(range(49, 73), cat + "?page=4"),
        cat + "?page=4": _page(range(73, 81)),
        cat + "?page=2&resultsPerPage=100": _page([]),
    }))
    assert [p.id for p in s.fetch()] == [str(i) for i in range(1, 81)]
    assert s.http.urls == [LISTING] + [cat + f"?page={n}" for n in (2, 3, 4)]


def test_shop_links_drop_their_fragment():
    cat = BASE + "/59-cartes-pokemon"
    s = Ludifolie(http=StubHttp({
        LISTING: _page(range(1, 25), cat + "?page=2#js-product-list"),
        cat + "?page=2": _page(range(25, 30)),
    }))
    assert len(list(s.fetch())) == 29
    assert s.http.urls[-1] == cat + "?page=2"


def test_page_size_dropped_on_a_later_page_raises():
    # the reverse case: page 1 honours 100, page 2 is served at 24 and only
    # repeats page 1 -- products past 100 would vanish while the run reads green
    p2 = BASE + "/59-cartes-pokemon?page=2&resultsPerPage=100"
    nxt = BASE + "/59-cartes-pokemon?page=2"
    s = Ludifolie(http=StubHttp({LISTING: _page(FULL, nxt), p2: _page(range(25, 49))}))
    with pytest.raises(RuntimeError, match="page size was dropped"):
        list(s.fetch())


def test_fetch_stops_when_page_adds_nothing_new(caplog):
    s = Ludifolie(http=StubHttp({LISTING: _page([1, 2], LISTING)}))
    assert [p.id for p in s.fetch()] == ["1", "2"]
    assert len(s.http.urls) == 2
    assert "added no new product" in caplog.text


def test_wrong_page_size_in_next_link_is_overridden():
    p2 = BASE + "/59-cartes-pokemon?page=2&resultsPerPage=100"
    nxt = BASE + "/59-cartes-pokemon?page=2&resultsPerPage=24"
    s = Ludifolie(http=StubHttp({LISTING: _page(FULL, nxt), p2: _page([101])}))
    assert [p.id for p in s.fetch()][-1] == "101"
    assert s.http.urls == [LISTING, p2]


def test_tiles_outside_the_product_list_are_ignored():
    html = _page([1]).replace("<body>", '<body><div id="js-product-list">').replace(
        "</body>",
        '</div><section class="bestsellers">'
        '<article class="js-product-miniature" data-id-product="99">'
        '<a class="product-miniature__title" href="/99-x.html">Magic Bundle</a>'
        "</article></section></body>",
    )
    s = Ludifolie(http=StubHttp({LISTING: html}))
    assert [p.id for p in s.fetch()] == ["1"]


def test_discounted_price_is_the_price_paid():
    _, products = _products()
    discounted = [p for p in products if p.id == "25293" or p.price == "10,97 €"]
    assert any(p.price == "10,97 €" for p in discounted)


def test_label_text_fallback_when_class_renamed():
    html = (
        '<article data-id-product="1"><a class="product-miniature__title" '
        'href="/1-x.html">X</a><p class="product-miniature__stock ludi-avail--new">'
        '<span class="product-miniature__stock-label">Rupture de stock</span></p></article>'
    )
    s = Ludifolie(http=None)
    p = s._parse_block(s.soup(html).select_one("article"))
    assert p.availability is Availability.OUT_OF_STOCK


def test_empty_page_raises():
    s = Ludifolie(http=StubHttp({LISTING: _page([])}))
    with pytest.raises(RuntimeError, match="stale"):
        list(s.fetch())

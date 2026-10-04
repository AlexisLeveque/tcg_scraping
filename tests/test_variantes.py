from pathlib import Path

import pytest

from scraper.models import Availability
from sites.variantes import Variantes

FIX = Path(__file__).resolve().parent.parent / "fixtures"
LISTING = FIX / "variantes.html"
PREORDERS = FIX / "variantes_precommandes.html"


def _parse(preorder_ids=frozenset()):
    scraper = Variantes(http=None)
    soup = scraper.soup(LISTING.read_bytes())
    return [
        p
        for b in soup.select("article.product-miniature")
        if (p := scraper._parse_block(b, preorder_ids)) is not None
    ]


def test_parses_all_blocks_with_availability_counts():
    products = _parse()
    assert len(products) == 100
    assert len({p.id for p in products}) == 100
    counts = {a: sum(p.availability == a for p in products) for a in Availability}
    assert counts[Availability.IN_STOCK] == 57
    assert counts[Availability.OUT_OF_STOCK] == 43
    assert counts[Availability.PREORDER] == 0


def test_in_stock_product_fields():
    p = next(p for p in _parse() if p.id == "60790")
    assert p.name == "Pokémon - Bundle 30 ans"
    assert p.url.endswith("/60790-pokemon-bundle-30-ans-0196214145221.html")
    assert p.price == "89,90 €"
    assert "\xa0" not in p.price
    assert p.availability == Availability.IN_STOCK
    assert p.image_url == "https://www.variantes.com/60938-home_default/pokemon-bundle-30-ans.jpg"
    assert p.category == "TCG - JCC"


def test_sold_out_flag_is_out_of_stock_and_keeps_price():
    p = next(p for p in _parse() if p.id == "60538")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "49,90 €"


def test_preorder_id_makes_non_sold_out_a_preorder_but_not_sold_out():
    assert next(p for p in _parse({"60790"}) if p.id == "60790").availability == Availability.PREORDER
    # a sold-out pre-order is announced, not a plain stock-out
    assert next(p for p in _parse({"60538"}) if p.id == "60538").availability == Availability.COMING_SOON


def test_block_without_id_or_title_is_skipped():
    scraper = Variantes(http=None)
    soup = scraper.soup('<article class="product-miniature"><span class="price">1 €</span></article>')
    assert scraper._parse_block(soup.select_one("article")) is None


class StubHttp:
    """Serves listing pages by ``page`` and records every URL requested."""

    def __init__(self, pages, preorders):
        self.pages, self.preorders, self.urls = pages, preorders, []
        self.preorder_urls = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        if "/191-precommandes" in url:
            self.preorder_urls.append(url)
            return self.preorders
        page = int(url.rsplit("page=", 1)[1])
        return self.pages[min(page, len(self.pages)) - 1]


def _page(ids, nxt, flags=None):
    flags = flags or {}
    arts = "".join(
        f'<article class="product-miniature" data-id-product="{i}">'
        f'<h2 class="product-title"><a href="/{i}-x.html">Pokémon {i}</a></h2>'
        f'<span class="price">1,00\xa0€</span>'
        f'<ul class="product-flags">{flags.get(i, "")}</ul></article>'
        for i in ids
    )
    link = '<link rel="next" href="/193-x?page=2">' if nxt else ""
    return f'<html><head>{link}</head><body><div id="js-product-list">{arts}</div></body></html>'


def _scraper(pages, preorders):
    http = StubHttp(pages, preorders)
    return Variantes(http=http), http


EMPTY_PRE = '<html><div id="js-product-list"></div></html>'


def test_fetch_paginates_keeping_page_size_and_merges_preorders():
    sold = '<li class="product-flag">Epuisé</li>'
    pages = [_page(["1", "2"], True, {"2": sold}), _page(["3"], False)]
    scraper, http = _scraper(pages, _page(["3"], False))
    out = {p.id: p for p in scraper.fetch()}
    assert set(out) == {"1", "2", "3"}
    assert out["1"].availability == Availability.IN_STOCK
    assert out["2"].availability == Availability.OUT_OF_STOCK
    assert out["3"].availability == Availability.PREORDER
    listing = [u for u in http.urls if "193-" in u]
    assert len(listing) == 2 and len(http.urls) == 3
    assert all("resultsPerPage=100" in u for u in http.preorder_urls)
    assert all("resultsPerPage=100" in u for u in listing)
    assert listing[1].endswith("&page=2")


def test_fetch_stops_on_repeated_page():
    # The site answers the same page forever with a next link: no new ids -> stop.
    scraper, http = _scraper([_page(["1", "2"], True)], EMPTY_PRE)
    assert [p.id for p in scraper.fetch()] == ["1", "2"]
    assert len([u for u in http.urls if "193-" in u]) == 2


def test_empty_preorder_category_is_not_an_error():
    scraper, _ = _scraper([_page(["1"], False)], EMPTY_PRE)
    assert [p.id for p in scraper.fetch()] == ["1"]


def test_markupless_preorder_page_is_logged_not_fatal(caplog):
    scraper, _ = _scraper([_page(["1"], False)], "<html>Maintenance</html>")
    assert [p.id for p in scraper.fetch()] == ["1"]
    assert "pre-orders unread" in caplog.text


def test_preorder_only_product_is_yielded():
    # filed only under Précommandes, never in the TCG grid
    scraper, _ = _scraper([_page(["1"], False)], _page(["9"], False))
    out = {p.id: p for p in scraper.fetch()}
    assert set(out) == {"1", "9"}
    assert out["9"].availability == Availability.PREORDER


def test_sold_out_detected_by_class_whatever_the_wording():
    sold = '<li class="product-flag out_of_stock">Rupture de stock</li>'
    scraper, _ = _scraper([_page(["1"], False, {"1": sold})], EMPTY_PRE)
    assert next(scraper.fetch()).availability == Availability.OUT_OF_STOCK


def test_empty_listing_page_one_raises():
    scraper, _ = _scraper([EMPTY_PRE], EMPTY_PRE)
    with pytest.raises(RuntimeError):
        list(scraper.fetch())


def test_preorder_fixture_has_three_blocks():
    scraper = Variantes(http=None)
    soup = scraper.soup(PREORDERS.read_bytes())
    ids = [b["data-id-product"] for b in soup.select("article.product-miniature")]
    assert ids == ["59588", "59585", "59584"]

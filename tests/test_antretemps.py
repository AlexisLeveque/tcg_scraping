from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from scraper.models import Availability
from sites.antretemps import Antretemps

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def _parse(name, category="Cartes One Piece"):
    scraper = Antretemps(http=None)
    soup = scraper.soup((FIX / name).read_bytes())  # iso-8859-1: bytes
    return [
        p
        for b in soup.select("div.product_box")
        if (p := scraper._parse_block(b, category)) is not None
    ]


def test_op_page_one():
    products = _parse("antretemps_op.html")
    assert len(products) == 60
    first = products[0]
    assert first.id == "29219"
    assert first.price == "12,90 €"
    assert first.availability == Availability.IN_STOCK
    assert first.category == "Cartes One Piece"
    assert first.url.startswith("https://www.antretemps.com/")
    assert first.image_url and first.image_url.startswith("https://")


def test_promo_takes_current_price():
    p = _parse("antretemps_op.html")[36]
    assert p.price == "124,90 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert "  " not in p.name


def test_preorder_in_home_fixture():
    p = next(p for p in _parse("antretemps.html") if p.id == "30182")
    assert p.availability == Availability.PREORDER
    assert p.release == "19/10/2026"
    assert p.price == "25,90 €"


def test_preorder_sold_out_is_coming_soon():
    scraper = Antretemps(http=None)
    html = """<div class="product_box"><div class="bp" idproduit="1"></div>
    <div class="bp_etiquette_preco">Précommande</div>
    <h3 class="bp_designation"><a href="/x/">X</a></h3>
    <div class="bp_stock"><span class="articleRupture">Rupture de stock</span></div>
    <div class="add_to_cart"><a>Voir le produit</a></div></div>"""
    block = BeautifulSoup(html, "html.parser").select_one("div.product_box")
    assert scraper._parse_block(block, "c").availability == Availability.COMING_SOON


def test_pagination_counts_and_variants():
    assert len(_parse("antretemps_op_p2.html")) == 36
    assert len(_parse("antretemps_poke_p6.html", "Cartes Pokémon")) == 39
    poke = _parse("antretemps_poke.html", "Cartes Pokémon")
    assert len(poke) == 60
    assert all(p.availability != Availability.UNKNOWN for p in poke)


def test_in_stock_variant_is_orderable():
    by_id = {p.id: p for p in _parse("antretemps_op.html")}
    assert by_id["29213"].availability == Availability.IN_STOCK  # enstock variant


def test_variant_preorder_without_quick_buy_is_preorder():
    # Multi-variant tiles never show "Achat rapide"; an enstock variant is enough.
    scraper = Antretemps(http=None)
    html = """<div class="product_box"><div class="bp" idproduit="2"></div>
    <div class="bp_etiquette_preco">Précommande</div>
    <h3 class="bp_designation"><a href="/y/">Y</a></h3>
    <div class="bp_stock"><ul class="dispoArticle">
      <li class="rupture ">A</li><li class="enstock ajout">B</li></ul></div>
    <div class="add_to_cart"><a>Voir le produit</a></div></div>"""
    block = BeautifulSoup(html, "html.parser").select_one("div.product_box")
    assert scraper._parse_block(block, "c").availability == Availability.PREORDER


class _FakeHttp:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get_text(self, url, **_):
        self.calls.append(url)
        return self.pages[url]


OP = "https://www.antretemps.com/jeux-de-cartes/one-piece-c899.html"


def _scrape(pages):
    http = _FakeHttp(pages)
    scraper = Antretemps(http=http)
    products = list(scraper._scrape_listing(OP, "Cartes One Piece"))
    return products, http.calls


def test_pagination_stops_at_advertised_count():
    pages = {
        OP + "?numPage=1": (FIX / "antretemps_op.html").read_bytes(),
        OP + "?numPage=2": (FIX / "antretemps_op_p2.html").read_bytes(),
    }
    products, calls = _scrape(pages)
    assert len(products) == 96 == len({p.id for p in products})
    assert calls == [OP + "?numPage=1", OP + "?numPage=2"]


def test_ignored_numpage_fails_loudly():
    page1 = (FIX / "antretemps_op.html").read_bytes()
    with pytest.raises(RuntimeError, match="60 of 96"):
        _scrape({OP + "?numPage=1": page1, OP + "?numPage=2": page1})


def test_empty_listing_fails_loudly():
    with pytest.raises(RuntimeError, match="no products"):
        _scrape({OP + "?numPage=1": b"<html><body></body></html>"})

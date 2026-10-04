from pathlib import Path

import pytest

from scraper.classify import extract_language
from scraper.models import Availability, Game
from sites.ludotrotter import Ludotrotter

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ludotrotter.html"


def _parse_fixture(game=Game.POKEMON, word="Pokémon"):
    scraper = Ludotrotter(http=None)
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("li.product")
        if (p := scraper._parse_block(block, game, word)) is not None
    ]


def _by_id(pid):
    return next(p for p in _parse_fixture() if p.id == pid)


def test_parses_all_products_on_page():
    assert len(_parse_fixture()) == 20


def test_announced_preorder_with_price_is_coming_soon():
    p = _by_id("169876")
    assert p.name == "Display – ME06 – Règne Delta – FR – Pokémon"
    assert p.url == "https://ludotrotter.fr/produit/display-me06-regne-delta-fr-pokemon/"
    assert p.price == "214,00 €"
    assert p.availability == Availability.COMING_SOON
    assert p.game == Game.POKEMON
    # the type term survives, the shelf tags are dropped
    assert p.category.startswith("Pokémon / ")
    assert "boite-de-booster-pokemon" in p.category
    assert "precommande" not in p.category and "nouveaute" not in p.category
    assert p.language is None  # left to the core, which reads "– FR –"
    assert extract_language(p.name) == "fr"
    assert p.image_url and p.image_url.startswith("https://ludotrotter.fr/")


def test_no_price_is_none():
    p = _by_id("169879")
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_in_stock():
    p = _by_id("168823")
    assert p.price == "6,50 €"
    assert p.availability == Availability.IN_STOCK


def test_sold_out_despite_instock_class():
    p = _by_id("159545")
    assert p.price == "238,00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_sale_price_takes_ins_amount():
    assert _by_id("168123").price == "18,00 €"


def test_language_left_to_the_core():
    for pid in ("139712", "88124"):  # "– EN –" and a trailing "– EN"
        p = _by_id(pid)
        assert p.language is None
        assert extract_language(p.name) == "en"


def test_one_piece_listing_attribution():
    products = _parse_fixture(Game.ONE_PIECE, "One Piece")
    assert products and all(p.game == Game.ONE_PIECE for p in products)
    assert all(p.category.startswith("One Piece") for p in products)
    assert Ludotrotter(http=None).fetch  # LISTINGS pairs the right word with the right game
    from sites.ludotrotter import LISTINGS
    assert {(g, w) for _, g, w in LISTINGS} == {
        (Game.POKEMON, "Pokémon"), (Game.ONE_PIECE, "One Piece"),
    }


def test_preorder_open_when_tagged_and_orderable():
    scraper = Ludotrotter(http=None)
    html = (
        '<li class="product post-1 product_cat-precommandes-generale">'
        '<a class="button add_to_cart_button">Ajouter au panier</a></li>'
    )
    li = scraper.soup(html).select_one("li.product")
    assert scraper._availability(li, li["class"]) == Availability.PREORDER
    stale = scraper.soup(html.replace("precommandes-generale", "precommande-poke")).select_one("li")
    assert scraper._availability(stale, stale["class"]) == Availability.IN_STOCK


def _page(n_blocks, next_url=None):
    scraper = Ludotrotter(http=None)
    soup = scraper.soup(FIXTURE.read_bytes())
    blocks = soup.select("li.product")[:n_blocks]
    nav = (
        f'<nav class="woocommerce-pagination"><a class="next" href="{next_url}">→</a></nav>'
        if next_url else ""
    )
    return "<ul class='products'>" + "".join(str(b) for b in blocks) + "</ul>" + nav


def test_fetch_follows_next_and_stops_at_last_page():
    requested = []
    scraper = Ludotrotter(http=None)

    def fake_get(url):
        requested.append(url)
        if url.endswith("page/3/"):
            return _page(12).encode()  # last page: no next link
        n = 2 if not url.endswith("page/2/") else 3
        base = url.split("page/")[0]
        return _page(12, f"{base}page/{n}/").encode()

    scraper.get = fake_get
    products = list(scraper.fetch())
    pk = "https://ludotrotter.fr/categorie-produit/magasin/cartes/pokemon/"
    assert requested[:3] == [pk, pk + "page/2/", pk + "page/3/"]
    assert len(requested) == 6
    assert len({p.id for p in products}) == len(products) == 12 and products


def test_empty_category_fails_the_run():
    # one game dark must not hide behind the other's products
    scraper = Ludotrotter(http=None)
    op = "https://ludotrotter.fr/categorie-produit/magasin/cartes/one-piece/"
    scraper.get = lambda url: (b"<ul class='products'></ul>" if url == op else _page(12).encode())
    with pytest.raises(RuntimeError, match="no li.product"):
        list(scraper.fetch())


def test_fetch_raises_on_empty_linked_page():
    scraper = Ludotrotter(http=None)
    pk = "https://ludotrotter.fr/categorie-produit/magasin/cartes/pokemon/"
    scraper.get = lambda url: (
        _page(12, pk + "page/2/").encode() if url == pk else b"<ul class='products'></ul>"
    )
    with pytest.raises(RuntimeError, match="no li.product"):
        list(scraper.fetch())


def test_page_cap_logs_instead_of_crashing(monkeypatch, caplog):
    from sites import ludotrotter

    monkeypatch.setattr(ludotrotter, "MAX_PAGES", 2)
    scraper = Ludotrotter(http=None)
    scraper.get = lambda url: _page(12, url + "page/x/").encode()
    products = list(scraper._scrape_listing("/cat/", Game.POKEMON, "Pokémon"))
    assert products
    assert "hit the 2-page cap" in caplog.text

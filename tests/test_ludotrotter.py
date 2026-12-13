from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from scraper.models import Availability, Game
from sites.ludotrotter import Ludotrotter

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def _parse(name, game, word):
    s = Ludotrotter(http=None)
    soup = s.soup((FIX / name).read_bytes())
    return [
        p for b in soup.select("article.product-miniature")
        if (p := s._parse_block(b, game, word)) is not None
    ]


def test_pokemon_listing():
    products = _parse("ludotrotter.html", Game.POKEMON, "Pokémon")
    assert len(products) == 12
    by_id = {p.id: p for p in products}
    p = by_id["ps514"]
    assert p.name == "Pokébox - Méga Puissances - FR - Pokémon"
    assert p.url == "https://ludotrotter.com/514-pokebox-mega-puissances-fr-pokemon.html"
    assert p.price == "28,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon" and p.game == Game.POKEMON
    assert p.image_url.endswith("pokebox-mega-puissances-fr-pokemon.jpg")
    for pid in ("ps517", "ps520", "ps667"):
        assert by_id[pid].availability == Availability.OUT_OF_STOCK
    assert by_id["ps519"].price == "220,00 €"


def test_one_piece_listing():
    products = _parse("ludotrotter_one_piece.html", Game.ONE_PIECE, "One Piece")
    assert len(products) == 8
    assert all(p.availability == Availability.IN_STOCK for p in products)
    assert all(p.game == Game.ONE_PIECE and p.category == "One Piece" for p in products)
    p = next(p for p in products if p.id == "ps604")
    assert p.price == "37,00 €"


def _tile(badge, cart, badge_class="badge", prices="", pid="9"):
    btn = '<button data-button-action="add-to-cart"></button>' if cart else ""
    return BeautifulSoup(
        f'<article class="product-miniature" data-id-product="{pid}">'
        f'<ul><li class="{badge_class}">{badge}</li></ul>'
        f'<a class="product-miniature__title" href="/{pid}-x.html">X</a>'
        f'<div class="product-miniature__prices">{prices}</div>{btn}</article>',
        "html.parser",
    ).select_one("article")


def _avail(tile):
    return Ludotrotter(http=None)._parse_block(tile, Game.POKEMON, "Pokémon").availability


def test_preorder_badge_guess():
    assert _avail(_tile("Précommande", True)) == Availability.PREORDER
    assert _avail(_tile("PRECOMMANDE", False)) == Availability.COMING_SOON
    # Hyphenated / spaced wording, and outside a badge, match too.
    assert _avail(_tile("Pré-commande", True)) == Availability.PREORDER
    assert _avail(_tile("Pre commande", False)) == Availability.COMING_SOON


def test_availability_from_cart_and_sold_out_flag():
    oos = "badge out_of_stock"
    assert _avail(_tile("Rupture de stock", False, oos)) == Availability.OUT_OF_STOCK
    # Cart button on a "Rupture de stock" tile = backorder mode, i.e. a pre-order.
    assert _avail(_tile("Rupture de stock", True, oos)) == Availability.PREORDER
    # No cart button and no sold-out flag: a product with combinations, orderable.
    p = Ludotrotter(http=None)._parse_block(_tile("Neuf", False), Game.POKEMON, "Pokémon")
    assert p.availability == Availability.IN_STOCK and p.price is None


def test_price_takes_the_lowest_displayed_amount():
    sale = (
        '<div class="product-miniature__price">220,00\xa0€</div>'
        '<div class="product-miniature__discount-price">1 199,00 € 199,00\xa0€</div>'
    )
    p = Ludotrotter(http=None)._parse_block(_tile("Neuf", True, prices=sale), Game.POKEMON, "Pokémon")
    assert p.price == "199,00 €"


class _Pages:
    """Stub HttpClient: serves canned HTML per URL and records the requests."""

    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        return self.pages.get(url, "<html></html>")


def _page(ids, counter=None):
    tiles = "".join(str(_tile("Neuf", True, pid=i)) for i in ids)
    c = f'<div class="pagination__number">{counter}</div>' if counter else ""
    return f"<html><body>{tiles}{c}</body></html>"


POKE = "https://ludotrotter.com/20-cartes-a-collectionner-pokemon"
OP = "https://ludotrotter.com/19-cartes-a-collectionner-one-piece-card-game"


def test_pagination_follows_the_counter():
    http = _Pages({
        POKE: _page(range(1, 13), "Affichage 1-12 de 13 article(s)"),
        POKE + "?page=2": _page([13], "Affichage 13-13 de 13 article(s)"),
        OP: _page([50], "Affichage 1-1 de 1 article(s)"),
    })
    products = list(Ludotrotter(http=http).fetch())
    assert len(products) == 14
    assert http.urls == [POKE, POKE + "?page=2", OP]


def test_missing_counter_falls_back_on_page_size():
    http = _Pages({
        POKE: _page(range(1, 13)),          # full page, no counter
        POKE + "?page=2": _page([13]),       # short page ends it
        OP: _page([50]),
    })
    assert len(list(Ludotrotter(http=http).fetch())) == 14
    assert http.urls == [POKE, POKE + "?page=2", OP]


def test_bare_page_the_counter_promised_raises():
    http = _Pages({POKE: _page(range(1, 13), "Affichage 1-12 de 14 article(s)")})
    with pytest.raises(RuntimeError):
        list(Ludotrotter(http=http).fetch())


def test_bare_first_page_raises():
    with pytest.raises(RuntimeError):
        list(Ludotrotter(http=_Pages({})).fetch())

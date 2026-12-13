"""Offline tests for the Pika-boutique (Next.js HTML) scraper."""

from __future__ import annotations

from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import config
from scraper.filters import detect_game, is_target
from scraper.models import Availability, Game
from sites.pika_boutique import PikaBoutique

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse(fixture: str):
    scraper = PikaBoutique(http=None)
    soup = BeautifulSoup((FIXTURES / fixture).read_bytes(), "html.parser")
    return [p for a in soup.select("article") if (p := scraper._parse_block(a))]


@pytest.fixture(scope="module")
def products():
    return _parse("pika_boutique_coffrets.html") + _parse("pika_boutique_boosters.html")


def test_counts(products):
    assert len(_parse("pika_boutique_coffrets.html")) == 62
    assert len(_parse("pika_boutique_boosters.html")) == 16
    assert len({p.id for p in products}) == 78


def test_availability_counts(products):
    by = {a: sum(p.availability == a for p in products) for a in Availability}
    assert by[Availability.PREORDER] == 6
    assert by[Availability.OUT_OF_STOCK] == 8
    assert by[Availability.IN_STOCK] == 64


def test_preorder_one_piece_jp(products):
    p = next(p for p in products if p.id == "v2-display-adventure-on-kami-s-island-op-15-jap")
    assert p.name == "Display Adventure on Kami's Island (OP-15) - JAP"
    assert p.url == "https://pika-boutique.fr/produit/display-adventure-on-kami-s-island-op-15-jap"
    assert p.price == "89,80 €"
    assert p.availability == Availability.PREORDER
    assert p.category == "One Piece"
    assert p.language == "jp"
    assert p.image_url.startswith("https://pika-boutique.fr/uploads/products/")
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_sold_out_pokemon(products):
    p = next(p for p in products if p.id == "v2-etb-rivalites-destinees-ev10-defaut-de-scellage")
    assert p.price == "150,00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon"
    assert p.language == "fr"
    assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) == Game.POKEMON


def test_other_games_keep_their_own_game_word(products):
    cats = {p.category for p in products}
    assert {"Pokémon", "One Piece", "Yu-Gi-Oh!", "Riftbound"} <= cats
    for p in products:
        if p.category in ("Yu-Gi-Oh!", "Riftbound"):
            assert not is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name


def test_all_ids_prefixed_and_priced(products):
    assert all(p.id.startswith("v2-") and p.price for p in products)


def _card(button: str, badge: str = "", price: str = "1,00 €", extra: str = "") -> str:
    return (
        '<article><a aria-label="X" href="/produit/x">'
        f'<span>{badge}</span></a>{extra}<p>{price}</p>{button}</article>'
    )


def _block(html: str):
    return PikaBoutique(http=None)._parse_block(BeautifulSoup(html, "html.parser").article)


@pytest.mark.parametrize("button,badge,expected", [
    ('<button aria-label="Précommander : X">Précommander</button>', "Pré-commande", Availability.PREORDER),
    ('<button aria-label="Ajouter au panier : X">Ajouter au panier</button>', "", Availability.IN_STOCK),
    ('<button aria-label="X épuisé" disabled>Épuisé</button>', "", Availability.OUT_OF_STOCK),
    ('<button aria-label="Précommander : X" disabled>Précommander</button>', "Pré-commande", Availability.COMING_SOON),
])
def test_availability_rules(button, badge, expected):
    assert _block(_card(button, badge)).availability == expected


def test_cart_button_is_found_by_label_not_position():
    # Variant chips rendered before the cart button must not be read as it.
    chips = '<button>x1 · 12,90 €</button><button disabled title="Épuisé">x10 · 125,90 €</button>'
    sold_out = _block(_card(chips.replace("<button>", "<button disabled>", 1)
                            + '<button aria-label="X épuisé" disabled>Épuisé</button>'))
    assert sold_out.availability == Availability.OUT_OF_STOCK


def test_enabled_variant_of_a_sold_out_card_is_orderable():
    chips = ('<button disabled title="Épuisé">Flammes Blanches · 79,90 €</button>'
             '<button>Foudres Noires · 69,90 €</button>')
    p = _block(_card('<button aria-label="Bundle épuisé" disabled>Épuisé</button>' + chips,
                     price="79,90 €"))
    assert p.availability == Availability.IN_STOCK
    assert p.price == "69,90 €"


def test_unknown_enabled_button_on_a_sold_out_card():
    p = _block(_card('<button aria-label="Me prévenir : X">Me prévenir</button>',
                     extra="<p>Épuisé</p>"))
    assert p.availability == Availability.OUT_OF_STOCK


def test_promo_price_keeps_the_first_amount():
    p = _block(_card('<button aria-label="Ajouter au panier : X">Ajouter</button>',
                     price="<span>29,90\xa0€</span><span>34,90\xa0€</span>"))
    assert p.price == "29,90 €"


def test_mini_tin_fixture_price_is_the_cheapest_orderable_variant(products):
    tin = next(p for p in products if p.id == "v2-mini-tin-illumis")
    assert tin.price == "12,90 €" and tin.availability == Availability.IN_STOCK


def test_block_without_link_is_skipped():
    soup = BeautifulSoup("<article><p>nothing</p></article>", "html.parser")
    assert PikaBoutique(http=None)._parse_block(soup.article) is None


def test_fetch_two_requests_and_warns_on_short_count(monkeypatch, caplog):
    scraper = PikaBoutique(http=None)
    pages = {
        "/coffrets": (FIXTURES / "pika_boutique_coffrets.html").read_text(encoding="utf-8"),
        "/boosters": (FIXTURES / "pika_boutique_boosters.html").read_text(encoding="utf-8"),
    }
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return pages[url.replace("https://pika-boutique.fr", "")]

    monkeypatch.setattr(scraper, "get", fake_get)
    with caplog.at_level("WARNING"):
        out = list(scraper.fetch())
    assert len(calls) == 2 and len(out) == 78
    assert "capped" not in caplog.text


def test_fetch_raises_on_page_without_cards(monkeypatch):
    scraper = PikaBoutique(http=None)
    monkeypatch.setattr(scraper, "get", lambda url, **kw: "<html>Just a moment</html>")
    with pytest.raises(RuntimeError):
        list(scraper.fetch())


def test_fetch_tolerates_a_category_the_shop_emptied(monkeypatch):
    scraper = PikaBoutique(http=None)
    coffrets = (FIXTURES / "pika_boutique_coffrets.html").read_text(encoding="utf-8")
    empty = "<html><h1>Boosters</h1><p>0 produits</p></html>"
    monkeypatch.setattr(
        scraper, "get", lambda url, **kw: empty if url.endswith("/boosters") else coffrets
    )
    assert len(list(scraper.fetch())) == 62


def test_fetch_raises_when_no_card_has_a_game_logo(monkeypatch):
    scraper = PikaBoutique(http=None)
    html = (FIXTURES / "pika_boutique_boosters.html").read_text(encoding="utf-8")
    html = html.replace('src="/tcg/', 'src="/images/tcg/')
    monkeypatch.setattr(scraper, "get", lambda url, **kw: html)
    with pytest.raises(RuntimeError, match="game logo"):
        list(scraper.fetch())

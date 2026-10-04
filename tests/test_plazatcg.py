from datetime import datetime
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites import plazatcg
from sites.plazatcg import PlazaTcg

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "plazatcg.html"


def _parse(section_id, game=Game.POKEMON, label="Pokémon"):
    s = PlazaTcg(http=None)
    soup = s.soup(FIXTURE.read_bytes())
    blocks = soup.select_one(f"section#{section_id}").select("article.product-miniature")
    parsed = [s._parse_block(b, game, label) for b in blocks]
    return len(blocks), [p for p in parsed if p]


def test_pokemon_page_one():
    n, products = _parse("pokemon-p1")
    assert n == 12 and len(products) == 12
    p = next(p for p in products if p.id == "2169")
    assert p.name == "Pokemon - Duopack - Zarude - Français"
    assert p.url.startswith("https://plazatcg.com/tripack-duopack/2169-")
    assert p.price == "14,99 €"
    assert p.availability is Availability.IN_STOCK
    assert p.game is Game.POKEMON
    # the ambiguous shelf is dropped: "tripack" would count a Duopack as 3
    assert p.category == "Pokémon"
    assert p.image_url and p.release is None


def test_full_name_comes_from_alt_not_truncated_title():
    _, products = _parse("pokemon-p1")
    assert not any("..." in p.name for p in products)
    assert any(p.name.endswith("Français") and len(p.name) > 64 for p in products)


def test_sold_out_products():
    _, products = _parse("pokemon-p2-sample")
    assert len(products) == 3
    assert all(p.availability is Availability.OUT_OF_STOCK for p in products)
    assert all(p.price for p in products)


def test_promo_single_cards_dropped_sealed_kept():
    n, products = _parse("op", Game.ONE_PIECE, "One Piece")
    assert n == 12 and len(products) == 10
    assert not any(PlazaTcg._is_promo_card(p.name) for p in products)
    assert all(p.game is Game.ONE_PIECE for p in products)
    assert PlazaTcg._is_promo_card("One Piece - Carte - Magazine Vol.21")
    assert PlazaTcg._is_promo_card("Carte - One Piece – Luffy Pastèque (JP)")
    assert not PlazaTcg._is_promo_card("Pokémon - Display 36 Cartes - Français")
    assert not PlazaTcg._is_promo_card("Coffret Carte Promo - One Piece")
    assert PlazaTcg._is_promo_card("One Piece - Carte Promo - Natsucomi 2026 (JP)")
    assert PlazaTcg._is_promo_card("One Piece - Promo Card - Luffy")


def test_preorder_markup(monkeypatch):
    monkeypatch.setattr(plazatcg, "_now", lambda: datetime(2026, 10, 4))
    _, products = _parse("preorder")
    p = products[0]
    assert p.id == "2342"
    assert p.availability is Availability.PREORDER
    assert p.release == "2026-10-23 11:12:06"
    # once the limit has passed it is an ordinary product again
    monkeypatch.setattr(plazatcg, "_now", lambda: datetime(2026, 11, 1))
    _, products = _parse("preorder")
    assert products[0].availability is Availability.IN_STOCK


def test_unavailable_button_is_not_unknown():
    html = (
        '<article class="product-miniature" data-id-product="9">'
        '<a class="product-thumbnail" href="https://plazatcg.com/display/9-x.html">'
        '<img alt="Pokemon - Display - Français" src="/i.jpg"></a>'
        '<a class="btn unavailable">INDISPONIBLE</a></article>'
    )
    s = PlazaTcg(http=None)
    p = s._parse_block(s.soup(html).select_one("article"), Game.POKEMON, "Pokémon")
    assert p.availability is Availability.OUT_OF_STOCK
    assert p.category == "Pokémon display"


def test_availability_matrix():
    a = PlazaTcg._availability
    assert a(True, True, False) is Availability.COMING_SOON
    assert a(True, False, True) is Availability.PREORDER
    assert a(False, True, False) is Availability.OUT_OF_STOCK
    assert a(False, False, True) is Availability.IN_STOCK
    assert a(False, False, False) is Availability.UNKNOWN


class StubHttp:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get_text(self, url, **kw):
        self.urls.append(url)
        return self.pages[url]


def _page(ids, next_link):
    arts = "".join(
        f'<article class="product-miniature" data-id-product="{i}">'
        f'<a class="product-thumbnail" href="https://plazatcg.com/displays/{i}-x.html">'
        f'<img alt="Pokemon - Display {i} - Français" src="/i.jpg"></a>'
        f'<div class="product-price-and-shipping"><span class="price">9,99 €</span></div>'
        f'<button class="add-to-cart">Ajouter</button></article>'
        for i in ids
    )
    nxt = '<a class="next js-search-link" rel="next" href="?page=2">n</a>' if next_link else ""
    return f"<html><body>{arts}{nxt}</body></html>"


def test_fetch_paginates_until_no_next_link():
    base = "https://plazatcg.com"
    pages = {
        base + "/3-pokemon": _page([1, 2], True),
        base + "/3-pokemon?page=2": _page([3], False),
        base + "/5-one-piece": _page([4], False),
    }
    s = PlazaTcg(http=StubHttp(pages))
    products = list(s.fetch())
    assert [p.id for p in products] == ["1", "2", "3", "4"]
    assert [p.game for p in products] == [Game.POKEMON] * 3 + [Game.ONE_PIECE]
    assert len(s.http.urls) == 3


def test_empty_category_fails_the_run():
    # one game dark must not hide behind the other's products
    base = "https://plazatcg.com"
    pages = {base + "/3-pokemon": _page([1], False), base + "/5-one-piece": _page([], False)}
    s = PlazaTcg(http=StubHttp(pages))
    with pytest.raises(RuntimeError, match="no products on .*5-one-piece"):
        list(s.fetch())


def test_empty_linked_page_raises():
    base = "https://plazatcg.com"
    pages = {base + "/3-pokemon": _page([1], True), base + "/3-pokemon?page=2": _page([], False)}
    s = PlazaTcg(http=StubHttp(pages))
    with pytest.raises(RuntimeError):
        list(s.fetch())


def test_disabled_next_link_stops():
    base = "https://plazatcg.com"
    disabled = _page([1], False).replace(
        "</body>", '<a class="next js-search-link disabled" rel="next">n</a></body>'
    )
    pages = {base + "/3-pokemon": disabled, base + "/5-one-piece": _page([2], False)}
    s = PlazaTcg(http=StubHttp(pages))
    list(s.fetch())
    assert len(s.http.urls) == 2

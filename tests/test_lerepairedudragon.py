from datetime import date
from pathlib import Path

import pytest

import config
from scraper.filters import is_target
from scraper import dates_fr
from scraper.models import Availability, Game
from sites.lerepairedudragon import LeRepaireDuDragon

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _blocks(name):
    s = LeRepaireDuDragon(http=None)
    soup = s.soup((FIXTURES / f"lerepairedudragon_{name}.html").read_bytes())
    return s, soup.select("ul.product_list > li.ajax_block_product")


def _parse(name, game=Game.POKEMON, label="Pokémon"):
    s, blocks = _blocks(name)
    return len(blocks), [p for b in blocks if (p := s._parse_block(b, game, label))]


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: date(2026, 10, 4))


def _counts(products):
    out = {}
    for p in products:
        out[p.availability] = out.get(p.availability, 0) + 1
    return out


def test_pokemon_page_one():
    n, products = _parse("pokemon_p1")
    assert n == 24 and len(products) == 24
    p = next(p for p in products if p.id == "173707")
    assert p.name == "Display Méga-Évolution : Nuit Noire (ME05) - Pokémon"
    assert p.url.startswith("https://www.lerepairedudragon.fr/pokemon/173707-")
    assert p.price == "229.90 €"
    assert p.availability is Availability.IN_STOCK
    assert p.game is Game.POKEMON
    assert p.category == "Pokémon"
    assert p.image_url and p.release is None
    assert not any("..." in p.name for p in products)
    assert _counts(products) == {Availability.IN_STOCK: 24}


def test_pokemon_page_two_sold_out():
    n, products = _parse("pokemon_p2")
    assert n == 1 and len(products) == 1
    assert products[0].availability is Availability.OUT_OF_STOCK
    assert products[0].price == "15.00 €"


def test_one_piece_dates_sold_out_and_tournament_left_to_core():
    n, products = _parse("onepiece", Game.ONE_PIECE, "One Piece")
    assert n == 15 and len(products) == 15
    assert all(p.game is Game.ONE_PIECE for p in products)
    tournament = [p for p in products if p.name.startswith("Tournoi")]
    assert len(tournament) == 1
    assert not is_target(tournament[0], config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    products = [p for p in products if p not in tournament]
    assert _counts(products) == {
        Availability.IN_STOCK: 11,
        Availability.OUT_OF_STOCK: 3,
    }
    kid = next(p for p in products if "ST36" in p.name)
    assert kid.availability is Availability.IN_STOCK  # date 31/07/26 is past
    assert kid.release == "2026-07-31"
    assert kid.price == "20.90 €"
    sabo = next(p for p in products if "ST35" in p.name)
    assert sabo.availability is Availability.OUT_OF_STOCK
    assert kid.category == "One Piece decks-one-piece-tcg"


def test_future_from_date_is_preorder(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: date(2026, 7, 1))
    _, products = _parse("onepiece", Game.ONE_PIECE, "One Piece")
    pre = [p for p in products if p.availability is Availability.PREORDER]
    assert len(pre) == 3 and all(p.release == "2026-07-31" for p in pre)


def test_preorder_wording():
    n, products = _parse("preorder", Game.OTHER, "Yu-Gi-Oh!")
    assert n == 7 and len(products) == 7
    assert all(p.availability is Availability.PREORDER for p in products)
    assert products[0].release == "9 DÉCEMBRE 2026"
    assert products[2].release == "2 Décembre 2026"


def test_sold_out_precommande_is_coming_soon():
    a = LeRepaireDuDragon._availability
    assert a("Display X", "Actuellement Indisponible", True) == (Availability.OUT_OF_STOCK, None)
    assert a("Display X (Précommande)", "Actuellement Indisponible", True) == (
        Availability.COMING_SOON, None,
    )
    assert a("Display X", "Précommande disponible le 2 Décembre 2026", True)[0] is (
        Availability.COMING_SOON
    )


def test_orderable_preorder_title_and_dates():
    a = LeRepaireDuDragon._availability
    assert a("Display X - Précommande - Pokémon", "Disponible", False)[0] is Availability.PREORDER
    assert a("Display X", "Précommande disponible le 1er décembre 2026", False) == (
        Availability.PREORDER, "1er décembre 2026",
    )
    # an impossible date does not hide the pre-order wording
    assert a("Display X", "Précommande - Disponible à partir du 31/06/26", False)[0] is (
        Availability.PREORDER
    )
    # a past date wins over a stale title word
    assert a("Display X (Précommande)", "Disponible à partir du 01/09/26", False) == (
        Availability.IN_STOCK, "2026-09-01",
    )


def test_accessory_segment_in_category():
    _, products = _parse("pokemon_p2")
    assert products[0].category == "Pokémon accessoires-pokemon"


def test_name_never_from_truncated_text():
    s = LeRepaireDuDragon(http=None)
    html = (
        '<li class="ajax_block_product"><a class="product_img_link" title="Full Name - Pokémon">'
        '<img src="/i.jpg" alt="Full Name - Pokémon"></a><div class="right-block">'
        '<a class="product-name" href="/pokemon/5-x.html?q=1#/1-fr">Full...</a></div></li>'
    )
    p = s._parse_block(s.soup(html).select_one("li"), Game.POKEMON, "Pokémon")
    assert p.name == "Full Name - Pokémon" and p.id == "5"
    bare = html.replace(' title="Full Name - Pokémon"', "").replace(' alt="Full Name - Pokémon"', "")
    assert s._parse_block(s.soup(bare).select_one("li"), Game.POKEMON, "Pokémon") is None


def test_fetch_raises_when_tiles_do_not_parse():
    s = LeRepaireDuDragon(http=None)
    s.get = lambda url: _page([1]).replace(b'class="product-name"', b'class="renamed"')
    with pytest.raises(RuntimeError, match="none parsed"):
        list(s.fetch())


def _page(ids, next_href=None):
    items = "".join(
        f'<li class="ajax_block_product"><div class="right-block">'
        f'<a class="button ajax_add_to_cart_button" href="/c?add={i}"></a>'
        f'<a class="product-name" href="/pokemon/{i}-x.html" title="Display {i} - Pokémon">D</a>'
        f'<div class="content_price"><span class="price">5.00€</span></div>'
        f'<span class="availability"><span class="available-now">Disponible</span></span>'
        f"</div></li>"
        for i in ids
    )
    nav = (
        f'<ul class="pagination"><li class="pagination_next"><a href="{next_href}" rel="next">N</a></li></ul>'
        if next_href
        else '<ul class="pagination"><li class="disabled pagination_next"><span>N</span></li></ul>'
    )
    return f'<ul class="product_list">{items}</ul>{nav}'.encode()


def test_fetch_paginates_and_covers_both_listings():
    requested = []
    base = "https://www.lerepairedudragon.fr"

    def fake_get(url):
        requested.append(url)
        if url.endswith("/1920-pokemon"):
            return _page([1, 2], "/1920-pokemon?p=2")
        if url.endswith("?p=2"):
            return _page([3])
        return _page([10])

    s = LeRepaireDuDragon(http=None)
    s.get = fake_get
    products = list(s.fetch())
    assert requested == [
        base + "/1920-pokemon", base + "/1920-pokemon?p=2", base + "/2093-one-piece-card-game",
    ]
    assert [p.id for p in products] == ["1", "2", "3", "10"]
    assert [p.game for p in products] == [Game.POKEMON] * 3 + [Game.ONE_PIECE]


def test_fetch_stops_when_next_page_repeats_page_one():
    requested = []

    def fake_get(url):
        requested.append(url)
        return _page([1, 2], "/1920-pokemon?p=2")  # out-of-range p=N serves page 1

    s = LeRepaireDuDragon(http=None)
    s.get = fake_get
    products = list(s.fetch())
    # Pokémon: page 1 + the repeated page, then stop; One Piece: page 1 only.
    assert len(requested) == 3
    assert [p.id for p in products] == ["1", "2"]


def test_fetch_page_cap_logs_listing_url(caplog):
    n = [0]

    def fake_get(url):
        n[0] += 1
        return _page([n[0]], f"/1920-pokemon?p={n[0] + 1}")

    s = LeRepaireDuDragon(http=None)
    s.get = fake_get
    with caplog.at_level("WARNING"):
        list(s.fetch())
    assert "page cap" in caplog.text and "/1920-pokemon?p=" in caplog.text


def test_fetch_raises_on_empty_first_page():
    s = LeRepaireDuDragon(http=None)
    base = "https://www.lerepairedudragon.fr"
    s.get = lambda url: (
        b'<ul class="product_list"></ul>' if url == base + "/2093-one-piece-card-game"
        else _page([1])
    )
    with pytest.raises(RuntimeError, match="2093-one-piece-card-game"):
        list(s.fetch())

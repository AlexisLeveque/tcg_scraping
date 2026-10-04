from collections import Counter
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.lacryptedujeu import LaCrypteDuJeu

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "lacryptedujeu.html"


def _parse_fixture():
    scraper = LaCrypteDuJeu(http=None)
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for li in soup.select("ul.product_list > li.ajax_block_product")
        if (p := scraper._parse_block(li)) is not None
    ]


def test_parses_all_products():
    products = _parse_fixture()
    assert len(products) == 7
    assert len({p.id for p in products}) == 7


def test_fields_use_full_title_not_truncated_text():
    p = next(p for p in _parse_fixture() if p.id == "20098")
    assert p.name == "Coffret detective pikachu - mewtwo GX"
    assert p.price == "30,00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon jeux-de-cartes"
    assert p.url == (
        "https://www.lacryptedujeu.fr/fr/jeux-de-cartes/"
        "20098-coffret-detective-pikachu-mewtwo-gx-820650550997.html"
    )
    assert p.image_url.endswith("coffret-detective-pikachu-mewtwo-gx.jpg")
    assert any(p.name == "Pack 3 boosters Pokémon Soleil & Lune 5 Ultra-Prisme"
               for p in _parse_fixture())


def test_availability_counts_pinned():
    counts = Counter(p.availability for p in _parse_fixture())
    assert counts == {Availability.OUT_OF_STOCK: 7}


def test_game_hint_and_game_left_to_core():
    assert LaCrypteDuJeu.game_hint == Game.POKEMON
    # left at the default for the runner to fill from game_hint / detect_game
    assert all(p.game == Game.OTHER for p in _parse_fixture())


def _tile(schema=None, label=None, cart="a"):
    link = f'<link itemprop="availability" href="https://schema.org/{schema}"/>' if schema else ""
    lab = f'<span class="availability"><span class="{label[0]}">{label[1]}</span></span>' if label else ""
    if cart == "a":
        btn = '<a class="button ajax_add_to_cart_button btn" href="?add=1">x</a>'
    elif cart == "span":
        btn = '<span class="button ajax_add_to_cart_button btn disabled">x</span>'
    else:
        btn = ""
    return LaCrypteDuJeu(http=None).soup(f"<li>{link}{btn}{lab}</li>").select_one("li")


@pytest.mark.parametrize(
    "tile, expected",
    [
        (_tile(schema="InStock"), Availability.IN_STOCK),
        (_tile(schema="OutOfStock"), Availability.OUT_OF_STOCK),
        (_tile(schema="LimitedAvailability"), Availability.IN_STOCK),
        # the real PS 1.6 pre-order shape: schema InStock + précommande label
        (_tile(schema="InStock", label=("label-warning", "Précommande")), Availability.PREORDER),
        (_tile(schema="InStock", label=("label-warning", "Précommande"), cart="span"),
         Availability.COMING_SOON),
        (_tile(label=("label-success", "Disponible")), Availability.IN_STOCK),
        (_tile(label=("label-success", "Disponible"), cart="span"), Availability.UNKNOWN),
        (_tile(label=("label-danger", "Rupture de stock"), cart="span"), Availability.OUT_OF_STOCK),
        (_tile(label=("label-warning", "Bientôt")), Availability.UNKNOWN),
        # listed, but no availability, no label, no cart: not orderable yet
        (_tile(cart=None), Availability.COMING_SOON),
    ],
)
def test_availability_mapping(tile, expected):
    assert LaCrypteDuJeu._availability(tile) == expected


def test_fetch_single_page_with_stub_http():
    html = FIXTURE.read_bytes()
    scraper = LaCrypteDuJeu(http=None)
    requested = []
    scraper.get = lambda url, **kw: requested.append(url) or html
    products = list(scraper.fetch())
    assert requested == ["https://www.lacryptedujeu.fr/fr/47-pokemon"]
    assert len(products) == 7


def test_fetch_follows_pagination_next_and_stops_on_repeated_page():
    # this theme has no link[rel=next]: PS 1.6's li#pagination_next is followed
    html = FIXTURE.read_bytes().replace(
        b'id="pagination" class="pagination clearfix">',
        b'id="pagination" class="pagination clearfix"><ul><li id="pagination_next">'
        b'<a href="https://www.lacryptedujeu.fr/fr/47-pokemon?p=2">Suivant</a></li></ul>',
        1,
    )
    assert html != FIXTURE.read_bytes()
    scraper = LaCrypteDuJeu(http=None)
    requested = []
    scraper.get = lambda url, **kw: requested.append(url) or html
    products = list(scraper.fetch())
    assert len(requested) == 2  # page 2 repeats page 1 -> stop
    assert len(products) == 7


def test_empty_listing_fails_the_run():
    scraper = LaCrypteDuJeu(http=None)
    scraper.get = lambda url, **kw: "<html><body></body></html>"
    with pytest.raises(RuntimeError, match="no products"):
        list(scraper.fetch())


def test_counter_mismatch_is_logged(caplog):
    html = FIXTURE.read_bytes().replace(b"Il y a 7 produits", b"Il y a 19 produits")
    scraper = LaCrypteDuJeu(http=None)
    scraper.get = lambda url, **kw: html
    assert len(list(scraper.fetch())) == 7
    assert "lists 19 products but 7 were read" in caplog.text


def test_tiles_that_all_fail_to_parse_fail_the_run():
    html = FIXTURE.read_bytes().replace(b'class="product-name"', b'class="renamed"')
    scraper = LaCrypteDuJeu(http=None)
    scraper.get = lambda url, **kw: html
    with pytest.raises(RuntimeError, match="none parsed"):
        list(scraper.fetch())

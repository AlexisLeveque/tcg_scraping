from datetime import date
from pathlib import Path

import pytest
import requests

import sites.lesdesgivres as ldg

from scraper.models import Availability, Game
from sites.lesdesgivres import LesDesGivres

FIX = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = (FIX / "lesdesgivres_pokemon.html").read_bytes()
ONE_PIECE = (FIX / "lesdesgivres_one_piece.html").read_bytes()
PRODUCT = (FIX / "lesdesgivres_product.html").read_bytes()


class StubHttp:
    def __init__(self, fail_product=False, missing=()):
        self.urls = []
        self.fail_product = fail_product
        self.missing = missing

    def get_text(self, url, **kw):
        self.urls.append(url)
        if url.endswith("/cartes-jcc/pokemon/"):
            return POKEMON
        if url.endswith("/cartes-jcc/one-piece/"):
            return ONE_PIECE
        if self.fail_product:
            raise RuntimeError("boom")
        if any(url.endswith(m) for m in self.missing):
            resp = requests.Response()
            resp.status_code = 404
            raise requests.HTTPError("404", response=resp)
        return PRODUCT


def _listing(data, game, label):
    s = LesDesGivres(http=None)
    soup = s.soup(data)
    return [s._parse_block(b, game, label) for b in soup.select("article.prod__article")]


def test_parse_listings():
    pk = _listing(POKEMON, Game.POKEMON, "Pokemon")
    assert [p.id for p in pk] == ["1791", "1678"]
    assert pk[0].name == "Pokémon - Pack 2 boosters août 2026 - Zarude"
    assert pk[0].url == "https://www.les-des-givres.fr/pokemon-pack-2-boosters-aout-2026-zarude"
    assert pk[0].price == "13,00 €"
    assert pk[0].category == "Pokemon" and pk[0].game is Game.POKEMON
    assert pk[0].image_url.startswith("https://media.cdnws.com/")
    assert pk[1].price == "45,00 €"
    op = _listing(ONE_PIECE, Game.ONE_PIECE, "One Piece")
    assert len(op) == 1 and op[0].id == "1741" and op[0].price == "165,00 €"


def test_product_page_out_of_stock():
    s = LesDesGivres(http=None)
    p = _listing(ONE_PIECE, Game.ONE_PIECE, "One Piece")[0]
    s._apply_detail(p, s.soup(PRODUCT))
    assert p.availability is Availability.OUT_OF_STOCK
    # "réception le 28/08/2026" lives in the page body, not the ld+json summary
    assert p.release == "28/08/2026"


def test_in_stock_with_future_reception_is_preorder(monkeypatch):
    s = LesDesGivres(http=None)
    html = PRODUCT.replace(b"schema.org/OutOfStock", b"schema.org/InStock")
    assert html != PRODUCT
    p = _listing(ONE_PIECE, Game.ONE_PIECE, "One Piece")[0]
    monkeypatch.setattr(ldg, "_today", lambda: date(2026, 8, 1))
    s._apply_detail(p, s.soup(html))
    assert p.availability is Availability.PREORDER
    monkeypatch.setattr(ldg, "_today", lambda: date(2026, 9, 1))
    s._apply_detail(p, s.soup(html))
    assert p.availability is Availability.IN_STOCK


@pytest.mark.parametrize(
    "schema,expected",
    [
        ("https://schema.org/InStock", Availability.IN_STOCK),
        ("https://schema.org/OutOfStock", Availability.OUT_OF_STOCK),
        ("https://schema.org/PreOrder", Availability.PREORDER),
        ("https://schema.org/SoldOut", Availability.OUT_OF_STOCK),
        ("https://schema.org/LimitedAvailability", Availability.IN_STOCK),
        ("https://schema.org/BackOrder", Availability.PREORDER),
        ("", Availability.UNKNOWN),
    ],
)
def test_availability_mapping(schema, expected):
    assert LesDesGivres._availability(schema, None) is expected


def test_fetch_with_stub_http():
    s = LesDesGivres(http=StubHttp())
    products = list(s.fetch())
    assert [p.id for p in products] == ["1791", "1678", "1741"]
    assert len(s.http.urls) == 5  # 2 listings + 1 page per product
    assert all(p.availability is Availability.OUT_OF_STOCK for p in products)
    assert products[2].game is Game.ONE_PIECE


def test_product_page_failure_raises():
    s = LesDesGivres(http=StubHttp(fail_product=True))
    with pytest.raises(RuntimeError):
        list(s.fetch())


def test_dead_product_link_is_skipped_not_fatal():
    s = LesDesGivres(http=StubHttp(missing=("aout-2026-zarude",)))
    products = list(s.fetch())
    assert [p.id for p in products] == ["1678", "1741"]


def test_no_plugin_side_language():
    # "(EN)" in a title is read by the core; the plugin no longer guesses.
    assert all(p.language is None for p in _listing(ONE_PIECE, Game.ONE_PIECE, "One Piece"))

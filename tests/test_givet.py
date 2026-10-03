from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.givet import MAX_PAGES, Givet

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
# Odoo 18 theme, captured live 2026-10-03 (20 tiles a page, /page/N pager).
POKEMON_FIXTURE = FIXTURES / "givet.html"  # Pokémon page 1 of 3
LAST_PAGE_FIXTURE = FIXTURES / "givet_last_page.html"  # Pokémon page 3 of 3
ONE_PIECE_FIXTURE = FIXTURES / "givet_one_piece.html"  # One Piece page 1 of 2
PREORDER_TAG_FIXTURE = FIXTURES / "givet_preorder_tag.html"  # /shop?tags=4

POKEMON_PATH = "/shop/category/jeux-de-cartes-a-collectionner-pokemon-20"


def _soup(fixture: Path):
    return Givet(http=None).soup(fixture.read_text(encoding="utf-8"))


def _parse_fixture(fixture: Path, game: Game):
    scraper = Givet(http=None)  # _parse_block doesn't touch the network
    return [
        p
        for block in _soup(fixture).select("div.oe_product")
        if (p := scraper._parse_block(block, game)) is not None
    ]


def test_parses_every_tile_on_the_new_theme():
    # The Odoo 18 redesign made the old td.oe_product selector match nothing:
    # 0 products, silently, for six weeks.
    assert len(_parse_fixture(POKEMON_FIXTURE, Game.POKEMON)) == 20
    assert len(_parse_fixture(LAST_PAGE_FIXTURE, Game.POKEMON)) == 15
    assert len(_parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)) == 20


def test_ids_match_the_pre_redesign_state():
    """The id is still the product.template id ending the URL, so the products
    recorded under the old theme (7704, 7646, …) keep their dedup history."""
    products = {p.id: p for p in _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)}
    assert {"7704", "7703", "7697", "7652", "7647"} <= products.keys()
    # The audit's missing 30th-anniversary / Pokébox sealed products.
    assert {"7963", "7962", "7964", "7885", "7884", "7883", "7882", "7881",
            "7839", "7838", "7837"} <= products.keys()


def test_in_stock_product_fields():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "7839")
    assert p.name == "Pokémon : Pokébox Méga-Darkrai-ex"
    assert p.url.startswith(
        "https://www.givet-jouer.com/shop/jeux-de-cartes-a-collectionner-pokemon-20/"
    )
    assert p.url.endswith("-7839")
    assert p.price == "28,15 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.image_url is not None
    assert p.image_url.startswith("https://www.givet-jouer.com/web/image/product.product/7839/")


def test_no_cart_button_is_out_of_stock():
    """The wishlist heart is on every tile; only the cart button means orderable."""
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "7883")
    assert p.name == "Pokémon - 30ème anniversaire : Coffret Dresseur D'élite (ETB)"
    assert p.price == "64,99 €"
    assert p.availability == Availability.OUT_OF_STOCK
    # A non-pre-order ribbon ("Nouveauté") changes nothing.
    p = next(p for p in products if p.id == "7963")
    assert p.availability == Availability.OUT_OF_STOCK
    p = next(p for p in products if p.id == "7962")
    assert p.availability == Availability.IN_STOCK


def test_one_piece_product():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "7006")
    assert p.name == "Coffret découverte One Piece: Apprenez Ensemble"
    assert p.price == "39,99 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_preorder_ribbon_split_open_vs_announced():
    """Ribbon "Précommande" + cart button = open (PREORDER); without the cart
    button it is merely announced (COMING_SOON), the transition that must later
    fire PREORDER_OPEN."""
    products = {p.id: p for p in _parse_fixture(PREORDER_TAG_FIXTURE, Game.OTHER)}
    assert products["7945"].availability == Availability.PREORDER
    assert products["7939"].availability == Availability.PREORDER
    assert products["7574"].availability == Availability.COMING_SOON
    assert products["7651"].availability == Availability.COMING_SOON
    # Tagged pre-order in the backend but no ribbon, cart present -> IN_STOCK.
    assert products["7607"].availability == Availability.IN_STOCK


def test_pager_next_page_detection():
    assert Givet._has_page(_soup(POKEMON_FIXTURE), POKEMON_PATH, 2)
    # The last page still renders "Suivant", but without an href.
    assert not Givet._has_page(_soup(LAST_PAGE_FIXTURE), POKEMON_PATH, 4)


class _FakeHttp:
    """Serves fixtures by URL; records what was asked for."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages
        self.calls: list[str] = []

    def get_text(self, url, **_):
        self.calls.append(url)
        return self.pages.get(url, "<html><body></body></html>")


def test_fetch_walks_the_pager_and_stops_on_the_last_page():
    base = "https://www.givet-jouer.com"
    op = "/shop/category/jeux-de-cartes-a-collectionner-one-piece-313"
    http = _FakeHttp({
        base + POKEMON_PATH: POKEMON_FIXTURE.read_text(encoding="utf-8"),
        base + POKEMON_PATH + "/page/2": POKEMON_FIXTURE.read_text(encoding="utf-8"),
        base + POKEMON_PATH + "/page/3": LAST_PAGE_FIXTURE.read_text(encoding="utf-8"),
        base + op: LAST_PAGE_FIXTURE.read_text(encoding="utf-8"),
    })
    products = list(Givet(http=http).fetch())
    assert http.calls == [
        base + POKEMON_PATH,
        base + POKEMON_PATH + "/page/2",
        base + POKEMON_PATH + "/page/3",
        base + op,
    ]
    assert len(products) == 20 + 20 + 15 + 15
    assert MAX_PAGES >= 3


def test_empty_first_page_raises():
    """A redesign that empties the listing must alarm, not yield nothing."""
    with pytest.raises(ValueError, match="no products on the first page"):
        list(Givet(http=_FakeHttp({})).fetch())

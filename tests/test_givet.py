from pathlib import Path

from scraper.models import Availability, Game
from sites.givet import Givet

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES / "givet.html"
ONE_PIECE_FIXTURE = FIXTURES / "givet_one_piece.html"
PREORDER_TAG_FIXTURE = FIXTURES / "givet_preorder_tag.html"


def _parse_fixture(fixture: Path, game: Game):
    scraper = Givet(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(fixture.read_text(encoding="utf-8"))
    return [
        p
        for block in soup.select("td.oe_product")
        if (p := scraper._parse_block(block, game)) is not None
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    assert len(products) == 34


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    assert len(products) == 14


def test_in_stock_product_fields():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "7604")
    assert p.name == "Pokémon : Coffret Premium Mega-Amphinobi-Ex (8 boosters)"
    assert p.url == (
        "https://www.givet-jouer.com/shop/"
        "pokprejui26-pokemon-coffret-premium-mega-amphinobi-ex-8-boosters-7604?category=20"
    )
    assert p.price == "53,99 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.image_url is not None
    assert p.image_url.startswith("https://www.givet-jouer.com/web/image/product.template/7604/")


def test_out_of_stock_product_no_cart_button():
    """Sold-out product: ribbon empty/other, no cart button -> OUT_OF_STOCK."""
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "6331")
    assert p.name == "Pokémon ME01 - Méga-Évolution : Display (36 boosters)"
    assert p.price == "235,00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_one_piece_out_of_stock_product():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "4918")
    assert p.name == "One Piece : OP10 - Sang Royal - Booster FR"
    assert p.price == "5,99 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_preorder_tag_split_open_vs_announced():
    """Fixture proving the ribbon+cart mechanism (site-wide ?tags=4 sample).

    Products with ribbon == "Précommande": those with a cart button are
    orderable now (PREORDER, open), those without are merely announced
    (COMING_SOON) — this is the transition that must later fire
    PREORDER_OPEN when a pre-order actually opens.
    """
    products = _parse_fixture(PREORDER_TAG_FIXTURE, Game.OTHER)

    # cart button absent -> announced, not yet orderable
    p = next(p for p in products if p.id == "7496")
    assert p.name == "Star Wars Unlimited : Cendres de l'Empire - Boîte Avant-Première FR"
    assert p.price == "29,99 €"
    assert p.availability == Availability.COMING_SOON

    p = next(p for p in products if p.id == "7249")
    assert p.availability == Availability.COMING_SOON

    p = next(p for p in products if p.id == "7223")
    assert p.availability == Availability.COMING_SOON

    # cart button present -> pre-order open, orderable now
    p = next(p for p in products if p.id == "7104")
    assert p.name == "ERA : Saison 1 - Booster FR"
    assert p.availability == Availability.PREORDER

    p = next(p for p in products if p.id == "7512")
    assert p.name == "Star Wars Unlimited - Game Mat : Cad Bane"
    assert p.availability == Availability.PREORDER

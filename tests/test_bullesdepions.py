from pathlib import Path

from scraper.models import Availability
from sites.bullesdepions import BullesDePions

FIXTURE_POKEMON = Path(__file__).resolve().parent.parent / "fixtures" / "bullesdepions.html"
FIXTURE_ONE_PIECE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "bullesdepions_one_piece.html"
)


def _parse_fixture(path: Path, category: str):
    scraper = BullesDePions(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("div.sub-container-list-products")
        if (p := scraper._parse_block(block, category)) is not None
    ]


def test_parses_all_pokemon_products_on_page():
    products = _parse_fixture(FIXTURE_POKEMON, "TCG - Pokémon")
    assert len(products) == 20


def test_parses_all_one_piece_products_on_page():
    products = _parse_fixture(FIXTURE_ONE_PIECE, "TCG - One Piece")
    assert len(products) == 24


def test_in_stock_product_fields():
    """Active add-to-cart form -> IN_STOCK, raw price kept as-is (incl. nbsp)."""
    products = _parse_fixture(FIXTURE_POKEMON, "TCG - Pokémon")
    p = next(p for p in products if p.id == "196214141674")
    assert p.name == "POKEBOX Q3 2026"
    assert p.price == "29,99\xa0€"
    assert p.availability == Availability.IN_STOCK
    assert p.release is None
    assert p.category == "TCG - Pokémon"
    assert p.url == "https://www.bullesdepions.fr/product/show/196214141674/pokebox-q3-2026"
    assert p.image_url == "https://www.bullesdepions.fr/media/cache/distrimage_wrapper/196214141674"


def test_out_of_stock_product_fields():
    """Disabled div (no add-to-cart form) -> OUT_OF_STOCK; id keeps its leading zero."""
    products = _parse_fixture(FIXTURE_POKEMON, "TCG - Pokémon")
    p = next(p for p in products if p.id == "0196214116870")
    assert p.name == "POKEMON : COFFRET NOVEMBRE MEGA-KANGOUREX"
    assert p.price == "29,99\xa0€"
    assert p.availability == Availability.OUT_OF_STOCK


def test_one_piece_out_of_stock_product():
    products = _parse_fixture(FIXTURE_ONE_PIECE, "TCG - One Piece")
    p = next(p for p in products if p.id == "0810158836389")
    assert p.name == "ONE PIECE : OP14 BOOSTER (EN)"
    assert p.price == "4,99\xa0€"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "TCG - One Piece"


def test_skips_block_with_no_product_link():
    scraper = BullesDePions(http=None)
    soup = scraper.soup("<div class='sub-container-list-products'></div>")
    block = soup.select_one("div.sub-container-list-products")
    assert scraper._parse_block(block, "TCG - Pokémon") is None


def test_missing_orderability_markup_is_unknown_not_out_of_stock():
    """Neither button shape present -> UNKNOWN, so the site can't go silently dark.

    Reporting absent markup as a provable OUT_OF_STOCK would let a renamed
    button class drop every event for the site at the NOTIFY_ONLY_ORDERABLE
    gate while fetch() still succeeds -- no failure, no alarm, green board.
    """
    scraper = BullesDePions(http=None)
    soup = scraper.soup(
        "<div class='sub-container-list-products'>"
        '<a href="/product/show/1234567890123/x"></a>'
        "<p class='title-caption'><b>POKEMON : UN PRODUIT</b></p>"
        "</div>"
    )
    block = soup.select_one("div.sub-container-list-products")
    product = scraper._parse_block(block, "TCG - Pokémon")
    assert product is not None
    assert product.availability == Availability.UNKNOWN
    assert product.price is None

from pathlib import Path

from scraper.models import Availability
from sites.kyzuna import Kyzuna

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "kyzuna.html"


def _parse_fixture():
    scraper = Kyzuna(http=None)  # _parse_block doesn't touch the network
    # The page is UTF-8.  Read as bytes and let BeautifulSoup sniff the declared
    # charset — consistent with the project-wide encoding convention.
    soup = scraper.soup(FIXTURE.read_bytes())
    grid = soup.select_one("div.grid-cols-2")
    return [
        p
        for block in grid.select(":scope > div")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The fixture is the ?preorder=1 page with exactly 15 product cards.
    assert len(products) == 15


def test_first_product_fields():
    """First card: a standard PREORDER with a CHF price."""
    products = _parse_fixture()
    p = products[0]
    assert p.id == "manga-one-piece-gakuen-vol-10-promo-law"
    assert p.name == "Manga One Piece Gakuen Vol. 10 + Promo Law"
    assert p.url == "https://kyzuna.store/produit/manga-one-piece-gakuen-vol-10-promo-law"
    assert p.price == "30.00 CHF"
    assert p.availability == Availability.PREORDER
    assert p.release is None


def test_out_of_stock_preorder_etb():
    """14th product: 'Précommande' + 'Rupture' badges → OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture() if p.id == "etb-me05-nuit-noire")
    assert p.name == "ETB - ME05 Nuit Noire"
    assert p.price == "70.00 CHF"
    assert p.availability == Availability.OUT_OF_STOCK


def test_out_of_stock_preorder_display():
    """15th product: 'Précommande' + 'Rupture' badges → OUT_OF_STOCK."""
    p = next(
        p for p in _parse_fixture()
        if p.id == "display-pokemon-rivalites-destinees-fr"
    )
    assert p.name == "Display - Pokémon - Rivalités Destinées FR"
    assert p.url == "https://kyzuna.store/produit/display-pokemon-rivalites-destinees-fr"
    assert p.price == "216.00 CHF"
    assert p.availability == Availability.OUT_OF_STOCK


def test_image_url_extracted():
    products = _parse_fixture()
    p = products[0]
    assert p.image_url is not None
    assert "/img/products/" in p.image_url

from pathlib import Path

from scraper.models import Availability, Game
from sites.royaltcg import RoyalTcg

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "royaltcg.html"


def _parse_fixture():
    scraper = RoyalTcg(http=None)  # _parse_block doesn't touch the network
    # The page is served as UTF-8 (unlike UltraJeux's ISO-8859-1) — plain text read is fine.
    soup = scraper.soup(FIXTURE.read_text(encoding="utf-8"))
    return [
        p
        for block in soup.select('[data-hook="product-item-root"]')
        if (p := scraper._parse_block(block, Game.ONE_PIECE, "One Piece")) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The /onepiece page 1 fixture carries 35 product blocks.
    assert len(products) == 35


def test_in_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "one-piece-five-elder-promo-plamat-jap")
    assert p.name == "One Piece - Empty Throne Imu Promo + Playmat  JAP"
    assert p.price == "139,00\xa0€"
    assert p.availability == Availability.IN_STOCK
    assert p.url == "https://www.royaltcg.shop/product-page/one-piece-five-elder-promo-plamat-jap"
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_coming_soon_products_disabled_button():
    """23 of 35 blocks on this page carry the disabled 'Bientot en précommande' button."""
    products = _parse_fixture()
    coming_soon = [p for p in products if p.availability == Availability.COMING_SOON]
    assert len(coming_soon) == 23
    # Sanity: a real numeric price is still present even though not yet orderable.
    assert all(p.price for p in coming_soon)

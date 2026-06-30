from pathlib import Path

from scraper.models import Availability
from sites.ultrajeux import UltraJeux

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ultrajeux.html"


def _parse_fixture():
    scraper = UltraJeux(http=None)  # _parse_block doesn't touch the network
    # The page is served as ISO-8859-1. Read it as BYTES and let BeautifulSoup
    # sniff the declared charset; opening with UTF-8 would blow up on the
    # accented French text (é, è, ô…) with a UnicodeDecodeError.
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("div.block_produit")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The fixture page carries 20 product blocks, all with a valid produit-<id>.
    assert len(products) == 20


def test_coming_soon_product_fields():
    """Product with no price yet maps to COMING_SOON."""
    p = next(p for p in _parse_fixture() if p.id == "32728")
    assert p.name == "Old King's Crown"
    assert p.price == "Prix Bientôt Disponible"
    assert p.availability == Availability.COMING_SOON
    assert p.release == "Sortie le 01/02/2027"
    assert p.url == (
        "https://www.ultrajeux.com/"
        "produit-32728-old-king-s-crown-3760372236410.html"
    )


def test_preorder_product_with_plain_price():
    """Product with a numeric price and a future release date maps to PREORDER."""
    p = next(p for p in _parse_fixture() if p.id == "29572")
    assert p.name == "Microgame - Baiser Mortel"
    assert p.price == "7,90 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "Sortie le 31/12/2026"


def test_preorder_product_with_discounted_price():
    """Discounted product: span.prix (after-discount) is read, not span.titre_pourcent."""
    p = next(p for p in _parse_fixture() if p.id == "12981")
    assert p.name == "CLANK ! - Dans l'Espace !"
    assert p.price == "52,60 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "Disponible le 31/12/2026"


def test_image_url_extracted_when_present():
    # Product 32728 has a produit_scan img — absolute URL is resolved correctly.
    p = next(p for p in _parse_fixture() if p.id == "32728")
    assert p.image_url == "https://www.ultrajeux.com/images/produits/normal/32728.jpg"


def test_image_url_none_when_absent():
    # Product 32639 is a brand-new listing with no produit_scan uploaded yet.
    p = next(p for p in _parse_fixture() if p.id == "32639")
    assert p.image_url is None

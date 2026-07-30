from pathlib import Path

from scraper.models import Availability
from sites.pokuji import Pokuji

FIXTURE_PAGE1 = Path(__file__).resolve().parent.parent / "fixtures" / "pokuji.html"
FIXTURE_PAGE2 = Path(__file__).resolve().parent.parent / "fixtures" / "pokuji_page2.html"


def _parse_fixture(path: Path):
    scraper = Pokuji(http=None)  # _parse_block doesn't touch the network
    # Read bytes and let BeautifulSoup sniff the charset (repo convention).
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("div.e-loop-item.product")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page1():
    # Page 1 of the fixture carries 20 product blocks, all with a post-<id>.
    assert len(_parse_fixture(FIXTURE_PAGE1)) == 20


def test_parses_all_products_on_page2():
    # Page 2 carries the remaining 15 (35 total in the précommandes category).
    assert len(_parse_fixture(FIXTURE_PAGE2)) == 15


def test_preorder_open_with_addable_button():
    """instock + 'Précommander !' button -> PREORDER (open, orderable now)."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48476")
    assert p.name == "Display Pokémon m6 Storm Emeralda – 30 boosters – Japonais"
    assert p.url == (
        "https://pokuji.fr/boutique/cartes-a-collectionner-tcg/pokemon/"
        "display-pokemon-m6-storm-emeralda-30-boosters-japonais/"
    )
    assert p.price == "209,99 €"
    assert p.availability == Availability.PREORDER
    assert "pokemon" in p.category
    assert "pokemon-japonais" in p.category
    # No cartes-a-collectionner-tcg / precommandes boilerplate noise.
    assert "precommandes" not in p.category
    assert "cartes-a-collectionner-tcg" not in p.category


def test_coming_soon_announced_not_orderable():
    """outofstock + preorder-soon class -> COMING_SOON, even with a real price.

    A price alone (44,99 €) does not make this orderable: it has no
    add-to-cart button at all. This must NOT collapse into PREORDER, or the
    later COMING_SOON -> PREORDER transition (and its PREORDER_OPEN alert)
    would never fire for it.
    """
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "47167")
    assert p.name == "Bundle Pokémon ME04 Chaos Ascendant – 6 boosters"
    assert p.price == "44,99 €"
    assert p.availability == Availability.COMING_SOON


def test_out_of_stock_preorder_closed():
    """outofstock + stock text contains 'terminée' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "48271")
    assert p.name == "ETB Pokémon ME05 Nuit Noire – Coffret Dresseur d’Elite"
    assert p.availability == Availability.OUT_OF_STOCK


def test_out_of_stock_plain_rupture():
    """outofstock + stock text contains 'Rupture' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "46868")
    assert p.availability == Availability.OUT_OF_STOCK


def test_in_stock_fully_released():
    """instock + 'Ajouter au panier' button -> IN_STOCK (ordinary add-to-cart)."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "44722")
    assert p.availability == Availability.IN_STOCK


def test_instock_variant_pick_still_preorder():
    """instock + 'Voir le produit' (variant pick required) -> still PREORDER."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48281")
    assert p.availability == Availability.PREORDER


def test_image_url_prefers_lazy_src():
    # post-47167 has a data-lazy-src (WP Rocket lazy-load placeholder in src).
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "47167")
    assert p.image_url == "https://pokuji.fr/wp-content/uploads/2026/05/2-2-800x800.jpg"


def test_image_url_falls_back_to_plain_src():
    # post-48476 ships a plain eager src with no lazy attrs at all.
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48476")
    assert p.image_url == "https://pokuji.fr/wp-content/uploads/2026/06/Pokemon-Jap-19.jpg"

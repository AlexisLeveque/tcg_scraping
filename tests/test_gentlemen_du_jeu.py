from pathlib import Path

from scraper.models import Availability
from sites.gentlemen_du_jeu import GentlemenDuJeu

FIXTURE_POKEMON = (
    Path(__file__).resolve().parent.parent / "fixtures" / "gentlemen_du_jeu.html"
)
FIXTURE_ONE_PIECE = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "gentlemen_du_jeu_one_piece.html"
)


def _parse_fixture(path: Path, category: str):
    scraper = GentlemenDuJeu(http=None)  # _parse_block doesn't touch the network
    # Server sends plain UTF-8 (unlike UltraJeux's ISO-8859-1); still read
    # bytes and let BeautifulSoup sniff, per repo convention.
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("article.product-miniature")
        if (p := scraper._parse_block(block, category)) is not None
    ]


def _parse_pokemon():
    return _parse_fixture(FIXTURE_POKEMON, "Pokémon")


def _parse_one_piece():
    return _parse_fixture(FIXTURE_ONE_PIECE, "One Piece")


def test_parses_all_products_pokemon():
    products = _parse_pokemon()
    assert len(products) == 35


def test_parses_all_products_one_piece():
    products = _parse_one_piece()
    assert len(products) == 12


def test_in_stock_product_no_badge():
    """No availability badge + a price + form cart maps to IN_STOCK."""
    p = next(p for p in _parse_pokemon() if p.id == "12387")
    assert p.name == "Pokémon ME01 : Kit Avant-Première - Méga Evolution"
    assert p.price == "64,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.url == (
        "https://lesgentlemendujeu.com/pokemon-me01-mega-evolution/"
        "12387-pokemon-me01-kit-avant-premiere-mega-evolution-0196214115002.html"
    )


def test_preorder_product_with_allow_oosp_badge():
    """'Précommande' badge + product-unavailable-allow-oosp class -> PREORDER."""
    p = next(p for p in _parse_pokemon() if p.id == "12351")
    assert p.name == "Pokémon ME05 : Display 36 boosters Nuit Noire"
    assert p.price == "229,90 €"
    assert p.availability == Availability.PREORDER
    assert p.release == (
        "Retraits en magasin et expéditions pour réception à partir de "
        "vendredi 17 Juillet"
    )
    assert p.image_url == (
        "https://lesgentlemendujeu.com/20901-home_default/"
        "pokemon-me05-display-36-boosters-nuit-noire.jpg"
    )


def test_out_of_stock_product():
    """'Rupture de stock' badge (no -allow-oosp) -> OUT_OF_STOCK."""
    p = next(p for p in _parse_pokemon() if p.id == "12350")
    assert p.name == "Pokémon ME05 : Coffret Dresseur d'Elite - ETB Nuit Noire"
    assert p.price == "89,90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_low_stock_badge_still_in_stock():
    """'Derniers articles en stock' badge -> IN_STOCK (still orderable)."""
    p = next(p for p in _parse_one_piece() if p.id == "12216")
    assert p.availability == Availability.IN_STOCK
    assert p.category == "One Piece"


def test_release_only_set_for_open_preorders():
    """The store's blurb starts with 'Précommande : <date>' on in-stock and
    sold-out items too, so release must be gated on availability: only open
    pre-orders carry it, never IN_STOCK / OUT_OF_STOCK products."""
    products = _parse_pokemon() + _parse_one_piece()
    preorders = [p for p in products if p.availability == Availability.PREORDER]
    assert preorders, "fixture should contain at least one open pre-order"
    for p in products:
        if p.availability == Availability.PREORDER:
            assert p.release, f"open pre-order {p.id} should carry a release date"
        else:
            assert p.release is None, (
                f"{p.availability.value} product {p.id} must not carry a release "
                f"(got {p.release!r})"
            )


def test_one_piece_out_of_stock():
    p = next(p for p in _parse_one_piece() if p.id == "12409")
    assert p.name == "One Piece : Display 24 Boosters OP16 - The Time of Battle (EN)"
    assert p.price == "199,90 €"
    assert p.availability == Availability.OUT_OF_STOCK

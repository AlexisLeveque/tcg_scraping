from pathlib import Path

from scraper.models import Availability, Game
from sites.philibert import Philibert

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(filename: str, game: Game, category: str):
    scraper = Philibert(http=None)  # _parse_block doesn't touch the network
    # Philibert serves UTF-8 (unlike UltraJeux's ISO-8859-1) — read_text() is fine.
    html = (FIXTURES / filename).read_text(encoding="utf-8")
    soup = scraper.soup(html)
    return [
        p
        for block in soup.select("div.product-card")
        if (p := scraper._parse_block(block, game, category)) is not None
    ]


def test_pokemon_page1_parses_all_products():
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    assert len(products) == 48


def test_pokemon_page2_parses_all_products():
    products = _parse_fixture("philibert_pokemon_p2.html", Game.POKEMON, "Pokémon")
    assert len(products) == 48


def test_pokemon_page3_parses_all_products():
    products = _parse_fixture("philibert_pokemon_p3.html", Game.POKEMON, "Pokémon")
    assert len(products) == 4


def test_one_piece_page1_parses_all_products():
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    assert len(products) == 17


def test_coming_soon_product_has_no_price():
    """'À venir' badge (bg-badge-comingsoon), no price shown -> COMING_SOON."""
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177323")
    assert p.name == "Pokémon ME05 Nuit Noire - Coffret Dresseur d'Élite"
    assert p.url == (
        "https://www.philibertnet.com/fr/pokemon/177323-pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.html"
    )
    assert p.price is None
    assert p.release == "DISPO : Juillet"
    assert p.availability == Availability.COMING_SOON
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"


def test_preorder_product_has_price():
    """'Précommande' badge (bg-badge-preorder), has a real price -> PREORDER (orderable)."""
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177321")
    assert p.name == "Pokémon ME05 Nuit Noire - Boîte de 36 Boosters"
    assert p.price == "219,95€"
    assert p.release == "DISPO : mi Juillet"
    assert p.availability == Availability.PREORDER


def test_in_stock_product():
    products = _parse_fixture("philibert_pokemon_p2.html", Game.POKEMON, "Pokémon")
    # All 48 products on p2 are plain in-stock items per recon.
    assert all(p.availability == Availability.IN_STOCK for p in products)
    p = products[0]
    assert p.price is not None
    assert p.release is None


def test_one_piece_out_of_stock_product():
    """.stock-label.out-of-stock ('Indisponible') -> OUT_OF_STOCK."""
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    p = next(p for p in products if p.id == "168537")
    assert p.name == "One Piece Le Jeu de Cartes - Deck de Démarrage 29 - Egg Head"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_out_of_stock_no_add_to_cart():
    """Priced item with no add-to-cart button ('Vendu par Philibert' marketplace
    item that has sold out) -> OUT_OF_STOCK, not IN_STOCK.

    The listing card keeps the price and gains no `.stock-label.out-of-stock`
    when such an item sells out — only the server-rendered add-to-cart control
    (`<a data-action="add">`) disappears, replaced by a plain "see product page"
    link. Inferring IN_STOCK from the price alone (the old behaviour) reported
    these as available when they were not.
    """
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    for pid in ("174528", "167600"):
        p = next(p for p in products if p.id == pid)
        assert p.name == "Pokemon: Pokemon Center Sleeves"
        assert p.price == "14,95€"
        assert p.availability == Availability.OUT_OF_STOCK


def test_add_to_cart_means_in_stock_even_without_price():
    """Add-to-cart button present but no price on the card -> IN_STOCK.

    The button (`<a data-action="add">`) is the authoritative "buyable now"
    signal, so a missing listing price does not make it UNKNOWN.
    """
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    p = next(p for p in products if p.id == "163430")
    assert p.name == "One Piece Le Jeu de Cartes - Devil Fruit Collection 3"
    assert p.price is None
    assert p.availability == Availability.IN_STOCK


def test_image_url_absolute():
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177323")
    assert p.image_url == (
        "https://cdn1.philibertnet.com/864892-large_default/pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.jpg"
    )

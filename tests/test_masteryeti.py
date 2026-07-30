from pathlib import Path

from scraper.models import Availability
from sites.masteryeti import MasterYeti

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(fname: str):
    scraper = MasterYeti(http=None)  # _parse_block doesn't touch the network
    # Read bytes and let BeautifulSoup sniff the charset (repo convention —
    # see CLAUDE.md "Conventions & gotchas"); a UTF-8 read_text() would crash
    # on a fixture re-captured in another encoding.
    soup = scraper.soup(FIXTURES.joinpath(fname).read_bytes())
    return [
        p
        for block in soup.select("li.product")
        if (p := scraper._parse_block(block)) is not None
    ]


# --- précommandes (masteryeti.html) ----------------------------------------


def test_precommandes_parses_all_products():
    products = _parse_fixture("masteryeti.html")
    assert len(products) == 12


def test_precommandes_open_preorder_fields():
    """Open pre-order: orderable button + pre-order tag -> PREORDER."""
    products = _parse_fixture("masteryeti.html")
    p = next(p for p in products if p.id == "32847")
    assert p.name == "Unlock! New Game Adventures"
    assert p.url == (
        "https://masteryeti.fr/produits/jeux-de-societe/cooperation/"
        "unlock-new-game-adventures/"
    )
    assert p.price == "34,20€"
    assert p.release == "Précommande, sortie prévue mi-Septembre"
    assert p.availability == Availability.PREORDER
    assert p.image_url == (
        "https://masteryeti.fr/wp-content/uploads/2026/07/LTQMFUF020559.jpg"
    )


def test_precommandes_all_open_and_orderable():
    """Every current précommandes item is an already-open pre-order (spec: 12/12)."""
    products = _parse_fixture("masteryeti.html")
    assert all(p.availability == Availability.PREORDER for p in products)


# --- Pokémon category (masteryeti_pokemon.html) -----------------------------


def test_pokemon_page_parses_all_products():
    products = _parse_fixture("masteryeti_pokemon.html")
    assert len(products) == 18


def test_pokemon_in_stock_product_fields():
    """Plain in-stock product (no pre-order tag) -> IN_STOCK."""
    products = _parse_fixture("masteryeti_pokemon.html")
    p = next(p for p in products if p.id == "32671")
    assert p.name == "Pokémon M3 : Coffret Special Mega Gallade EX – Japonais"
    assert p.url == (
        "https://masteryeti.fr/produits/cartes-a-collectionner/pokemon/"
        "pokemon-m3-coffret-special-mega-gallade-ex-japonais/"
    )
    assert p.price == "49,00€"
    assert p.release is None
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.image_url == (
        "https://masteryeti.fr/wp-content/uploads/2026/07/LTQMFUF020475.jpg"
    )


# --- One Piece TCG category (masteryeti_one_piece.html) --------------------


def test_one_piece_page_parses_all_products():
    products = _parse_fixture("masteryeti_one_piece.html")
    assert len(products) == 18


def test_one_piece_in_stock_product_fields():
    products = _parse_fixture("masteryeti_one_piece.html")
    p = next(p for p in products if p.id == "32861")
    assert p.name == "One Piece : ST36 Deck Eustass «\xa0Captain\xa0» Kidd"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "One Piece TCG"


# --- out-of-stock example (masteryeti_outofstock_example.html) -------------


def test_outofstock_page_parses_all_products():
    products = _parse_fixture("masteryeti_outofstock_example.html")
    assert len(products) == 18


def test_outofstock_pokemon_product():
    """Not-orderable button, no pre-order tag -> OUT_OF_STOCK."""
    products = _parse_fixture("masteryeti_outofstock_example.html")
    p = next(p for p in products if p.id == "432")
    assert p.name == "Pokémon – Booster Evolution Céleste (Blister) FR"
    assert p.category == "Pokémon"
    assert p.availability == Availability.OUT_OF_STOCK


def test_outofstock_one_piece_product():
    products = _parse_fixture("masteryeti_outofstock_example.html")
    p = next(p for p in products if p.id == "21794")
    assert p.name == "One Piece : PRB01 The Best Premium Display 20 Booster FR"
    assert p.category == "One Piece TCG"
    assert p.availability == Availability.OUT_OF_STOCK


def test_availability_split_across_outofstock_fixture():
    """The fixture is documented as 18 products, 9 of them outofstock."""
    products = _parse_fixture("masteryeti_outofstock_example.html")
    out_of_stock = [p for p in products if p.availability == Availability.OUT_OF_STOCK]
    assert len(out_of_stock) == 9
    # The rest are all orderable now (no pre-order items in this fixture).
    assert all(
        p.availability == Availability.IN_STOCK
        for p in products
        if p not in out_of_stock
    )


# --- availability mapping rule (COMING_SOON is inferred, not fixture-backed) --


def test_coming_soon_rule_pre_order_tag_but_not_orderable():
    """COMING_SOON case per spec: pre-order tag + non-orderable button.

    Not observed live at recon time (every current pre-order on the site is
    already open) — this asserts the *mapping rule* directly rather than via
    a fixture example. See the spec's availability-mapping ⚠️ note: verify
    live the first time such a product appears on masteryeti.fr.
    """
    availability = MasterYeti._availability(
        li_classes=["pre-order", "product", "instock"],
        btn_classes=["button", "product_type_simple"],  # no add_to_cart_button
    )
    assert availability == Availability.COMING_SOON


def test_variable_product_button_is_orderable():
    """An in-stock *variable* product ("Choix des options") is IN_STOCK.

    Its loop button carries ``add_to_cart_button`` but not
    ``ajax_add_to_cart`` — keying on the ajax class alone would wrongly read
    it as OUT_OF_STOCK and suppress its alerts. No live fixture example (the
    store's TCG items are all simple products), so assert the rule directly.
    """
    availability = MasterYeti._availability(
        li_classes=["product", "instock"],
        btn_classes=["button", "product_type_variable", "add_to_cart_button"],
    )
    assert availability == Availability.IN_STOCK

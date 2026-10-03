import json
from pathlib import Path

from scraper.models import Availability
from sites.shop_tcg import ShopTcg

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES_DIR / "shop-tcg_pokemon.json"
ONE_PIECE_FIXTURE = FIXTURES_DIR / "shop-tcg_one-piece.json"


def _parse_fixture(path: Path):
    scraper = ShopTcg(http=None)  # _parse_product doesn't touch the network
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        product
        for p in data
        if (product := scraper._parse_product(p)) is not None
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE)
    assert len(products) == 22


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE)
    assert len(products) == 61


def test_in_stock_product_fields():
    products = _parse_fixture(POKEMON_FIXTURE)
    p = next(p for p in products if p.id == "72026")
    assert p.name == "Tripack Pokémon ME04 Chaos Ascendant FR"
    assert p.price == "19,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.url.startswith("https://shop-tcg.fr/product/")


def test_preorder_open_product_maps_to_preorder():
    products = _parse_fixture(ONE_PIECE_FIXTURE)
    p = next(p for p in products if p.id == "72381")
    assert p.availability == Availability.PREORDER


def test_coming_soon_product_out_of_stock_with_precommandes_category():
    products = _parse_fixture(POKEMON_FIXTURE)
    p = next(p for p in products if p.id == "72346")
    assert p.availability == Availability.COMING_SOON
    assert p.release == "Sortie le 17 juillet 2026"
    assert "Précommandes" in p.category or "precommandes" in p.category.lower()


def test_out_of_stock_product_without_precommandes_category():
    products = _parse_fixture(POKEMON_FIXTURE)
    p = next(p for p in products if p.id == "72033")
    assert p.availability == Availability.OUT_OF_STOCK


def test_out_of_stock_one_piece_without_precommandes_category():
    products = _parse_fixture(ONE_PIECE_FIXTURE)
    p = next(p for p in products if p.id == "72280")
    assert p.availability == Availability.OUT_OF_STOCK


def test_price_formatting_from_cents():
    products = _parse_fixture(ONE_PIECE_FIXTURE)
    p = next(p for p in products if p.id == "72263")
    assert p.price == "29,90 €"


def test_names_and_categories_are_html_unescaped():
    """The Store API escapes names; they used to reach Discord raw.

    "Starter Deck ST30 — Luffy &#038; Ace …" was tracked and alerted with the
    entity in it until the plugin moved onto ``parse_common_fields``.
    """
    products = _parse_fixture(ONE_PIECE_FIXTURE) + _parse_fixture(POKEMON_FIXTURE)
    assert not [p.name for p in products if "&#" in p.name or "&amp;" in p.name]
    assert not [p.category for p in products if "&#" in p.category]

    st30 = next(p for p in products if p.name.startswith("Starter Deck ST30"))
    assert "Luffy & Ace" in st30.name
    oda = next(p for p in products if "métallique" in p.name)
    assert "d’Oda" in oda.name


def test_release_stops_at_an_unescaped_en_dash():
    scraper = ShopTcg(http=None)
    product = scraper._parse_product(
        {
            "id": 1,
            "name": "Display OP16 &#8211; Sortie le 7 novembre &#8211; FR",
            "permalink": "https://shop-tcg.fr/product/x/",
        }
    )
    assert product.name == "Display OP16 – Sortie le 7 novembre – FR"
    assert product.release == "Sortie le 7 novembre"

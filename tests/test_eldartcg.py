import json
from pathlib import Path

from scraper.models import Availability, Game
from scraper import woocommerce
from sites.eldartcg import EldarTcg

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_PAGES = [
    FIXTURES / "eldartcg_pokemon_p1.json",
    FIXTURES / "eldartcg_pokemon_p2.json",
    FIXTURES / "eldartcg_pokemon_p3.json",
]
ONE_PIECE_PAGES = [
    FIXTURES / "eldartcg_one_piece_p1.json",
    FIXTURES / "eldartcg_one_piece_p2.json",
]


def _load(path: Path) -> list[dict]:
    # JSON fixtures, not HTML — json.loads(read_bytes()) is fine (no encoding
    # sniffing needed the way a saved HTML page would).
    return json.loads(path.read_bytes())


def _parse(items: list[dict], game: Game, game_label: str):
    scraper = EldarTcg(http=None)  # _parse_item doesn't touch the network
    return [
        p
        for raw in items
        if (p := scraper._parse_item(raw, game, game_label)) is not None
    ]


def _all_pokemon():
    products = []
    for path in POKEMON_PAGES:
        products += _parse(_load(path), Game.POKEMON, "Pokémon")
    return products


def _all_one_piece():
    products = []
    for path in ONE_PIECE_PAGES:
        products += _parse(_load(path), Game.ONE_PIECE, "One Piece")
    return products


def _all_products():
    return _all_pokemon() + _all_one_piece()


def test_fixtures_parse_to_288_pokemon_plus_132_one_piece():
    pokemon = _all_pokemon()
    one_piece = _all_one_piece()
    assert len(pokemon) == 288
    assert len(one_piece) == 132

    products = pokemon + one_piece
    assert len(products) == 420
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 420


def test_in_stock_product_fields_with_html_entities_and_no_image():
    p = next(p for p in _all_pokemon() if p.id == "429132")
    assert p.name == "Pokémon – Classeur A4 – Méga-Dracaufeu"
    assert "&#8211;" not in p.name
    assert p.url == "https://eldartcg.com/produit/pokemon-classeur-a4-mega-dracaufeu/"
    assert p.price == "15,00 €"
    assert p.availability == Availability.IN_STOCK
    # game label folded into the leaf category (see _combine_category)
    assert p.category == "Pokémon Classeurs"
    assert p.image_url is None
    assert p.game == Game.POKEMON
    assert p.release is None


def test_out_of_stock_product_maps_uniformly_to_out_of_stock():
    p = next(p for p in _all_pokemon() if p.id == "405944")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "7,00 €"  # priced even though not orderable


def test_one_piece_product_with_image():
    p = next(p for p in _all_one_piece() if p.id == "427714")
    assert "Display de blisters" in p.name
    assert p.price == "200,00 €"
    assert p.image_url == (
        "https://eldartcg.com/wp-content/uploads/2026/07/Produit-Francais-Blister-1.webp"
    )
    assert p.category == "One Piece Displays"
    assert p.game == Game.ONE_PIECE


def test_preorder_rule_is_shipped_but_unexercised_by_the_fixtures():
    """Rule 1 (is_in_stock and is_on_backorder -> PREORDER) is implemented
    per the spec's recommendation, even though no live example exists yet:
    every sampled product has is_on_backorder=False, so it never fires
    today, but it self-corrects the day a real backorder-flagged product
    appears on this site."""
    assert (
        EldarTcg._availability(is_in_stock=True, is_on_backorder=True)
        == Availability.PREORDER
    )
    assert all(p.availability != Availability.PREORDER for p in _all_products())


def test_product_without_id_is_skipped():
    scraper = EldarTcg(http=None)
    assert scraper._parse_item({"name": "No id"}, Game.POKEMON, "Pokémon") is None


def test_product_without_permalink_is_skipped():
    scraper = EldarTcg(http=None)
    raw = {"id": 123, "name": "No permalink", "permalink": ""}
    assert scraper._parse_item(raw, Game.POKEMON, "Pokémon") is None


def test_defensive_guards_do_not_raise_on_malformed_fields():
    """Null name, an image entry without 'src', and an integer-0 price are all
    handled without raising (any raise would abort the whole site fetch)."""
    scraper = EldarTcg(http=None)
    raw = {
        "id": 999,
        "name": None,  # JSON null -> html.unescape(None) would raise
        "permalink": "https://eldartcg.com/produit/x/",
        "prices": {"price": 0, "currency_minor_unit": 2},  # integer zero
        "is_in_stock": False,
        "is_on_backorder": False,
        "images": [{"thumbnail": "x.webp"}],  # entry with no 'src'
        "categories": [{"name": "Boosters"}],
    }
    p = scraper._parse_item(raw, Game.POKEMON, "Pokémon")
    assert p is not None
    assert p.name == ""
    assert p.price is None  # integer 0 suppressed, no "0,00 €"
    assert p.image_url is None
    assert p.category == "Pokémon Boosters"


def test_leaf_category_naming_the_game_is_not_doubled():
    scraper = EldarTcg(http=None)
    raw = {
        "id": 1,
        "name": "x",
        "permalink": "https://eldartcg.com/produit/x/",
        "categories": [{"name": "One Piece CG"}],
    }
    p = scraper._parse_item(raw, Game.ONE_PIECE, "One Piece")
    assert p.category == "One Piece CG"  # prefix skipped, not "One Piece One Piece CG"


def test_fetch_costs_exactly_five_requests(monkeypatch):
    """Request budget from the spec: 3 pages for category=159 (288 items)
    + 2 pages for category=173 (132 items) -> 5 requests/run."""
    scraper = EldarTcg(http=None)
    by_page = {
        (159, 1): _load(POKEMON_PAGES[0]),
        (159, 2): _load(POKEMON_PAGES[1]),
        (159, 3): _load(POKEMON_PAGES[2]),
        (173, 1): _load(ONE_PIECE_PAGES[0]),
        (173, 2): _load(ONE_PIECE_PAGES[1]),
    }
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        import re

        cat = int(re.search(r"category=(\d+)", url).group(1))
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(by_page.get((cat, page), []))

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    assert len(calls) == 5
    assert sum("category=159" in u for u in calls) == 3
    assert sum("category=173" in u for u in calls) == 2
    assert all("per_page=100" in u for u in calls)
    assert len({p.id for p in products}) == 420


def test_non_json_response_ends_that_category_without_raising(monkeypatch, caplog):
    scraper = EldarTcg(http=None)

    def fake_get(url, **kwargs):
        if "category=159" in url:
            return "<html>Attention Required! | Cloudflare</html>"
        import re

        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(_load(ONE_PIECE_PAGES[0]) if page == 1 else _load(ONE_PIECE_PAGES[1]))

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    ids = {p.id for p in products}
    assert len(ids) == 132  # only One Piece came through
    assert "non-JSON" in caplog.text


def test_valid_json_but_non_list_body_ends_category_without_raising(monkeypatch, caplog):
    scraper = EldarTcg(http=None)

    def fake_get(url, **kwargs):
        if "category=159" in url:
            return json.dumps({"code": "woocommerce_rest_error", "message": "nope"})
        import re

        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(_load(ONE_PIECE_PAGES[0]) if page == 1 else _load(ONE_PIECE_PAGES[1]))

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    ids = {p.id for p in products}
    assert len(ids) == 132
    assert "expected a JSON array" in caplog.text


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    scraper = EldarTcg(http=None)
    full_page = json.dumps(
        [
            {
                "id": i,
                "name": f"Pokemon Display {i}",
                "permalink": f"https://eldartcg.com/produit/p{i}/",
                "prices": {"price": "1000"},
                "is_in_stock": True,
                "is_on_backorder": False,
                "images": [],
                "categories": [],
            }
            for i in range(1, woocommerce.PAGE_SIZE + 1)
        ]
    )
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return full_page

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        list(scraper.fetch())

    assert len(calls) == 2 * woocommerce.MAX_PAGES
    assert "page cap" in caplog.text

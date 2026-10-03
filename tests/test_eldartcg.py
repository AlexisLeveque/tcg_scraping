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
# « Les pépites d'Eldon » (category=344), captured 2026-10-03 with the
# scraper's exact `_fields`.
PEPITES_PAGES = [
    FIXTURES / "eldartcg_pepites_p1.json",
    FIXTURES / "eldartcg_pepites_p2.json",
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


def _all_pepites():
    products = []
    for path in PEPITES_PAGES:
        products += _parse(_load(path), None, None)
    return products


def test_fixtures_parse_to_230_pokemon_plus_80_one_piece_without_accessories():
    # 288 + 132 raw products; the 58 + 52 accessories (sleeves, binders, deck
    # boxes, playmats, booklets) are dropped at the source.
    pokemon = _all_pokemon()
    one_piece = _all_one_piece()
    assert len(pokemon) == 230
    assert len(one_piece) == 80

    products = pokemon + one_piece
    assert len(products) == 310
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 310


def test_accessories_are_excluded_on_their_slug_token():
    scraper = EldarTcg(http=None)
    raw = next(
        i for i in _load(POKEMON_PAGES[0]) if str(i["id"]) == "429132"
    )  # "Pokémon – Classeur A4 – Méga-Dracaufeu", in stock
    assert scraper._parse_item(raw, Game.POKEMON, "Pokémon") is None
    # Decided on the shop's own term, not the title: a sealed coffret that
    # *contains* a binder is kept.
    kept = {p.id: p for p in _all_pokemon()}
    assert "6306" in kept  # "Coffret Collection Classeur – EV03.5 … 151"
    assert all(p.category != "Pokémon Classeurs" for p in kept.values())
    assert all("Sleeves" not in p.name for p in _all_one_piece())


def test_accessory_exclusion_needs_every_term_and_a_whole_token():
    from sites.eldartcg import _is_accessory_only

    assert _is_accessory_only({"deckbox-accessoires-pokemon"})
    # also shelved as a sealed product: kept
    assert not _is_accessory_only({"accessoires-pokemon", "displays"})
    # uncategorised: never dropped
    assert not _is_accessory_only(set())
    # a token, not a substring
    assert not _is_accessory_only({"accessoiresdisplay"})


def test_in_stock_product_fields_with_html_entities():
    p = next(p for p in _all_pokemon() if p.id == "411681")
    assert p.name == "Pokémon – Display – ME05 «\xa0Nuit Noire\xa0» – FR"
    assert "&#8211;" not in p.name
    assert p.url == "https://eldartcg.com/produit/pokemon-display-me05-nuit-noire-fr/"
    assert p.price == "216,00 €"
    assert p.availability == Availability.IN_STOCK
    # game label folded into the leaf category (see _combine_category)
    assert p.category == "Pokémon Displays"
    assert p.game == Game.POKEMON
    assert p.release is None


def test_pepites_shelf_is_parsed_with_per_product_game():
    """The collector shelf (category 344) sits outside both game trees, so
    none of it was tracked before 2026-10-03 (8 Pokémon/OP products in stock).
    Its game comes from the per-game child term when there is one, else is
    left to the runner's title-based detection."""
    products = {p.id: p for p in _all_pepites()}
    assert len(products) == 151

    # per-game child term -> game + a category that names it
    demi = products["445691"]
    assert demi.name.startswith("Pokemon – Demi Display – EB01")
    assert demi.availability == Availability.IN_STOCK
    assert demi.game == Game.POKEMON
    assert demi.category == "Pokemon"
    deck = products["6201"]
    assert deck.game == Game.ONE_PIECE
    assert deck.category == "One Piece"
    assert deck.availability == Availability.IN_STOCK

    # bare parent term -> no guess here; the title carries the game
    valisette = products["172400"]
    assert valisette.game == Game.OTHER
    assert valisette.category == "Les pépites d'Eldon"
    assert valisette.name.startswith("Pokemon – ")


def test_pepites_products_pass_the_central_keyword_filter():
    import config
    from scraper.filters import detect_game, is_target

    products = _all_pepites()
    kept = [p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    ids = {p.id for p in kept}
    # the 8 in-stock Pokémon / One Piece products the audit found untracked
    for pid in ("445691", "341145", "341146", "341147", "6201", "398973", "398979", "399020"):
        assert pid in ids
    # Yu-Gi-Oh / Magic on the same shelf stay out
    assert "6276" not in ids  # Yu-Gi-Oh! structure deck
    assert all(
        detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS)
        in (Game.POKEMON, Game.ONE_PIECE)
        for p in kept
    )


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


def test_fetch_costs_exactly_seven_requests(monkeypatch):
    """Request budget: 3 pages for category=159 (288 items) + 2 pages for
    category=173 (132 items) + 2 pages for the pépites shelf, category=344
    (151 items) -> 7 requests/run."""
    scraper = EldarTcg(http=None)
    by_page = {
        (159, 1): _load(POKEMON_PAGES[0]),
        (159, 2): _load(POKEMON_PAGES[1]),
        (159, 3): _load(POKEMON_PAGES[2]),
        (173, 1): _load(ONE_PIECE_PAGES[0]),
        (173, 2): _load(ONE_PIECE_PAGES[1]),
        (344, 1): _load(PEPITES_PAGES[0]),
        (344, 2): _load(PEPITES_PAGES[1]),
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

    assert len(calls) == 7
    assert sum("category=159" in u for u in calls) == 3
    assert sum("category=173" in u for u in calls) == 2
    assert sum("category=344" in u for u in calls) == 2
    assert all("per_page=100" in u for u in calls)
    assert all("orderby=id&order=asc" in u for u in calls)
    assert all("_fields=" in u and "images" in u for u in calls)
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 310 + 151


def test_a_product_in_both_a_game_tree_and_the_pepites_shelf_is_yielded_once(
    monkeypatch,
):
    scraper = EldarTcg(http=None)
    display = next(i for i in _load(POKEMON_PAGES[0]) if str(i["id"]) == "411681")

    def fake_get(url, **kwargs):
        if "category=159" in url or "category=344" in url:
            return json.dumps([display])
        return json.dumps([])

    monkeypatch.setattr(scraper, "get", fake_get)
    products = list(scraper.fetch())
    assert [p.id for p in products] == ["411681"]
    assert products[0].game == Game.POKEMON  # the game tree's attribution wins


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
    assert len(ids) == 80  # only One Piece (accessories excluded) came through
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
    assert len(ids) == 80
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

    assert len(calls) == 3 * woocommerce.MAX_PAGES  # 159, 173, 344
    assert "page cap" in caplog.text

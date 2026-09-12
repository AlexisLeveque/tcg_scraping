import copy
import json
import re
from pathlib import Path

from scraper.filters import is_target
from scraper.models import Availability, Game
from sites.curiouspop import CuriousPop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "curiouspop_api.json"
ONE_PIECE = FIXTURES / "curiouspop_api_one_piece.json"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse(items: list[dict]):
    scraper = CuriousPop(http=None)  # _parse_item doesn't touch the network
    return [p for raw in items if (p := scraper._parse_item(raw)) is not None]


def _pokemon_products():
    return _parse(_load(POKEMON))


def _one_piece_products():
    return _parse(_load(ONE_PIECE))


def test_pokemon_fixture_parses_all_30_items():
    products = _pokemon_products()
    assert len(products) == 30
    assert len({p.id for p in products}) == 30


def test_one_piece_fixture_parses_all_11_items():
    products = _one_piece_products()
    assert len(products) == 11
    assert len({p.id for p in products}) == 11


def test_a_pokemon_product_field_mapping():
    p = next(p for p in _pokemon_products() if p.id == "a139")
    assert p.name == "3 Boosters Carte promo Pêchaminus Fable Nébuleuse"
    assert p.url == (
        "https://curiouspop.com/articles/3-boosters-carte-promo-pechaminus-fable-nebuleuse"
    )
    assert p.price == "15,00 €"
    assert p.availability == Availability.OUT_OF_STOCK  # quantity: 0 in the fixture
    assert p.image_url == (
        "https://curiouspop.com/uploads/articles/"
        "3-boosters-carte-promo-pechaminus-fable-nebuleuse/0.png"
    )
    assert p.category == "Scellé Pokémon Pokemon"


def test_item_189_is_one_piece_despite_eb_code_in_name():
    """id 189 'EB02 Booster' — EB is One Piece's Extra Booster here, not
    Pokémon's Épée & Bouclier; the game only comes from categoryid/tags."""
    p = next(p for p in _one_piece_products() if p.id == "a189")
    assert p.name == "EB02 Booster"
    assert p.url == "https://curiouspop.com/articles/eb02-booster"
    assert p.category == "Cartes One Piece OnePiece"
    assert is_target(p, ["one piece", "pokemon"], [])


def test_every_fixture_item_is_tracked_with_the_right_game():
    """Guards the category construction end to end: all 30 Pokémon + 11 One
    Piece items must be tracked (is_target) and detect as the right game,
    per specs/curiouspop.md 'Game attribution'."""
    from scraper.filters import detect_game
    from config import GAME_KEYWORDS, KEYWORDS, EXCLUDE_KEYWORDS

    for p in _pokemon_products():
        assert is_target(p, KEYWORDS, EXCLUDE_KEYWORDS), p.name
        text = f"{p.name} {p.category}"
        assert detect_game(text, GAME_KEYWORDS) == Game.POKEMON, p.name

    for p in _one_piece_products():
        assert is_target(p, KEYWORDS, EXCLUDE_KEYWORDS), p.name
        text = f"{p.name} {p.category}"
        assert detect_game(text, GAME_KEYWORDS) == Game.ONE_PIECE, p.name


def test_category_does_not_corrupt_pack_count_or_type():
    """The trimmed category (label + game tag only, not every tag) must
    reproduce the same scraper.deals pack_count and scraper.classify type as
    the product name alone would — see module docstring for the measured
    counter-example (a bare 'OP09 Booster' + 'Display' tag) this guards
    against."""
    from scraper import classify, deals
    from scraper.classify import normalize as classify_normalize
    from config import DEAL_PACK_DEFAULTS

    index = classify.load_registry(FIXTURES.parent / "data" / "sets.json")

    for p in _pokemon_products() + _one_piece_products():
        name_only = type(p)(id=p.id, name=p.name, url=p.url, game=p.game)
        assert deals.pack_count(p, DEAL_PACK_DEFAULTS) == deals.pack_count(
            name_only, DEAL_PACK_DEFAULTS
        ), p.name
        type_from_name = classify.extract_product_type(classify_normalize(p.name))
        cls = classify.classify(p, index)
        # category may only ever *fill in* a type the name left OTHER
        # (classify's own fallback rule), never override a type the name
        # already gave.
        if type_from_name is not classify.ProductType.OTHER:
            assert cls.product_type == type_from_name, p.name


def test_float_price_formats_with_comma():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 1,
        "categoryid": 7,
        "name": "Test Float Price",
        "slug": "test-float-price",
        "price": 15.9,
        "quantity": 0,
        "notforsale": 0,
        "images": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.price == "15,90 €"


def test_int_price_formats_with_comma():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 2,
        "categoryid": 7,
        "name": "Test Int Price",
        "slug": "test-int-price",
        "price": 15,
        "quantity": 0,
        "notforsale": 0,
        "images": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.price == "15,00 €"


def test_missing_price_maps_to_none():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 3,
        "categoryid": 7,
        "name": "Test No Price",
        "slug": "test-no-price",
        "price": None,
        "quantity": 0,
        "notforsale": 0,
        "images": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None


def test_ids_are_prefixed_so_they_never_meet_woocommerce_era_ids():
    """The old scraper keyed on bare WooCommerce post ids, which overlap the new
    API's ids (old 191 ≠ new 191). A bare id would diff one product into another
    in state/ and merge their price histories in history.db."""
    for p in _pokemon_products() + _one_piece_products():
        assert re.fullmatch(r"a\d+", p.id), p.id


def _priced(**fields) -> dict:
    raw = copy.deepcopy(_load(POKEMON)[0])  # id 139, price 15
    raw.update(fields)
    return raw


def test_promo_price_is_what_the_cart_charges():
    p = CuriousPop(http=None)._parse_item(_priced(promoavailable=1, promovalue=12.5))
    assert p.price == "12,50 €"


def test_promovalue_ignored_while_promo_not_available():
    p = CuriousPop(http=None)._parse_item(_priced(promoavailable=0, promovalue=12.5))
    assert p.price == "15,00 €"


def test_promo_flag_without_a_value_falls_back_to_price():
    p = CuriousPop(http=None)._parse_item(_priced(promoavailable=1, promovalue=None))
    assert p.price == "15,00 €"


def test_availability_in_stock():
    """quantity > 0 and notforsale == 0 -> IN_STOCK."""
    base = _load(POKEMON)[0]
    raw = copy.deepcopy(base)
    raw["quantity"] = 3
    raw["notforsale"] = 0
    scraper = CuriousPop(http=None)
    p = scraper._parse_item(raw)
    assert p.availability == Availability.IN_STOCK


def test_availability_out_of_stock():
    """quantity == 0 -> OUT_OF_STOCK ('Rupture de stock')."""
    base = _load(POKEMON)[0]
    raw = copy.deepcopy(base)
    raw["quantity"] = 0
    raw["notforsale"] = 0
    scraper = CuriousPop(http=None)
    p = scraper._parse_item(raw)
    assert p.availability == Availability.OUT_OF_STOCK


def test_availability_indisponible_maps_to_out_of_stock():
    """quantity > 0 but notforsale == 1 ('Indisponible', admin-pulled despite
    stock existing) -> OUT_OF_STOCK; no dedicated enum value fits it and it
    isn't purchasable either way."""
    base = _load(POKEMON)[0]
    raw = copy.deepcopy(base)
    raw["quantity"] = 5
    raw["notforsale"] = 1
    scraper = CuriousPop(http=None)
    p = scraper._parse_item(raw)
    assert p.availability == Availability.OUT_OF_STOCK


def test_product_without_id_is_skipped():
    scraper = CuriousPop(http=None)
    assert scraper._parse_item({"name": "No id", "slug": "no-id"}) is None


def test_product_without_slug_is_skipped():
    scraper = CuriousPop(http=None)
    assert scraper._parse_item({"id": 99, "name": "No slug"}) is None


def test_product_without_images_has_no_image_url():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 4,
        "categoryid": 7,
        "name": "Test No Images",
        "slug": "test-no-images",
        "price": 10,
        "quantity": 0,
        "notforsale": 0,
        "images": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.image_url is None


def test_images_sorted_by_position_not_array_order():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 5,
        "categoryid": 7,
        "name": "Test Image Order",
        "slug": "test-image-order",
        "price": 10,
        "quantity": 0,
        "notforsale": 0,
        "images": [
            {"slug": "1", "position": 1},
            {"slug": "0", "position": 0},
        ],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.image_url == "https://curiouspop.com/uploads/articles/test-image-order/0.png"


def test_unknown_categoryid_yields_empty_label():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 6,
        "categoryid": 999,
        "name": "Test Unknown Category",
        "slug": "test-unknown-category",
        "price": 10,
        "quantity": 0,
        "notforsale": 0,
        "images": [],
        "tags": [{"id": 1, "name": "SomeTag"}],
    }
    p = scraper._parse_item(raw)
    # No game-marker tag and no known label -> empty category (rather than
    # "SomeTag", which scraper.filters/scraper.classify must never see).
    assert p.category == ""


def _fake_get(pages: dict[int, list[dict]], calls: list[str]):
    def fake_get(url, **kwargs):
        calls.append(url)
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(pages.get(page, []))

    return fake_get


def test_fetch_paginates_to_completion(monkeypatch):
    scraper = CuriousPop(http=None)
    page1 = [{"id": i, "categoryid": 7, "name": f"P{i}", "slug": f"p{i}",
              "price": 1, "quantity": 0, "notforsale": 0, "images": [], "tags": []}
             for i in range(30)]
    page2 = [{"id": 30, "categoryid": 7, "name": "P30", "slug": "p30",
               "price": 1, "quantity": 0, "notforsale": 0, "images": [], "tags": []}]
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _fake_get({1: page1, 2: page2}, calls))

    products = list(scraper.fetch())

    assert len(products) == 31
    assert len(calls) == 2
    assert all("SO=CAA" in u for u in calls)


def test_fetch_stops_on_empty_page(monkeypatch):
    scraper = CuriousPop(http=None)
    page1 = [{"id": i, "categoryid": 7, "name": f"P{i}", "slug": f"p{i}",
              "price": 1, "quantity": 0, "notforsale": 0, "images": [], "tags": []}
             for i in range(5)]
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _fake_get({1: page1}, calls))

    products = list(scraper.fetch())

    assert len(products) == 5
    assert len(calls) == 1


def test_fetch_dedupes_by_id_and_stops_when_no_new_id(monkeypatch):
    """A page that repeats the previous page's ids (e.g. an out-of-range page
    served as the last one again) must not spin the loop forever. The first
    repeat of a full page still yields one new id (the page itself is full,
    so pagination doesn't stop on length alone); the *second* repeat adds
    nothing and is where it stops -- 2 requests, not an unbounded loop."""
    scraper = CuriousPop(http=None)
    page = [{"id": 1, "categoryid": 7, "name": "P1", "slug": "p1",
             "price": 1, "quantity": 0, "notforsale": 0, "images": [], "tags": []}] * 30
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return json.dumps(page)

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    assert len(products) == 1
    assert len(calls) == 2


def test_fetch_is_bounded_when_endpoint_never_shrinks(monkeypatch, caplog):
    """A WAF/edge cache that always serves a full, ever-changing page must not
    spin an unbounded request loop — MAX_PAGES bounds it and logs a warning."""
    scraper = CuriousPop(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        items = [
            {"id": page * 100 + i, "categoryid": 7, "name": f"P{page}-{i}",
             "slug": f"p{page}-{i}", "price": 1, "quantity": 0, "notforsale": 0,
             "images": [], "tags": []}
            for i in range(30)
        ]
        return json.dumps(items)

    monkeypatch.setattr(scraper, "get", fake_get)

    import sites.curiouspop as curiouspop_module

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert len(calls) == curiouspop_module.MAX_PAGES
    assert len(products) == curiouspop_module.MAX_PAGES * 30
    assert "max_pages" in caplog.text


def test_non_json_response_raises(monkeypatch):
    """The runner materialises fetch() with list(); a broken endpoint must
    raise rather than silently look like an empty (sold-out) catalogue."""
    scraper = CuriousPop(http=None)
    monkeypatch.setattr(scraper, "get", lambda url, **kw: "<html>not json</html>")

    import pytest

    with pytest.raises(ValueError):
        list(scraper.fetch())


def test_non_list_json_response_raises(monkeypatch):
    scraper = CuriousPop(http=None)
    monkeypatch.setattr(scraper, "get", lambda url, **kw: json.dumps({"error": "nope"}))

    import pytest

    with pytest.raises(ValueError):
        list(scraper.fetch())

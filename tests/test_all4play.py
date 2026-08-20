import json
from collections import Counter
from pathlib import Path

from scraper.filters import is_target
from scraper.models import Availability, Game
from scraper import woocommerce
from sites import all4play
from sites.all4play import All4Play

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "all4play_pokemon.json"
ONE_PIECE = FIXTURES / "all4play_one_piece.json"
PRECOMMANDE = FIXTURES / "all4play_precommande_sample.json"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse(items: list[dict], game: Game):
    scraper = All4Play(http=None)  # _parse_item doesn't touch the network
    return [p for raw in items if (p := scraper._parse_item(raw, game)) is not None]


def _pokemon():
    return _parse(_load(POKEMON), Game.POKEMON)


def _one_piece():
    return _parse(_load(ONE_PIECE), Game.ONE_PIECE)


def test_fixtures_parse_to_expected_counts():
    assert len(_pokemon()) == 42
    assert len(_one_piece()) == 22


def test_no_duplicate_ids_within_a_category():
    for products in (_pokemon(), _one_piece()):
        ids = {p.id for p in products}
        assert len(ids) == len(products)


def test_game_is_stamped_per_listing():
    assert all(p.game == Game.POKEMON for p in _pokemon())
    assert all(p.game == Game.ONE_PIECE for p in _one_piece())


def test_in_stock_product_fields():
    """id 13149: priced, in stock, no precommande tag → IN_STOCK."""
    p = next(p for p in _pokemon() if p.id == "13149")
    assert p.name == "Pokémon - Deck de combat de ligue Mewtwo"
    assert p.url == "https://all4play.fr/produit/pokemon-deck-de-combat-de-ligue-mewtwo/"
    assert p.price == "34,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Deck, Pokemon"
    assert p.image_url == (
        "https://all4play.fr/wp-content/uploads/2026/01/"
        "pokemon-deck-combat-de-ligue-mewtwoex-de-la-team-rocket.jpg"
    )


def test_zero_price_not_purchasable_maps_to_coming_soon_with_no_price():
    """id 1866: price '0', not purchasable → COMING_SOON, price stripped."""
    p = next(p for p in _pokemon() if p.id == "1866")
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_missing_image_is_none():
    """id 1846: COMING_SOON with an empty images list."""
    p = next(p for p in _pokemon() if p.id == "1846")
    assert p.image_url is None
    assert p.availability == Availability.COMING_SOON


def test_priced_but_out_of_stock_maps_to_out_of_stock():
    """id 2091: priced accessory, not in stock → OUT_OF_STOCK (still priced)."""
    p = next(p for p in _pokemon() if p.id == "2091")
    assert p.price == "9,00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_html_entity_in_category_name_is_unescaped():
    """id 1846: category 'Booster &amp; Display' must unescape to '&'."""
    p = next(p for p in _pokemon() if p.id == "1846")
    assert p.category == "Booster & Display, Pokemon"
    assert "&amp;" not in p.category


def test_open_preorder_sample_maps_to_preorder():
    """The one live open-pre-order example: priced, in stock, 'precommande'
    category → PREORDER (id 17410, a Riftbound display used as the signal
    example — not itself a target game)."""
    scraper = All4Play(http=None)
    raw = _load(PRECOMMANDE)[0]
    p = scraper._parse_item(raw, Game.OTHER)
    assert p.id == "17410"
    assert p.price == "124,90 €"
    assert p.availability == Availability.PREORDER


def test_availability_counts_match_recon():
    pk = Counter(p.availability for p in _pokemon())
    assert pk[Availability.IN_STOCK] == 4
    assert pk[Availability.COMING_SOON] == 2
    assert pk[Availability.OUT_OF_STOCK] == 36
    assert pk[Availability.PREORDER] == 0

    op = Counter(p.availability for p in _one_piece())
    assert op[Availability.IN_STOCK] == 1
    assert op[Availability.OUT_OF_STOCK] == 21


def test_availability_matches_raw_signals_for_every_product():
    """Property check across every fixture product, so a fixture refresh can't
    silently break the mapping without failing on the specific product."""
    scraper = All4Play(http=None)
    for path, game in ((POKEMON, Game.POKEMON), (ONE_PIECE, Game.ONE_PIECE)):
        for raw in _load(path):
            product = scraper._parse_item(raw, game)
            price_minor = (raw.get("prices") or {}).get("price", "0")
            in_stock = bool(raw.get("is_in_stock"))
            slugs = [c.get("slug") for c in (raw.get("categories") or [])]
            if price_minor in (None, "", "0"):
                expected = Availability.COMING_SOON
            elif in_stock:
                expected = (
                    Availability.PREORDER
                    if "precommande" in slugs
                    else Availability.IN_STOCK
                )
            else:
                expected = Availability.OUT_OF_STOCK
            assert product.availability == expected, product.name


def test_target_products_are_matched_by_central_filtering():
    """Every parsed product should be caught by is_target against the game
    keywords — the category carries the game word even when the name doesn't."""
    keywords = ["pokemon", "one piece"]
    for products in (_pokemon(), _one_piece()):
        for p in products:
            assert is_target(p, keywords, []), p.name


def test_priced_not_purchasable_sellout_stays_out_of_stock_and_keeps_price():
    """A priced item WooCommerce marks is_purchasable=False (out of stock, no
    backorder) must map to OUT_OF_STOCK — not COMING_SOON — and keep its price,
    so PRICE_CHANGED can still fire and a restock reads as BACK_IN_STOCK."""
    scraper = All4Play(http=None)
    raw = {
        "id": 999,
        "name": "Pokémon - Display épuisé",
        "permalink": "https://all4play.fr/produit/display-epuise/",
        "prices": {"price": "9990", "currency_minor_unit": 2},
        "is_purchasable": False,
        "is_in_stock": False,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw, Game.POKEMON)
    assert p.price == "99,90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_relative_image_src_is_made_absolute():
    scraper = All4Play(http=None)
    raw = {
        "id": 1000,
        "name": "Pokémon - Booster",
        "permalink": "https://all4play.fr/produit/booster/",
        "prices": {"price": "500", "currency_minor_unit": 2},
        "is_in_stock": True,
        "images": [{"src": "/wp-content/uploads/2026/01/booster.jpg"}],
        "categories": [],
    }
    p = scraper._parse_item(raw, Game.POKEMON)
    assert p.image_url == "https://all4play.fr/wp-content/uploads/2026/01/booster.jpg"


def test_product_without_id_is_skipped():
    scraper = All4Play(http=None)
    assert scraper._parse_item({"name": "No id"}, Game.POKEMON) is None


def test_fetch_makes_one_request_per_category(monkeypatch):
    """Both catalogues are a single page, so a full run is exactly 2 requests
    (1 Pokémon page + 1 One Piece page), per the spec's request budget."""
    scraper = All4Play(http=None)
    calls: list[str] = []
    pages = {
        "pokemon": _load(POKEMON),
        "one-piece": _load(ONE_PIECE),
    }

    def fake_get(url, **kwargs):
        calls.append(url)
        for slug, data in pages.items():
            if f"category={slug}&" in url:
                return json.dumps(data)
        return "[]"

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    assert len(products) == 64
    assert len(calls) == 2
    assert all("per_page=100" in u for u in calls)


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    """A WAF/edge cache serving a full page for every ?page must not spin an
    unbounded loop — MAX_PAGES bounds it (per category) and logs a warning."""
    scraper = All4Play(http=None)
    full_page = json.dumps(
        [
            {"id": i, "name": f"x{i}", "permalink": f"https://all4play.fr/p{i}"}
            for i in range(1, woocommerce.PAGE_SIZE + 1)
        ]
    )

    def fake_get(url, **kwargs):
        return full_page

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    # Two categories, each capped at MAX_PAGES full pages.
    assert len(products) == 2 * woocommerce.MAX_PAGES * woocommerce.PAGE_SIZE
    assert "page cap" in caplog.text


def test_non_json_response_ends_pagination_without_raising(monkeypatch, caplog):
    scraper = All4Play(http=None)

    def fake_get(url, **kwargs):
        return "<html>Attention Required! | Cloudflare</html>"

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert products == []
    assert "non-JSON response" in caplog.text


def test_json_error_object_ends_pagination_without_raising(monkeypatch, caplog):
    """A 4xx that returns a JSON *object* (WooCommerce REST error body) decodes
    cleanly but is not the product array — it must stop pagination, not crash
    on iterating dict keys."""
    scraper = All4Play(http=None)

    def fake_get(url, **kwargs):
        return json.dumps({"code": "rest_invalid_param", "message": "bad"})

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert products == []
    assert "expected a JSON array" in caplog.text

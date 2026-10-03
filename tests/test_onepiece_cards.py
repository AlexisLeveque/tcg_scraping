import json
from pathlib import Path

from scraper.models import Availability
from sites.onepiece_cards import OnePieceCards

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "onepiece-cards.json"


def _parse_fixture(kind: str = "released"):
    scraper = OnePieceCards(http=None)  # _parse_product doesn't touch the network
    data = json.loads(FIXTURE.read_text())
    return [
        p
        for prod in data["products"]
        if (p := scraper._parse_product(prod, kind)) is not None
    ]


def test_parses_all_products_in_collection():
    products = _parse_fixture()
    # fixtures/onepiece-cards.json is the saved response for displays-et-boosters-eng.
    assert len(products) == 47


def test_in_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "15383690051849")
    assert p.name == (
        "Devil Fruits Collection Vol.3 [DF-03] – Ope Ope no Mi – One Piece TCG (ENG)"
    )
    assert p.url == (
        "https://onepiece-cards.com/products/"
        "df-03-devil-fruits-collection-vol-3-flame-flame-fruit-op08"
    )
    assert p.price == "39.00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.language == "en"


def test_out_of_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "15556096295177")
    assert p.name == "OP16 Display Box - 24 boosters - The time of battle - ENG"
    assert p.price == "192.00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "One Piece Display"
    assert p.language == "en"


def test_category_carries_the_game_so_the_keyword_gate_tracks_the_product():
    # Titles rarely say "One Piece"; the category is what makes them targeted.
    from config import EXCLUDE_KEYWORDS, KEYWORDS
    from scraper.filters import is_target

    products = _parse_fixture()
    assert all("One Piece" in p.category for p in products)
    assert all(is_target(p, KEYWORDS, EXCLUDE_KEYWORDS) for p in products)


def test_multi_variant_uses_cheapest_available_variant():
    scraper = OnePieceCards(http=None)
    raw = {
        "id": 1,
        "handle": "op17-display",
        "title": "OP17 Display Box - 24 boosters - ENG",
        "product_type": "Display",
        "tags": ["Eng"],
        "variants": [
            {"title": "Case", "price": "1150.00", "available": True},
            {"title": "Display", "price": "192.00", "available": True},
            {"title": "Sold out one", "price": "10.00", "available": False},
        ],
    }
    p = scraper._parse_product(raw, "released")
    assert p.price == "192.00 €"
    assert p.availability == Availability.IN_STOCK


def test_multi_variant_out_of_stock_when_no_variant_available():
    scraper = OnePieceCards(http=None)
    raw = {
        "id": 2,
        "handle": "x",
        "title": "X",
        "variants": [
            {"price": "20.00", "available": False},
            {"price": "10.00", "available": False},
        ],
    }
    p = scraper._parse_product(raw, "released")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "10.00 €"


def test_fetch_dedupes_a_product_listed_in_two_collections():
    """Same id in a pre-order feed and a released collection → one product,
    keeping the most orderable reading rather than the last one seen."""

    class _FakeHttp:
        # **kwargs absorbs the fetching policy BaseScraper.get_json applies
        # (impersonate / throttle_group) — see tests/test_throttle_groups.py.
        seen: list[dict] = []

        def get_json(self, url, **kwargs):
            self.seen.append(kwargs)
            raw = {
                "id": 42,
                "handle": "op17-display",
                "title": "OP17 Display Box - ENG",
                "product_type": "Display",
                "tags": ["Eng"],
                "variants": [{"price": "192.00", "available": True}],
            }
            if "precommandes-en-cours" in url:
                return {"products": [raw]}
            if "displays-et-boosters-eng" in url:
                return {"products": [raw]}
            return {"products": []}

    http = _FakeHttp()
    products = list(OnePieceCards(http=http).fetch())
    assert len(products) == 1
    assert products[0].availability == Availability.IN_STOCK
    # Every request carries the Shopify policy. Fetching via `self.http` instead
    # silently dropped both and earned the site a 429 on 2026-07-29.
    assert http.seen and all(
        kw["impersonate"] == "chrome" and kw["throttle_group"] == "shopify"
        for kw in http.seen
    )


def test_coming_soon_kind_forces_coming_soon():
    p = next(
        p
        for p in _parse_fixture(kind="coming_soon")
        if p.id == "15383690051849"
    )
    assert p.availability == Availability.COMING_SOON


def test_preorder_kind_with_unavailable_variant_falls_back_to_coming_soon():
    p = next(
        p
        for p in _parse_fixture(kind="preorder")
        if p.id == "15556096295177"
    )
    assert p.availability == Availability.COMING_SOON


# --- 2026-10-03 coverage audit -------------------------------------------------

# The live `cartes-francaises` collection: six ST-23→28 FR starter decks, four
# FR blisters and DP07 — products listed in none of the other collections.
FRANCAISES_FIXTURE = FIXTURE.parent / "onepiece-cards_francaises.json"


def test_french_collection_is_fetched(monkeypatch):
    scraper = OnePieceCards(http=None)
    calls: list[str] = []

    def fake_get_json(url, **kwargs):
        calls.append(url)
        if "/cartes-francaises/" in url:
            return json.loads(FRANCAISES_FIXTURE.read_text())
        return {"products": []}

    monkeypatch.setattr(scraper, "get_json", fake_get_json)
    products = list(scraper.fetch())
    assert len(calls) == 9
    assert len(products) == 11


def test_french_products_parse_as_tracked_french_sealed():
    import config
    from scraper.filters import is_target

    scraper = OnePieceCards(http=None)
    data = json.loads(FRANCAISES_FIXTURE.read_text())
    products = [scraper._parse_product(p, "released") for p in data["products"]]
    assert all(p is not None for p in products)
    st23 = next(p for p in products if p.id == "15205999902985")
    assert st23.name == "ST-23 FR Shanks - Starter Deck - Deck de démarrage Rouge"
    assert st23.availability == Availability.OUT_OF_STOCK
    for p in products:
        assert p.language == "fr"
        assert p.category.startswith("One Piece")
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_french_shelf_never_overrides_a_preorder_feed(monkeypatch):
    """`cartes-francaises` is a language shelf, not a released one: a French
    pre-order listed there *and* in `precommandes-en-cours` stays a PREORDER,
    so its later release can fire RELEASED."""
    data = json.loads(FRANCAISES_FIXTURE.read_text())
    item = data["products"][0]
    for v in item["variants"]:
        v["available"] = True
    scraper = OnePieceCards(http=None)

    def fake_get_json(url, **kwargs):
        if "/precommandes-en-cours/" in url or "/cartes-francaises/" in url:
            return {"products": [item]}
        return {"products": []}

    monkeypatch.setattr(scraper, "get_json", fake_get_json)
    [product] = list(scraper.fetch())
    assert product.availability == Availability.PREORDER

"""Offline tests for the PokemonShop scraper.

Fixture (fixtures/pokemonshop.json) is the real single-page products.json
response (242 products). All tests parse it directly via ``_parse_product()``
— no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.pokemonshop import MAX_PAGES, PokemonShop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "pokemonshop.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all():
    scraper = PokemonShop(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in _load_raw()
        if (p := scraper._parse_product(raw)) is not None
    ]


def test_parses_all_products():
    assert len(_parse_all()) == 242


def test_no_duplicate_ids():
    ids = {p.id for p in _parse_all()}
    assert len(ids) == 242


def test_in_stock_product_fields():
    p = next(p for p in _parse_all() if p.id == "10565959647498")
    assert p.name == "Pokémon ME05 display Nuit Noire ME5 Fr"
    assert p.url == "https://www.pokemonshop.fr/products/pokemon-me05-display-nuit-noire-me5-fr"
    assert p.price == "219.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Display"
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0655/9344/2570/files/"
        "displayme05nuitnoire_1.png?v=1783947340"
    )
    assert p.release is None


def test_out_of_stock_ordinary_release_not_coming_soon():
    """No 'Préco' marker + not available -> OUT_OF_STOCK, not COMING_SOON —
    this is an already-released item currently out of stock, so a restock
    must fire BACK_IN_STOCK rather than a wrong PREORDER_OPEN."""
    p = next(p for p in _parse_all() if p.id == "10538793730314")
    assert p.name == "Pokémon Coffret 30 Ans Collection Premiers Partenaires Série 2 FR"
    assert p.price == "34.90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_coming_soon_preorder_title_not_available():
    """'Préco' marker in the title + not available -> COMING_SOON (announced
    pre-order, not yet orderable)."""
    p = next(p for p in _parse_all() if p.id == "10545778753802")
    assert p.name == "Yu-Gi-Oh! Display x 24 Boosters Les Origines Du Chaos FR Préco"
    assert p.url == (
        "https://www.pokemonshop.fr/products/"
        "yu-gi-oh-display-x-24-boosters-les-origines-du-chaos-fr-preco"
    )
    assert p.price == "74.90 €"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Yugioh"


def test_preorder_open_when_available_and_title_says_preco():
    """Same title marker but available:true -> PREORDER (pre-order open),
    even though no live row in the fixture currently exercises this branch."""
    scraper = PokemonShop(http=None)
    raw = {
        "id": 999,
        "handle": "pokemon-fake-preco-open",
        "title": "Pokémon Coffret Fictif Préco",
        "variants": [{"available": True, "price": "49.90"}],
        "images": [],
        "product_type": "Coffret",
    }
    product = scraper._parse_product(raw)
    assert product is not None
    assert product.availability == Availability.PREORDER


def test_skips_product_with_no_variants():
    scraper = PokemonShop(http=None)
    raw = {
        "id": 1,
        "handle": "no-variants",
        "title": "No Variants",
        "variants": [],
        "images": [],
        "product_type": "Coffret",
    }
    assert scraper._parse_product(raw) is None


def test_skips_product_with_no_id_or_no_handle():
    """No id = nothing stable to dedup on; no handle = a dead /products/ link."""
    scraper = PokemonShop(http=None)
    base = {
        "title": "Pokémon Coffret Fictif",
        "variants": [{"available": True, "price": "9.90"}],
        "images": [],
        "product_type": "Coffret",
    }
    assert scraper._parse_product({**base, "handle": "h"}) is None          # no id
    assert scraper._parse_product({**base, "id": 1, "handle": None}) is None  # no handle


def test_available_and_price_taken_across_all_variants():
    """A sold-out first variant must not hide a buyable second one: reading
    variants[0] only would emit OUT_OF_STOCK, and NOTIFY_ONLY_ORDERABLE would
    then silently drop every alert for a product you can actually buy. The
    quoted price is the cheapest *orderable* variant."""
    scraper = PokemonShop(http=None)
    raw = {
        "id": 2,
        "handle": "multi-variant",
        "title": "Pokémon Display Fictif",
        "variants": [
            {"available": False, "price": "199.90"},
            {"available": True, "price": "229.90"},
            {"available": True, "price": "219.90"},
        ],
        "images": [],
        "product_type": "Display",
    }
    p = scraper._parse_product(raw)
    assert p.availability == Availability.IN_STOCK
    assert p.price == "219.90 €"


def test_zero_placeholder_price_reads_as_no_price():
    """Shopify's "0.00" placeholder must not pass through as a real price: diff
    would fire PRICE_APPEARED at 0 €, then a bogus drop when the real price
    lands."""
    scraper = PokemonShop(http=None)
    raw = {
        "id": 3,
        "handle": "placeholder-price",
        "title": "Pokémon Coffret Fictif Préco",
        "variants": [{"available": False, "price": "0.00"}],
        "images": [],
        "product_type": "Coffret",
    }
    p = scraper._parse_product(raw)
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def _page(n_items: int, start: int = 1) -> str:
    return json.dumps({"products": [
        {"id": i, "title": f"P{i}", "handle": f"p{i}", "product_type": "Display",
         "variants": [{"available": True, "price": "1.00"}], "images": []}
        for i in range(start, start + n_items)
    ]})


def test_fetch_costs_exactly_one_request():
    """The acceptance criterion from specs/pokemonshop.md: today's 242-product
    catalogue is under the 250 cap, so a run must cost exactly 1 request. A
    regression to N requests/run would otherwise pass CI unnoticed."""
    scraper = PokemonShop(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _page(242)

    scraper.get = fake_get
    products = list(scraper.fetch())

    assert len(calls) == 1
    assert "limit=250" in calls[0]
    assert len(products) == 242


def test_fetch_paginates_when_a_full_page_comes_back():
    scraper = PokemonShop(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _page(250) if "page=1" in url else _page(1, start=251)

    scraper.get = fake_get
    products = list(scraper.fetch())

    assert len(calls) == 2
    assert len(products) == 251


def test_fetch_is_bounded_by_max_pages(caplog):
    """An endpoint that ignores ?page and keeps returning a full page must not
    spin an unbounded request loop in the synchronous run."""
    scraper = PokemonShop(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _page(250)

    scraper.get = fake_get
    with caplog.at_level("WARNING"):
        list(scraper.fetch())

    assert len(calls) == MAX_PAGES
    assert "cap" in caplog.text


def test_fetch_survives_non_json_and_non_object_bodies(caplog):
    """A Cloudflare interstitial (non-JSON) or an edge error page that is valid
    JSON but not an object must end pagination cleanly, not raise out of
    fetch()."""
    for body in ("<html>Just a moment...</html>", "null"):
        scraper = PokemonShop(http=None)
        scraper.get = lambda url, _b=body, **kwargs: _b
        with caplog.at_level("WARNING"):
            assert list(scraper.fetch()) == []

import json
import re
from datetime import date
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from scraper import woocommerce
from sites import pokemoms
from sites.pokemoms import Pokemoms

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "pokemoms_pokemon.json"
POKEMON_TRIPACK = FIXTURES / "pokemoms_pokemon_tripack.json"
ONE_PIECE = FIXTURES / "pokemoms_one_piece.json"


def _load(path: Path) -> list[dict]:
    # JSON fixtures, not HTML — json.loads(read_bytes()) is fine (no encoding
    # sniffing needed the way a saved HTML page would).
    return json.loads(path.read_bytes())


def _parse(items: list[dict], game_label: str):
    scraper = Pokemoms(http=None)  # _parse_item doesn't touch the network
    return [
        p for raw in items if (p := scraper._parse_item(raw, game_label)) is not None
    ]


def _all_products():
    """Every product across the 3 category fixtures, deduped by id the way
    the engine's own state (keyed by Product.id) naturally would."""
    parsed = (
        _parse(_load(POKEMON), "Pokémon")
        + _parse(_load(POKEMON_TRIPACK), "Pokémon")
        + _parse(_load(ONE_PIECE), "One Piece")
    )
    by_id = {}
    for p in parsed:
        by_id[p.id] = p
    return list(by_id.values())


def test_fixtures_parse_to_14_pokemon_plus_12_one_piece():
    products = _all_products()
    assert len(products) == 26
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 26


def test_accessory_items_are_excluded():
    """The 2 'Protection Acrylique' card protectors mis-categorized into the
    410 tree must not be yielded as sealed TCG product."""
    products = _all_products()
    ids = {p.id for p in products}
    assert "57629" not in ids
    assert "57620" not in ids


def test_shared_id_across_410_and_419_dedupes_to_one_product():
    """57553 ('Tripack ME03 Equilibre Parfait') appears in both category=410
    and category=419 — the engine's id-based dedup collapses it to one."""
    parsed = _parse(_load(POKEMON), "Pokémon") + _parse(
        _load(POKEMON_TRIPACK), "Pokémon"
    )
    matches = [p for p in parsed if p.id == "57553"]
    assert len(matches) == 2  # both raw occurrences parse fine on their own
    # but the combined, deduped product set only has 14 unique Pokémon ids.
    by_id = {p.id: p for p in parsed}
    assert len(by_id) == 14


def test_in_stock_product_fields():
    p = next(p for p in _all_products() if p.id == "59898")
    assert p.name == "[FR] Coffret Premium Mega Amphinobi Ex"
    assert p.url == "https://pokemoms.fr/boutique/fr-coffret-premium-mega-amphinobi-ex/"
    assert p.price == "50,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Coffrets"


def test_out_of_stock_product_with_past_release_date():
    """59911 has a stated release date of 17 JUILLET 2026, but relative to
    the real current date (2026-07-30) that's already past -> OUT_OF_STOCK,
    not COMING_SOON."""
    p = next(p for p in _all_products() if p.id == "59911")
    assert p.name == "[FR] Elite Trainer Box Pokemon ME05 Nuit Noire"
    assert p.price == "65,00 €"
    assert p.release == "17 JUILLET 2026"
    assert p.availability == Availability.OUT_OF_STOCK


def test_coming_soon_branch_via_injected_earlier_today():
    """No item is naturally COMING_SOON at recon time (every out-of-stock
    item's stated release date has already passed) -- exercise the branch
    deterministically by injecting an earlier `today` into `_availability`
    directly, per the spec's suggested skeleton."""
    raws = {r["id"]: r for r in _load(POKEMON)}
    for target_id in (59911, 59913):
        raw = raws[target_id]
        assert raw["is_in_stock"] is False
        assert raw["is_on_backorder"] is False
        scraper = Pokemoms(http=None)
        _, release_date = scraper._release(raw["short_description"])
        assert release_date == date(2026, 7, 17)
        availability = scraper._availability(
            is_in_stock=False,
            is_on_backorder=False,
            release_date=release_date,
            today=date(2026, 6, 1),
        )
        assert availability == Availability.COMING_SOON


def test_preorder_rule_is_shipped_but_unexercised_by_the_fixtures():
    """Rule 1 (is_in_stock and is_on_backorder -> PREORDER) is implemented
    per the owner's decision, even though no live example exists yet: every
    sampled product has is_on_backorder=False, so it never fires today, but
    it self-corrects the day a real pre-order-via-backorder product appears."""
    assert (
        Pokemoms._availability(is_in_stock=True, is_on_backorder=True, release_date=None)
        == Availability.PREORDER
    )
    assert all(p.availability != Availability.PREORDER for p in _all_products())


def test_category_folds_the_game_label_into_the_specific_type():
    """Real Pokémon products whose name never says "pokemon" (e.g. id 59911,
    "[FR] Elite Trainer Box Pokemon ME05 Nuit Noire" does, but id 60344
    "Deck combat de ligue Mega Lucario Ex" does not) still need "Pokémon"
    somewhere in name+category, or the central `filters.is_target` keyword
    gate silently drops them from tracking entirely."""
    p = next(p for p in _all_products() if p.id == "59911")
    assert p.category == "Pokémon ETB"
    p2 = next(p for p in _all_products() if p.id == "40867")
    assert p2.category == "Pokémon Duo / Tripack"
    p3 = next(p for p in _all_products() if p.id == "60344")
    assert p3.category == "Pokémon Deck"


def test_one_piece_category_is_not_awkwardly_doubled():
    """The One Piece leaf category is already named 'One Piece TCG', so
    folding in the 'One Piece' game label must not produce 'One Piece One
    Piece TCG'."""
    p = next(p for p in _all_products() if p.id == "44171")
    assert p.category == "One Piece TCG"


def test_every_non_accessory_product_is_tracked_by_the_central_keyword_gate():
    """Regression guard for the failure mode documented in
    category-carries-game-and-type: several real product names (e.g. 60344,
    59898, 59783, 59787, 59475, 59213, 57553, 56347, 45055, 33678, 40867)
    never mention "pokemon"/"one piece" at all, and the recon spec's category
    rule strips the generic game tag in favour of a specific type — without
    the game label folded back into `category`, `is_target` would silently
    drop 10 of the 14 real Pokémon products from tracking."""
    for p in _all_products():
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), (
            p.id, p.name, p.category
        )


def test_name_html_entities_are_unescaped():
    p = next(p for p in _all_products() if p.id == "59787")
    assert "&#8217;" not in p.name
    assert "’" in p.name or "'" in p.name


def test_product_without_id_is_skipped():
    scraper = Pokemoms(http=None)
    assert scraper._parse_item({"name": "No id"}, "Pokémon") is None


def test_product_without_permalink_is_skipped():
    """url is load-bearing (the Discord alert links to it); an empty permalink
    would resolve to the site homepage, so the product is skipped instead."""
    scraper = Pokemoms(http=None)
    raw = {"id": 123, "name": "No permalink", "permalink": ""}
    assert scraper._parse_item(raw, "Pokémon") is None


def test_valid_json_but_non_list_body_ends_category_without_raising(monkeypatch, caplog):
    """A 200 with a JSON *object* (e.g. a WooCommerce error `{"code":...}`)
    slips past the JSONDecodeError guard; iterating it would raise
    AttributeError and discard every product already yielded. It must end the
    category cleanly, like the non-JSON case."""
    scraper = Pokemoms(http=None)
    good = _paginated_fake_get()

    def fake_get(url, **kwargs):
        if "category=410" in url:
            return json.dumps({"code": "woocommerce_rest_error", "message": "nope"})
        return good(url, **kwargs)

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    ids = {p.id for p in products}
    assert "40867" in ids  # category=419 still came through
    assert "44171" in ids  # category=525 still came through
    assert "expected a JSON array" in caplog.text


def test_no_price_maps_to_out_of_stock_when_not_in_stock_and_no_date():
    scraper = Pokemoms(http=None)
    raw = {
        "id": 999999,
        "name": "Test No Price",
        "permalink": "https://pokemoms.fr/boutique/test/",
        "prices": {"price": ""},
        "is_in_stock": False,
        "is_on_backorder": False,
        "short_description": "",
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw, "Pokémon")
    assert p.price is None
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon"


def test_one_piece_product_fields():
    p = next(p for p in _all_products() if p.id == "44171")
    assert "Display" in p.name
    assert p.price == "144,00 €"
    assert p.image_url is not None


def _paginated_fake_get():
    """Serve the real fixtures split by category, the way the live API
    paginates (all three fit on a single page today: 15, 2, 12 items)."""
    by_category = {
        410: _load(POKEMON),
        419: _load(POKEMON_TRIPACK),
        525: _load(ONE_PIECE),
    }

    def fake_get(url, **kwargs):
        m = re.search(r"category=(\d+)", url)
        category_id = int(m.group(1))
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(by_category[category_id] if page == 1 else [])

    return fake_get


def test_fetch_costs_exactly_three_requests(monkeypatch):
    """Request budget from the spec: 1 page each for category=410, 419, 525
    -> 3 requests/run."""
    scraper = Pokemoms(http=None)
    calls: list[str] = []
    fake_get = _paginated_fake_get()

    def wrapped(url, **kwargs):
        calls.append(url)
        return fake_get(url, **kwargs)

    monkeypatch.setattr(scraper, "get", wrapped)

    products = list(scraper.fetch())

    assert len(calls) == 3
    assert sum("category=410" in u for u in calls) == 1
    assert sum("category=419" in u for u in calls) == 1
    assert sum("category=525" in u for u in calls) == 1
    assert all("per_page=100" in u for u in calls)
    assert len({p.id for p in products}) == 26


def test_non_json_response_ends_that_category_without_raising(monkeypatch, caplog):
    """A Cloudflare/HTML error page must not raise out of fetch(): the runner
    materialises fetch() with list(), so an exception would discard every
    product already yielded, not just the failed page."""
    scraper = Pokemoms(http=None)
    good = _paginated_fake_get()

    def fake_get(url, **kwargs):
        if "category=410" in url:
            return "<html>Attention Required! | Cloudflare</html>"
        return good(url, **kwargs)

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    ids = {p.id for p in products}
    # category=419 and category=525 still come through despite 410 breaking.
    assert "40867" in ids
    assert any(p.startswith("5") for p in ids)  # a One Piece id came through
    assert "non-JSON" in caplog.text


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    scraper = Pokemoms(http=None)
    full_page = json.dumps(
        [
            {
                "id": i,
                "name": f"Pokémon – Display {i}",
                "permalink": f"https://pokemoms.fr/boutique/p{i}/",
                "prices": {"price": "1000"},
                "is_in_stock": True,
                "is_on_backorder": False,
                "short_description": "",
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

    assert len(calls) == 3 * woocommerce.MAX_PAGES
    assert "page cap" in caplog.text

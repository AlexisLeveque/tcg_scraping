import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

import scraper.dates_fr as dates_fr
import sites.hitndrop as hitndrop
from scraper.models import Availability
from sites.hitndrop import HitNDrop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "hitndrop_pokemon.json"
ONE_PIECE = FIXTURES / "hitndrop_one_piece.json"

# The fixtures were captured on this date (2026-07-19, per specs/hitndrop.md);
# every "Date de sortie" found is in the past relative to it. Freeze "today"
# so the future/past comparison stays deterministic in CI.
FROZEN_TODAY = date(2026, 7, 19)


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: FROZEN_TODAY)


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text())["products"]


def _parse(products: list[dict], game_label: str):
    scraper = HitNDrop(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in products
        if (p := scraper._parse_product(raw, game_label)) is not None
    ]


def _pokemon_products():
    return _parse(_load(POKEMON), "Pokémon")


def _one_piece_products():
    return _parse(_load(ONE_PIECE), "One Piece")


def test_pokemon_fixture_parses_all_products():
    assert len(_pokemon_products()) == 84


def test_one_piece_fixture_parses_all_products():
    assert len(_one_piece_products()) == 11


def test_pokemon_in_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "8739254174019")
    assert p.name == "BOOSTER | Flammes Obsidiennes EV03 🇫🇷"
    assert p.url == "https://hitndrop.com/products/booster-flammes-obsidiennes-ev3-5"
    assert p.price == "7.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon BOOSTER"
    assert p.release is None  # no "Date de sortie" field on this product


def test_pokemon_out_of_stock_products_are_not_misclassified_as_coming_soon():
    """These 3 products (2 Pokémon + 1 One Piece) all have a past "Date de
    sortie" and available:false — they are sold-out released items, not
    pending pre-orders, despite having a release-date field at all.
    """
    pokemon = {p.id: p for p in _pokemon_products()}

    etb = pokemon["15328209731907"]
    assert etb.availability == Availability.OUT_OF_STOCK
    assert etb.release == "22 Mai 2026"
    assert etb.category == "Pokémon ETB"

    coffret = pokemon["15353751994691"]
    assert coffret.availability == Availability.OUT_OF_STOCK
    assert coffret.release == "19 Juin 2026"

    one_piece = {p.id: p for p in _one_piece_products()}
    display = one_piece["14860820382019"]
    assert display.availability == Availability.OUT_OF_STOCK
    assert display.release == "25 avril 2025"
    assert display.category == "One Piece DISPLAY"

    out_of_stock = [
        p
        for p in list(pokemon.values()) + list(one_piece.values())
        if p.availability == Availability.OUT_OF_STOCK
    ]
    assert len(out_of_stock) == 3


def test_category_carries_both_game_label_and_product_type():
    """``category`` must keep both halves — dropping either breaks a consumer.

    The game label feeds the keyword gate and routing; the ``product_type``
    feeds deal detection. The three displays this store typo'd as "DISLPAY"
    are the sharpest case: their titles identify neither the game nor the
    product type, so both halves have to come from ``category``.
    """
    pokemon = {p.id: p for p in _pokemon_products()}
    for product_id in ("15277687013699", "15328202457411", "15357392814403"):
        typo_display = pokemon[product_id]
        assert "DISLPAY" in typo_display.name  # sic — the store's own typo
        assert typo_display.category == "Pokémon DISPLAY"


def test_typo_display_survives_the_keyword_gate_and_reaches_the_deals_channel():
    """End-to-end guard on both halves of ``category``.

    A display whose title misspells "DISPLAY" and never says "Pokémon" must
    still (a) pass ``is_target`` — the runner drops it outright otherwise —
    and (b) qualify for the curated deals channel with a per-booster estimate.
    """
    import config
    from scraper.deal_alert import is_deal_alert
    from scraper.deals import pack_count
    from scraper.filters import is_target
    from scraper.models import Game

    pokemon = {p.id: p for p in _pokemon_products()}
    typo_display = pokemon["15328202457411"]
    assert "pokemon" not in typo_display.name.lower()  # the game label is all we have

    # (a) the game-label half — without it the runner never tracks this product
    assert is_target(typo_display, config.KEYWORDS, config.EXCLUDE_KEYWORDS) is True

    # (b) the product-type half — without it there is no display deal alert
    typo_display.game = Game.POKEMON
    typo_display.price = "179.90 €"
    assert pack_count(typo_display, config.DEAL_PACK_DEFAULTS) == (36, True)
    assert is_deal_alert(typo_display, config.DEAL_ALERT_RULES) is True


def test_availability_counts_across_both_collections():
    counts = Counter(
        p.availability for p in _pokemon_products() + _one_piece_products()
    )
    assert counts[Availability.IN_STOCK] == 92
    assert counts[Availability.OUT_OF_STOCK] == 3
    assert counts[Availability.COMING_SOON] == 0
    assert counts[Availability.PREORDER] == 0


def test_release_date_numeric_shape_is_parsed():
    p = next(p for p in _pokemon_products() if p.id == "9684205175107")
    assert p.release == "08/11/2024"
    assert p.availability == Availability.IN_STOCK  # past release, in stock


def test_release_date_bare_month_year_is_not_matched():
    """"Juin 2024" has no day, so RELEASE_RE intentionally does not match it
    (spec gotcha #3); release falls through to None rather than raising."""
    p = next(p for p in _pokemon_products() if p.id == "9254521012547")
    assert p.release is None


def test_is_future_parses_numeric_and_french_dates():
    assert dates_fr.is_future("31/07/2026") is True
    assert dates_fr.is_future("31 juillet 2026") is True
    assert dates_fr.is_future("25/05/2024") is False
    assert dates_fr.is_future("not a date") is False
    assert dates_fr.is_future("31 juin 2026") is False  # impossible calendar date


def test_coming_soon_and_preorder_branches_are_reachable():
    """Neither branch is exercised by live data yet (spec gotcha #1); prove
    the mechanism works for the next real pre-order this store lists."""
    scraper = HitNDrop(http=None)

    pending = {
        "id": 1,
        "title": "COFFRET | Future Set 🇫🇷",
        "handle": "future-set",
        "body_html": "<p>Date de sortie: 1 janvier 2099</p>",
        "variants": [{"price": "39.90", "available": False}],
    }
    p = scraper._parse_product(pending, "Pokémon")
    assert p.availability == Availability.COMING_SOON

    open_preorder = {**pending, "id": 2, "handle": "future-set-open"}
    open_preorder["variants"] = [{"price": "39.90", "available": True}]
    p2 = scraper._parse_product(open_preorder, "Pokémon")
    assert p2.availability == Availability.PREORDER


def test_product_without_image_src_is_still_parsed():
    scraper = HitNDrop(http=None)
    raw = {
        "id": 3,
        "title": "BOOSTER | Test 🇫🇷",
        "handle": "test-booster",
        "images": [{}],
        "variants": [{"price": "5.00", "available": True}],
    }
    p = scraper._parse_product(raw, "Pokémon")
    assert p.image_url is None


def test_fetch_dedupes_same_run_duplicate_ids(monkeypatch):
    """A product surfacing in both collections yields once, not twice."""
    scraper = HitNDrop(http=None)
    shared = {
        "id": 42,
        "title": "BOOSTER | Crossover 🇫🇷",
        "handle": "crossover",
        "variants": [{"price": "10.00", "available": True}],
    }
    monkeypatch.setattr(
        hitndrop, "iter_collection_products", lambda scraper, handle: iter([shared])
    )
    products = list(scraper.fetch())
    assert [p.id for p in products] == ["42"]

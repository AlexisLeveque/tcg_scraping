"""Offline tests for the Poké-Geek scraper.

Fixture (fixtures/poke_geek.json) is a curated 8-product subset of the real
1014-product live payload across the 7 scraped collections, hand-picked to cover
the multi-variant pricing traps, both games and three of the four Availability
branches (the fourth, PREORDER, has no live example — see specs/poke_geek.md
gotcha #4 — and is unit-tested directly). All tests parse it offline; no network
access is required.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

import config
from scraper import dates_fr
from scraper.deals import deal_info
from scraper.filters import detect_game, is_french_product, is_target
from scraper.models import Availability, Game
import sites.poke_geek as sites_poke_geek
from sites.poke_geek import PokeGeek

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "poke_geek.json"

# The fixture was captured on this date, and one product's release ("6 août
# 2026") is future only relative to it. Freeze "today" so the pre-order branch
# keeps testing what it was written to test instead of silently flipping to
# OUT_OF_STOCK — and CI going red — once that date passes.
FROZEN_TODAY = date(2026, 7, 25)


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: FROZEN_TODAY)

# Real Shopify product ids from the fixture, named by what each one guards.
NINJA_SPINNER = "15625032991052"   # multi-variant, dearer listed first
WHITE_FLARE = "14923796218188"     # multi-variant, cheap variant sold out
JUMBO = "15064382931276"           # multi-variant, second variant unavailable
OP16 = "15755903566156"            # One Piece, in stock
OP12 = "15515753840972"            # One Piece, "précommande" wording, unavailable
TRIPACK_ME02 = "15338549117260"    # Pokémon, "précommande" wording, unavailable
COLLECT_151 = "15074127774028"     # Pokémon, unavailable, no pre-order signal
YGO_ARCV = "15922925896012"        # future "Date de sortie", unavailable
KOREAN_SV11B = "15001957499212"    # drawn from the Korean single-language collection
GIFT_CARD = "15856631218508"       # "Carte cadeau" — must be dropped
BUNDLE_ETB = "15808029458764"      # "Date de sortie ETB   22 mai 2026" filler shape

# The language the collection each fixture product was drawn from supplies —
# i.e. what `fetch()` would pass. Only the single-language import collections
# set one; everything else comes from a mixed feed and stays None so the
# name heuristic decides.
_LANGUAGE = {
    KOREAN_SV11B: "kr",
    COLLECT_151: "cn",
}


def _parse_all() -> list:
    """Parse every fixture product (``_parse_product`` never touches the network)."""
    scraper = PokeGeek(http=None)
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]
    parsed = (
        scraper._parse_product(r, _LANGUAGE.get(str(r["id"]))) for r in raw
    )
    return [p for p in parsed if p is not None]


def _by_id(pid: str):
    return next(p for p in _parse_all() if p.id == pid)


def test_parses_all_products():
    """11 fixture products, minus the gift card the scraper drops."""
    assert len(_parse_all()) == 10


def test_no_duplicate_ids():
    products = _parse_all()
    assert len({p.id for p in products}) == len(products)


def test_required_fields_present():
    for p in _parse_all():
        assert p.id and p.name and p.url
        assert p.url.startswith("https://www.poke-geek.fr/products/")


def test_urls_are_absolute_and_handle_based():
    assert _by_id(OP16).url == (
        "https://www.poke-geek.fr/products/"
        "display-one-piece-card-game-op-16-the-moment-of-decisive-battle-japonais"
    )


def test_images_extracted():
    for p in _parse_all():
        assert p.image_url and p.image_url.startswith("http")


# --- pricing: the multi-variant traps (spec gotcha #1) ----------------------


def test_price_is_cheapest_when_dearer_variant_is_listed_first():
    """"Scellé (Shrink)" 107.90 is listed before "No Shrink" 96.90; both orderable."""
    assert _by_id(NINJA_SPINNER).price == "96.90 €"


def test_price_skips_a_sold_out_cheaper_variant():
    """Shrink 162.90 is sold out, No Shrink 195.90 is not — quote what you can buy."""
    assert _by_id(WHITE_FLARE).price == "195.90 €"


def test_price_ignores_unorderable_case_variant():
    """The 985.00 "case de 12" is unavailable; the orderable single is 77.90."""
    assert _by_id(JUMBO).price == "77.90 €"


def test_price_of_single_variant_product():
    assert _by_id(OP16).price == "149.90 €"


def test_sold_out_product_still_shows_its_listed_price():
    """Nothing orderable -> the cheapest listed price is the useful preview."""
    assert _by_id(COLLECT_151).price == "109.90 €"


# --- availability -----------------------------------------------------------


def test_in_stock_products():
    for pid in (NINJA_SPINNER, WHITE_FLARE, JUMBO, OP16):
        assert _by_id(pid).availability is Availability.IN_STOCK


def test_preorder_wording_when_unavailable_is_coming_soon():
    for pid in (OP12, TRIPACK_ME02):
        assert _by_id(pid).availability is Availability.COMING_SOON


def test_future_release_date_when_unavailable_is_coming_soon():
    """The date path, not the wording path — this body says no "précommande"."""
    p = _by_id(YGO_ARCV)
    assert p.release == "6 août 2026"
    assert p.availability is Availability.COMING_SOON


def test_unavailable_without_preorder_signal_is_out_of_stock():
    assert _by_id(COLLECT_151).availability is Availability.OUT_OF_STOCK


@pytest.mark.parametrize(
    ("available", "is_preorder", "expected"),
    [
        (True, True, Availability.PREORDER),
        (True, False, Availability.IN_STOCK),
        (False, True, Availability.COMING_SOON),
        (False, False, Availability.OUT_OF_STOCK),
    ],
)
def test_availability_mapping(available, is_preorder, expected):
    """All four branches, incl. PREORDER which has no live example (gotcha #4)."""
    assert PokeGeek._availability(available, is_preorder) is expected


# --- release date extraction (spec gotcha #3) -------------------------------


def test_release_date_extracted_from_body():
    assert _by_id(NINJA_SPINNER).release == "13 mars 2026"
    assert _by_id(JUMBO).release == "12 septembre 2025"


def test_past_release_date_does_not_make_an_orderable_item_a_preorder():
    p = _by_id(NINJA_SPINNER)
    assert p.release == "13 mars 2026"
    assert p.availability is Availability.IN_STOCK


def test_release_is_none_when_body_has_no_dated_label():
    assert _by_id(OP16).release is None


def test_release_date_survives_filler_between_label_and_date():
    """"Date de sortie ETB   22 mai 2026" — the label is not always adjacent."""
    assert _by_id(BUNDLE_ETB).release == "22 mai 2026"


# --- category / filtering ---------------------------------------------------


def test_category_is_product_type_verbatim():
    """No game injection, no tags — see spec gotcha #2."""
    assert _by_id(NINJA_SPINNER).category == "Display Pokémon"
    assert _by_id(OP16).category == "Display One Piece"
    assert _by_id(YGO_ARCV).category == "Deck Yu-Gi-Oh!"


def test_target_products_pass_the_central_filter():
    for pid in (NINJA_SPINNER, WHITE_FLARE, JUMBO, OP16, OP12, TRIPACK_ME02, COLLECT_151):
        assert is_target(_by_id(pid), config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_other_games_are_dropped_by_the_central_filter():
    """The store is multi-game; injecting a game label would have kept this."""
    assert not is_target(_by_id(YGO_ARCV), config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_game_detection_from_name_and_category():
    for pid in (NINJA_SPINNER, WHITE_FLARE, JUMBO, TRIPACK_ME02, COLLECT_151):
        p = _by_id(pid)
        assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is Game.POKEMON
    for pid in (OP16, OP12):
        p = _by_id(pid)
        assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is Game.ONE_PIECE


def test_language_tagged_imports_are_not_read_as_french():
    """A title that names its language is handled by the name heuristic alone."""
    assert not is_french_product(_by_id(NINJA_SPINNER))   # "– Japonais"
    assert is_french_product(_by_id(TRIPACK_ME02))        # untagged -> French


def test_collection_language_keeps_korean_stock_out_of_the_french_channel():
    """The regression the name heuristic cannot catch (spec gotcha #5).

    `filters._IMPORT_RE` has no Korean term, so this title ("… Coréen …") reads
    as French on the heuristic alone — which would make every Korean import
    eligible for the French-only curated deal channel. The language attached
    from the single-language collection is what prevents it.
    """
    korean = _by_id(KOREAN_SV11B)
    assert korean.language == "kr"
    assert not is_french_product(korean)


def test_chinese_import_language_is_set_from_its_collection():
    chinese = _by_id(COLLECT_151)
    assert chinese.language == "cn"
    assert not is_french_product(chinese)


def test_mixed_feed_products_keep_no_explicit_language():
    """None leaves the name heuristic in charge — see `_COLLECTIONS`."""
    for pid in (NINJA_SPINNER, TRIPACK_ME02, OP16):
        assert _by_id(pid).language is None


def test_language_codes_render_a_discord_flag():
    """Guard the codes against ISO drift: `_CODE_FLAGS` knows "kr"/"cn", not "ko"/"zh"."""
    from scraper.notify.discord import _CODE_FLAGS

    for pid in (KOREAN_SV11B, COLLECT_151):
        assert _CODE_FLAGS.get(_by_id(pid).language)


def test_gift_card_is_dropped():
    """It is Pokémon-named and orderable, so only a site-side skip stops it."""
    assert all(p.id != GIFT_CARD for p in _parse_all())


# --- deals ------------------------------------------------------------------


def test_pack_count_read_from_display_name():
    """"Boîte de 30 boosters" -> a real per-booster price, not an estimate."""
    p = _by_id(NINJA_SPINNER)
    info = deal_info(p, config.GREAT_DEAL_THRESHOLD, config.DEAL_PACK_DEFAULTS)
    assert info is not None
    assert info.pack_count == 30
    assert not info.estimated


@pytest.mark.parametrize(
    "product_type", ["Carte Pokémon", "Carte gradée Pokémon", "carte pokémon "]
)
def test_single_cards_are_dropped(product_type):
    """Singles flooded the collections on 2026-09-27; their product_type drops them."""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["products"][0]
    raw = {**raw, "product_type": product_type,
           "title": "Froussardine 16/103 — M6A – 30th CELEBRATION"}
    assert PokeGeek(http=None)._parse_product(raw) is None


def test_one_piece_card_products_are_kept():
    """"Carte One Piece" holds Premium Card Collections, not singles."""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))["products"][0]
    raw = {**raw, "product_type": "Carte One Piece",
           "title": "One Piece Card Game – Premium Card Collection Best Selection Vol.2"}
    assert PokeGeek(http=None)._parse_product(raw) is not None


# --- listings ---------------------------------------------------------------


def _shopify_product(pid: int, title: str, product_type: str = "Display Pokémon") -> dict:
    return {
        "id": pid,
        "title": title,
        "handle": f"p{pid}",
        "product_type": product_type,
        "variants": [{"price": "10.00", "available": True}],
    }


def _fake_store(monkeypatch, pages: dict[str, list[dict]]):
    """A PokeGeek whose ``get`` serves ``pages`` keyed by path, logging URLs."""
    scraper = PokeGeek(http=None)
    urls: list[str] = []

    def get(url):
        urls.append(url)
        path = url.removeprefix(scraper.base_url).split("?")[0]
        return json.dumps({"products": pages.get(path, [])})

    monkeypatch.setattr(scraper, "get", get)
    return scraper, urls


def test_fetch_reads_only_the_heads_of_the_new_listing_feeds(monkeypatch):
    """`nouveautes-restock` grew to 4482 products, ~4000 of them singles: 18 of
    25 requests a run (audit 2026-10-03). The new-listing net is now page 1 of
    the newest-first root listing and page 1 of `nouveautes-restock` (whose
    head stays sealed while singles pile up at its tail) — one request each,
    even when the page is full."""
    def full(first_id, first_title):
        page = [_shopify_product(first_id * 1000 + i, f"Carte {i}", "Carte Pokémon")
                for i in range(250)]
        page[0] = _shopify_product(first_id, first_title)
        return page

    scraper, urls = _fake_store(monkeypatch, {
        "/products.json": full(998, "Display Pokémon Nouveauté – Japonais"),
        "/collections/nouveautes-restock/products.json":
            full(999, "Booster Pokémon Prochain Set – Japonais"),
    })

    products = list(scraper.fetch())

    base = scraper.base_url
    assert [u for u in urls if "page=1" not in u] == []
    assert f"{base}/products.json?limit=250&page=1" in urls
    assert f"{base}/collections/nouveautes-restock/products.json?limit=250&page=1" in urls
    # One request per (single-page, here empty) collection, plus the two heads.
    assert len(urls) == 2 + len(sites_poke_geek._COLLECTIONS)
    # Both unfiled new listings are caught; the singles are dropped.
    assert sorted(p.id for p in products) == ["998", "999"]


def test_import_language_beats_the_root_head(monkeypatch):
    """The root head is mixed-language, so it is read first and a
    single-language import collection overrides it (last listing wins)."""
    item = _shopify_product(7, "Display Pokémon Coréen SV11B")
    scraper, _ = _fake_store(
        monkeypatch,
        {
            "/products.json": [item],
            "/collections/booster-japonais-unite/products.json": [item],
            "/collections/produit-scelle-coreen/products.json": [item],
        },
    )
    (product,) = list(scraper.fetch())
    assert product.language == "kr"

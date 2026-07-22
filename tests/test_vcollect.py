"""Offline tests for the Vcollect scraper.

Fixture (fixtures/vcollect.json) is a curated 8-product subset of the real
146-product catalogue, hand-picked to cover every availability/language branch
documented in specs/vcollect.md. All tests parse it directly via
``_parse_product()`` — no network access is required.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import config
from scraper.deal_alert import is_deal_alert
from scraper.filters import detect_game, is_french_product, is_target
from scraper.models import Availability, Game
from sites.vcollect import Vcollect

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "vcollect.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all():
    scraper = Vcollect(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in _load_raw()
        if (p := scraper._parse_product(raw)) is not None
    ]


def test_parses_all_products():
    assert len(_parse_all()) == 8


def test_no_duplicate_ids():
    ids = {p.id for p in _parse_all()}
    assert len(ids) == 8


def test_coming_soon_future_dated_japanese_prerelease():
    """available:false + a future 'Sortie au Japon' date -> COMING_SOON (not
    PREORDER — available is the sole orderability gate, release only splits
    the *orderable* case)."""
    p = next(p for p in _parse_all() if p.id == "10165999108424")
    assert p.name == "Display Storm Emeralda M6 : Japonais"
    assert p.url == "https://vcollect.fr/products/display-m6-storm-emeralda-japonais"
    assert p.price == "69.90 €"
    assert p.release == "31 juillet 2026"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon Display"
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0899/7853/6264/files/"
        "display-m6-storm-emeralda-japonais.webp?v=1784639294"
    )


def test_coming_soon_vague_quarter_french_announcement():
    """'4e trimestre 2026' has no exact day -> release is kept as raw text but
    release_date parses to None, so it doesn't matter for COMING_SOON anyway
    (available:false already decides it)."""
    p = next(p for p in _parse_all() if p.id == "10164470579528")
    assert p.name == "Bundle - 30e Anniversaire - Français"
    assert p.release == "4e trimestre 2026"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon Coffret"


def test_in_stock_japanese_display_with_past_release_date_and_multi_variant():
    """2 variants (Shrink 89.90 / No shrink 74.90, both orderable): the price
    must be the cheapest orderable one, NOT variants[0] — this store lists the
    dearer variant first. Past release date -> IN_STOCK, not PREORDER."""
    p = next(p for p in _parse_all() if p.id == "10165998944584")
    assert p.name == "Display Abyss Eye M5 : Japonais"
    assert p.price == "74.90 €"
    assert p.release == "22 mai 2026"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Display"


def test_in_stock_chinese_display():
    p = next(p for p in _parse_all() if p.id == "10165997601096")
    assert p.name == "Display Gem Pack Vol.5 CBB5C : Chinois"
    assert p.price == "44.90 €"
    assert p.release == "24 avril 2026"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Display"


def test_in_stock_evergreen_accessory_no_release():
    """Accessories have no 'Sortie*' row at all -> release is None, and with
    no release_date the orderable case defaults to IN_STOCK."""
    p = next(p for p in _parse_all() if p.id == "9648537796936")
    assert p.name == "Sleeves x100"
    assert p.release is None
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Accessoire"
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0899/7853/6264/files/"
        "sleeves-x100-classique-pokemon.jpg?v=1784620312"
    )


def test_coming_soon_no_characteristics_table_at_all():
    """Short-description product with no <table> in body_html -> release is
    None, and available:false -> COMING_SOON."""
    p = next(p for p in _parse_all() if p.id == "10164470710600")
    assert p.name == "Duo Pack Évoli - 30e Anniversaire - Français"
    assert p.release is None
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon Duopack"


def test_cn_bracket_tagged_item_with_no_image():
    """9/146 real products have no images at all -> image_url must be None,
    not an error."""
    p = next(p for p in _parse_all() if p.id == "9473343816008")
    assert p.name == "Coffret Pokémon Eevee Gift Box (Evoli évolution prismatique) [CN]"
    assert p.image_url is None
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon Coffret"


def test_category_makes_pokemon_products_pass_the_central_filter():
    """The load-bearing check: titles like 'Display Storm Emeralda M6 :
    Japonais' carry no literal 'pokemon' text, so only the injected category
    makes is_target()/detect_game() correctly classify these as Pokémon."""
    for p in _parse_all():
        assert is_target(p, ["one piece", "pokemon"], []), p.name
        assert (
            detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS)
            == Game.POKEMON
        ), p.name


def test_chinese_tagged_products_are_not_treated_as_french():
    """Regression guard for spec gotcha #3: scraper/filters.py's _LANG_CODE_RE
    / _LANG_WORD_RE were extended to recognize CN/CHN/chinois(es)/chinese, so
    a Chinese-import product must not be mis-tagged as French."""
    chinois_word = next(p for p in _parse_all() if p.id == "10165997601096")
    assert "Chinois" in chinois_word.name
    assert not is_french_product(chinois_word)

    cn_bracket = next(p for p in _parse_all() if p.id == "9473343816008")
    assert "[CN]" in cn_bracket.name
    assert not is_french_product(cn_bracket)


def _variant_raw(variants: list[dict]) -> dict:
    return {
        "id": 1, "title": "Display Test", "handle": "t",
        "product_type": "Display", "variants": variants, "images": [],
    }


def test_price_is_cheapest_orderable_variant_not_the_first():
    """The dearer "Shrink" variant is listed first on this store, so taking
    variants[0] would overstate the price and hide the item behind every price
    cap (watchlist max_price, deal rules, per-booster threshold)."""
    scraper = Vcollect(http=None)
    p = scraper._parse_product(_variant_raw([
        {"title": "Shrink", "available": True, "price": "89.90"},
        {"title": "No shrink", "available": True, "price": "74.90"},
    ]))
    assert p.price == "74.90 €"


def test_price_ignores_sold_out_cheaper_variant():
    """Quote a price you can actually pay: when the cheap variant is sold out,
    the alert must show the dearer one that is still orderable."""
    scraper = Vcollect(http=None)
    p = scraper._parse_product(_variant_raw([
        {"title": "Shrink", "available": True, "price": "89.90"},
        {"title": "No shrink", "available": False, "price": "74.90"},
    ]))
    assert p.price == "89.90 €"
    assert p.availability == Availability.IN_STOCK


def test_price_falls_back_to_cheapest_listed_when_nothing_orderable():
    """Nothing orderable -> COMING_SOON, and the cheapest listed price is the
    useful preview of what it will cost."""
    scraper = Vcollect(http=None)
    p = scraper._parse_product(_variant_raw([
        {"title": "Shrink", "available": False, "price": "89.90"},
        {"title": "No shrink", "available": False, "price": "74.90"},
    ]))
    assert p.price == "74.90 €"
    assert p.availability == Availability.COMING_SOON


def test_available_if_any_variant_is_orderable():
    """variants[0] alone would report COMING_SOON when the first variant (the
    one collectors buy out first) sells out while another is still in stock."""
    scraper = Vcollect(http=None)
    p = scraper._parse_product(_variant_raw([
        {"title": "Shrink", "available": False, "price": "89.90"},
        {"title": "No shrink", "available": True, "price": "74.90"},
    ]))
    assert p.availability == Availability.IN_STOCK
    assert p.price == "74.90 €"


def test_price_is_none_when_no_variant_has_a_usable_price():
    scraper = Vcollect(http=None)
    p = scraper._parse_product(_variant_raw([
        {"title": "Default", "available": False, "price": None},
    ]))
    assert p.price is None


def test_ordinal_first_of_month_release_parses(monkeypatch):
    """"1er août 2025" is how this site writes every 1st-of-the-month release;
    a plain "1 août" never appears. A naive parser drops it and a future
    release then reads as IN_STOCK, so PREORDER_OPEN never fires."""
    import scraper.dates_fr as dates_fr

    monkeypatch.setattr(dates_fr, "today", lambda: date(2025, 7, 15))
    s = Vcollect(http=None)
    raw = {
        "id": 42, "title": "Display Mega Brave M1L : Japonais",
        "handle": "mega-brave", "product_type": "Display",
        "body_html": (
            '<table><tbody><tr><th scope="row">Sortie au Japon</th>'
            "<td>1er août 2025</td></tr></tbody></table>"
        ),
        "variants": [{"available": True, "price": "84.90"}], "images": [],
    }
    p = s._parse_product(raw)
    assert p.release == "1er août 2025"
    assert p.availability == Availability.PREORDER

    monkeypatch.setattr(dates_fr, "today", lambda: date(2025, 9, 1))
    assert s._parse_product(raw).availability == Availability.IN_STOCK


def test_vague_quarter_release_is_not_future():
    """"4e trimestre 2026" has no day; it must degrade to not-future rather
    than raise or guess."""
    scraper = Vcollect(http=None)
    p = scraper._parse_product({
        "id": 7, "title": "Bundle Test", "handle": "b", "product_type": "Coffret",
        "body_html": (
            '<table><tbody><tr><th scope="row">Sortie</th>'
            "<td>4e trimestre 2026</td></tr></tbody></table>"
        ),
        "variants": [{"available": True, "price": "39.90"}], "images": [],
    })
    assert p.release == "4e trimestre 2026"
    assert p.availability == Availability.IN_STOCK


def test_accessories_do_not_reach_the_curated_deal_channel():
    """This store's acrylic protectors are named after the product they protect
    ("Protection acrylique Display"/"... ETB"/"... Dracaufeu Ultra Premium"), so
    without the accessory guard in deal_alert they'd match the display/etb/upc
    rules at ~20 € and be the ONLY products this site routed to the curated
    channel — 100% noise. Names and prices are the live ones.

    The generic guard lives in scraper/deal_alert.py (other sites list the same
    kind of accessory); this pins the site that motivated it.
    """
    scraper = Vcollect(http=None)
    for title, price in [
        ("Protection acrylique Display", "18.90"),
        ("Protection acrylique ETB", "22.90"),
        ("Protection acrylique Dracaufeu Ultra Premium", "34.90"),
        ("Protection acrylique Display Japonais", "12.00"),
    ]:
        p = scraper._parse_product({
            "id": 1, "title": title, "handle": "a", "product_type": "Accessoire",
            "variants": [{"available": True, "price": price}], "images": [],
        })
        p.game = Game.POKEMON
        assert not is_deal_alert(p, config.DEAL_ALERT_RULES), title


def test_product_without_id_is_skipped():
    scraper = Vcollect(http=None)
    assert scraper._parse_product({"title": "No id", "variants": [{"available": True}]}) is None


def test_product_without_handle_is_skipped():
    scraper = Vcollect(http=None)
    raw = {"id": 1, "title": "No handle", "variants": [{"available": True, "price": "1.00"}]}
    assert scraper._parse_product(raw) is None
    assert scraper._parse_product({**raw, "handle": None}) is None


def test_product_without_variants_is_skipped():
    scraper = Vcollect(http=None)
    assert scraper._parse_product(
        {"id": 1, "title": "No variants", "handle": "h", "variants": []}
    ) is None


def test_preorder_open_branch_future_release_and_available():
    """No live example exists today (spec gotcha #1) — exercise the documented,
    forward-looking branch directly: available:true + a future parseable
    release date -> PREORDER."""
    scraper = Vcollect(http=None)
    raw = {
        "id": 999,
        "title": "Display Pokémon Test",
        "handle": "test-preorder",
        "body_html": (
            '<table><tbody><tr><th scope="row">Sortie</th>'
            "<td>31 décembre 2099</td></tr></tbody></table>"
        ),
        "product_type": "Display",
        "variants": [{"available": True, "price": "59.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.availability == Availability.PREORDER
    assert p.release == "31 décembre 2099"


def test_fetch_paginates_and_stops_on_short_page(monkeypatch):
    scraper = Vcollect(http=None)
    calls: list[str] = []
    page1 = {"products": [{"id": i, "title": f"P{i}", "handle": f"p{i}",
                            "product_type": "Display",
                            "variants": [{"available": True, "price": "1.00"}],
                            "images": []} for i in range(1, 251)]}
    page2 = {"products": [{"id": 251, "title": "P251", "handle": "p251",
                            "product_type": "Display",
                            "variants": [{"available": True, "price": "1.00"}],
                            "images": []}]}

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url:
            return json.dumps(page1)
        return json.dumps(page2)

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    assert len(calls) == 2
    assert len(products) == 251
    assert all("limit=250" in u for u in calls)


def test_fetch_stops_after_single_short_page():
    """Today's live catalogue: 1 page of 146 products, well under the 250
    cap, so fetch must cost exactly 1 request."""
    scraper = Vcollect(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return json.dumps({"products": [
            {"id": i, "title": f"P{i}", "handle": f"p{i}", "product_type": "Display",
             "variants": [{"available": True, "price": "1.00"}], "images": []}
            for i in range(1, 147)
        ]})

    scraper.get = fake_get
    products = list(scraper.fetch())

    assert len(calls) == 1
    assert len(products) == 146


def test_fetch_survives_non_json_page(monkeypatch, caplog):
    scraper = Vcollect(http=None)

    def fake_get(url, **kwargs):
        if "page=1" in url:
            return json.dumps({"products": [
                {"id": i, "title": f"P{i}", "handle": f"p{i}", "product_type": "Display",
                 "variants": [{"available": True, "price": "1.00"}], "images": []}
                for i in range(1, 251)
            ]})
        return "<html>Just a moment...</html>"

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert len(products) == 250
    assert "non-JSON" in caplog.text

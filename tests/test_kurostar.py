"""Offline tests for the kurostar Shopify scraper (fixture is products.json)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from scraper.models import Availability
from sites.kurostar import Kurostar

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "kurostar.json"


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all():
    s = Kurostar(http=None)
    return [p for r in _raw() if (p := s._parse_product(r))]


def _item(release: str | None, available: bool, ptype="Display") -> dict:
    body = "<p>Langue : Français</p>"
    if release:
        day, month, year = release.split("/")
        body += f"<p>Date de sortie : {day}<span>/{month}/{year}</span></p>"
    return {
        "id": 1, "title": "Display TEST", "handle": "display-test",
        "body_html": body, "product_type": ptype, "tags": ["pokemon"],
        "vendor": "Pokémon", "images": [],
        "variants": [{"id": 2, "price": "100.00", "available": available}],
    }


def _fmt(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def test_counts_exclude_accessories():
    assert len(_raw()) == 532
    assert len(_parse_all()) == 411


def test_display_me6():
    p = next(p for p in _parse_all() if p.name == "Display ME6 Règne Delta")
    assert p.url == "https://kuro-star.com/products/pokemon-display-me6-regne-delta"
    assert p.price == "229.00 €"
    assert p.release == "06/11/2026"
    assert p.category == "Pokémon > Display"
    assert p.availability == Availability.IN_STOCK


def test_unique_ids_and_categories_carry_game():
    ps = _parse_all()
    assert len({p.id for p in ps}) == len(ps)
    assert any(p.category.startswith("One Piece > ") for p in ps)
    assert not any(p.category == "Sleeves" for p in ps)


def test_chinese_language():
    assert sum(p.language == "cn" for p in _parse_all()) == 11


def test_future_date_branches():
    s = Kurostar(http=None)
    future = _fmt(date.today() + timedelta(days=30))
    past = _fmt(date.today() - timedelta(days=30))
    assert s._parse_product(_item(future, True)).availability == Availability.PREORDER
    assert s._parse_product(_item(future, False)).availability == Availability.COMING_SOON
    assert s._parse_product(_item(past, True)).availability == Availability.IN_STOCK
    assert s._parse_product(_item(None, False)).availability == Availability.OUT_OF_STOCK
    assert s._parse_product(_item(future, True)).release == future


def test_accessory_dropped_and_empty_brackets_stripped():
    s = Kurostar(http=None)
    assert s._parse_product(_item(None, True, ptype="Sleeves")) is None
    it = _item(None, True)
    it["title"] = "[] Pokebox EV10 : Mewtwo []"
    assert s._parse_product(it).name == "Pokebox EV10 : Mewtwo"


def test_price_is_cheapest_orderable_not_first():
    it = _item(None, True)
    it["variants"] = [
        {"id": 2, "price": "50.00", "available": False},
        {"id": 3, "price": "90.00", "available": True},
        {"id": 4, "price": "80.00", "available": True},
    ]
    assert Kurostar(http=None)._parse_product(it).price == "80.00 €"


def test_two_digit_year_and_block_boundary():
    s = Kurostar(http=None)
    it = _item(None, True)
    it["body_html"] = "<p>Date de sortie : 23/04/26</p><p>2 decks</p>"
    assert s._parse_product(it).release == "23/04/26"


def test_textual_future_date_is_preorder():
    it = _item(None, True)
    it["body_html"] = "<p>Date de sortie : 12 décembre 2099</p>"
    assert Kurostar(http=None)._parse_product(it).availability == Availability.PREORDER


def test_language_from_body_and_tag():
    s = Kurostar(http=None)
    assert s._parse_product(_item(None, True)).language == "fr"
    it = _item(None, True)
    it["tags"] = ["pokemon", "chinois"]
    it["body_html"] = ""
    assert s._parse_product(it).language == "cn"


def test_vendor_is_game_fallback_when_tag_missing():
    it = _item(None, True)
    it["tags"] = []
    assert Kurostar(http=None)._parse_product(it).category == "Pokémon > Display"


def test_fixture_languages_observed():
    langs = [p.language for p in _parse_all()]
    assert langs.count("cn") >= 11
    assert langs.count("fr") > 300

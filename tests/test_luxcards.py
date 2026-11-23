"""Offline tests for the luxcards Shopify scraper."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.luxcards import Luxcards

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "luxcards.json"


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all() -> list:
    s = Luxcards(http=None)
    return [p for r in _raw() if (p := s._parse_product(r))]


def _item(title="Test", tags=("Pokemon",), ptype="Booster Box", available=True, body=""):
    return {
        "id": 1, "title": title, "handle": "x", "body_html": body, "tags": list(tags),
        "product_type": ptype, "images": [],
        "variants": [
            {"id": 2, "price": "120.00", "available": False},
            {"id": 3, "price": "100.00", "available": available},
        ],
    }


def test_counts_and_promo_excluded():
    assert len(_raw()) == 63
    ps = _parse_all()
    assert len(ps) == 62
    assert not any(p.name.startswith("Carte Promo") for p in ps)
    assert len({p.id for p in ps}) == 62


def test_tracked_count():
    tracked = [
        p for p in _parse_all()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 62


def test_op17_display():
    p = next(p for p in _parse_all() if p.name.startswith("OP-17"))
    assert p.price == "94.90 €"
    assert p.category == "One Piece Booster Box 24 boosters"
    assert p.url.startswith("https://luxcards.lu/products/")
    assert p.availability == Availability.OUT_OF_STOCK


def test_booster_box_count_comes_from_the_description():
    """A 10-pack JP/KR high-class box must not be priced as a 36-pack display."""
    import config as _config
    from scraper import deals

    p = next(p for p in _parse_all() if p.url.endswith("m2a-mega-dream-ex-booster-box"))
    assert p.category.endswith("10 boosters")
    d = deals.deal_info(p, _config.GREAT_DEAL_THRESHOLD, _config.DEAL_PACK_DEFAULTS)
    assert d.pack_count == 10 and not d.is_great_deal


def test_promo_single_and_prose_language():
    s = Luxcards(http=None)
    item = {
        "id": 9, "title": "Luffy Promo Card - Natsukomi", "handle": "x", "body_html": "",
        "product_type": "Booster Box", "tags": ["OP"], "images": [],
        "variants": [{"id": 1, "price": "49.90", "available": True}],
    }
    assert s._parse_product(item) is None
    assert Luxcards._language("Coffret X", set(), "comme la version japonaise") is None
    assert Luxcards._language("Coffret X", set(), "Coffret (japonais)") == "jp"


def test_distribution():
    ps = _parse_all()
    assert Counter(p.availability for p in ps) == {Availability.OUT_OF_STOCK: 62}
    assert all(p.category.startswith(("Pokémon ", "One Piece ")) for p in ps)
    langs = Counter(p.language for p in ps)
    assert langs["jp"] > 0 and langs["kr"] > 0


def test_shrink_variants_cheapest_price():
    p = next(p for p in _parse_all() if p.url.endswith("m2a-mega-dream-ex-booster-box"))
    assert p.price == "109.90 €"


def test_language_sources():
    s = Luxcards(http=None)
    assert s._parse_product(_item(tags=("Pokemon", "JP"))).language == "jp"
    assert s._parse_product(_item(tags=("OP", "KR"))).language == "kr"
    assert s._parse_product(_item(body="Booster Box (japonais)")).language == "jp"
    assert s._parse_product(_item(body="Booster Box (coréen)")).language == "kr"
    assert s._parse_product(_item()).language is None


def test_availability_and_preorder_marker():
    s = Luxcards(http=None)
    assert s._parse_product(_item(available=True)).availability == Availability.IN_STOCK
    assert s._parse_product(_item(available=False)).availability == Availability.OUT_OF_STOCK
    p = s._parse_product(_item(title="Display Précommande", available=True))
    assert p.availability == Availability.PREORDER
    p = s._parse_product(_item(tags=("Pokemon", "Pre-order"), available=False))
    assert p.availability == Availability.COMING_SOON
    # body prose and substrings never count
    p = s._parse_product(_item(body="précommande possible"))
    assert p.availability == Availability.IN_STOCK
    assert s._parse_product(_item(title="Preorderly")).availability == Availability.IN_STOCK


def test_category_types():
    s = Luxcards(http=None)
    assert s._parse_product(_item(ptype="Booster")).category == "Pokémon Booster"
    assert s._parse_product(_item(ptype="Coffret", tags=("OP",))).category == "One Piece Coffret"

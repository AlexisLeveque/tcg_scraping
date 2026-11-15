"""Offline tests for the cardsity Shopify scraper."""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.cardsity import COLLECTIONS, Cardsity

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "cardsity.json"


def _parse_all() -> list:
    raw = json.loads(FIXTURE.read_bytes())["collections"]
    s = Cardsity(http=None)
    out, seen = [], set()
    for handle, game in COLLECTIONS:
        for r in raw[handle]:
            p = s._parse_product(r, game)
            if p and p.id not in seen:
                seen.add(p.id)
                out.append(p)
    return out


def _item(title="Display Test", tags=("Boosters",), available=True):
    return {
        "id": 1, "title": title, "handle": "x", "body_html": "", "tags": list(tags),
        "images": [],
        "variants": [
            {"id": 2, "price": "300.00", "available": False},
            {"id": 3, "price": "100.00", "available": available},
        ],
    }


def test_fixture_tracked_count_and_unique_ids():
    ps = _parse_all()
    assert len(ps) == 173  # 183 fixture products: 10 cross-listed or graded
    assert len({p.id for p in ps}) == len(ps)


def test_known_product():
    p = next(p for p in _parse_all() if p.id == "15777711980868")
    assert p.name.startswith("Pokémon – Coffret Collection Premium – Métamorph")
    assert p.url == (
        "https://cardsity.com/products/"
        "pokemon-coffret-collection-premium-metamorph-30eme-anniversaire-en-francais"
    )
    assert p.price == "99.00 €"
    assert p.availability is Availability.IN_STOCK
    assert p.language == "fr"
    assert p.category == "Pokémon"


def test_availability_is_stock_only():
    avs = {p.availability for p in _parse_all()}
    assert avs == {Availability.IN_STOCK, Availability.OUT_OF_STOCK}


def test_graded_cards_dropped():
    assert not any(p.name.lower().startswith("carte gradée") for p in _parse_all())
    s = Cardsity(http=None)
    assert s._parse_product(_item("Carte gradée : Luffy PSA 10"), "One Piece") is None


def test_category_is_the_game_never_a_tag():
    s = Cardsity(http=None)
    p = s._parse_product(_item("Starter Deck Luffy", tags=("One Piece Deck",)), "One Piece")
    assert p.category == "One Piece"
    # Contradicting tags must never reach category (deal typing reads it).
    p = s._parse_product(
        _item("Pokébox Méga Puissances 2026 Méga-Zeraora - fr", tags=("Coffret Dresseur d'Elite",)),
        "Pokémon",
    )
    assert p.category == "Pokémon"
    assert all(p.category in ("Pokémon", "One Piece") for p in _parse_all())


def test_display_language_tag_dropped_and_price_cheapest_orderable():
    s = Cardsity(http=None)
    p = s._parse_product(_item("Truc", tags=("Display Japonaise",)), "Pokémon")
    assert p.category == "Pokémon"
    assert p.language is None
    assert p.price == "100.00 €"


def test_language_from_title_words():
    s = Cardsity(http=None)
    for title, lang in (
        ("Display Truc Japonais", "jp"),
        ("Booster Truc ANGLAIS", "en"),
        ("Coffret Truc Coréen", "kr"),
        ("Pokémon - Display - Soleil et Lune - Gardien Ascendants - Fr - Cardsity", "fr"),
        ("Mini Tin Pokemon - kanto - illustration Mewtwo - Fr", "fr"),
        ("Coffret en promo", None),
        ("Coffret Truc chinois", "cn"),
        ("Booster Truc", None),
    ):
        assert s._parse_product(_item(title), "Pokémon").language == lang, title


def test_tracked_count():
    import config
    from scraper.filters import is_target
    tracked = [p for p in _parse_all() if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(tracked) == 173

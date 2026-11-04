"""Offline tests for the Shopify-era EldarTcg scraper (fixtures are products.json)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

from scraper import dates_fr
import config
from scraper.filters import detect_game, is_target
from scraper.models import Availability, Game
from sites.eldartcg import LISTINGS, EldarTcg

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FILES = {
    "produits-scellees-pokemon": "eldartcg_pokemon.json",
    "produits-scellees-one-piece-cg": "eldartcg_one_piece.json",
    "les-pepites-deldon": "eldartcg_pepites.json",
}


# Sleeves / playmats on the untagged pépites shelf (all games).
PEPITES_ACCESSORIES = 74


def _raw(handle: str) -> list[dict]:
    return json.loads((FIXTURES / FILES[handle]).read_bytes())["products"]


def _parse(handle: str):
    label = dict(LISTINGS)[handle]
    s = EldarTcg(http=None)
    return [p for r in _raw(handle) if (p := s._parse_product(r, label))]


def test_counts_exclude_accessories():
    assert [len(_raw(h)) for h in FILES] == [81, 14, 101]
    assert len(_parse("produits-scellees-pokemon")) == 81 - 23
    assert len(_parse("produits-scellees-one-piece-cg")) == 14 - 3
    # The untagged pépites shelf: sleeves and playmats dropped by title.
    pep = _parse("les-pepites-deldon")
    assert not any("Sleeves" in p.name or "Tapis" in p.name for p in pep)
    assert len(pep) == 101 - PEPITES_ACCESSORIES


def test_pepites_sealed_kept():
    names = {p.name for p in _parse("les-pepites-deldon")}
    assert 'Pokemon - Demi Display - EB01 "Epée et Bouclier" - FR' in names
    assert 'One Piece - Deck - ST07 "Big Mom Pirates" - EN' in names


def test_mixed_type_tags_prefer_sealed_label():
    item = _preorder_item(True)
    item["tags"] = ["type:classeurs", "type:displays"]
    p = EldarTcg(http=None)._parse_product(item, "Pokémon")
    assert p is not None and p.category == "Pokémon > Displays"


def _stub_fetch(pages: dict[str, list[dict]]):
    s = EldarTcg(http=None)
    calls = []

    def get(url):
        calls.append(url)
        handle = url.split("/collections/")[1].split("/")[0]
        return json.dumps({"products": pages[handle]})

    s.get = get
    return s, calls


def test_fetch_reads_three_collections_and_dedupes():
    pages = {h: _raw(h) for h in FILES}
    # The same product filed on two shelves is yielded once.
    pages["les-pepites-deldon"] = pages["les-pepites-deldon"] + pages["produits-scellees-pokemon"][:3]
    s, calls = _stub_fetch(pages)
    products = list(s.fetch())
    assert len(calls) == 3 and all("limit=250" in u for u in calls)
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == (81 - 23) + (14 - 3) + (101 - PEPITES_ACCESSORIES)


def test_fetch_tolerates_one_empty_collection():
    # Sold-out items are hidden: an empty One Piece shelf is a sell-out, and
    # must not stop the other collections from alerting.
    pages = {h: _raw(h) for h in FILES}
    pages["produits-scellees-one-piece-cg"] = []
    s, _ = _stub_fetch(pages)
    assert len(list(s.fetch())) == (81 - 23) + (101 - PEPITES_ACCESSORIES)


def test_display_fields():
    p = next(
        x for x in _parse("produits-scellees-pokemon")
        if x.name == 'Pokémon - Display - ME05 "Nuit Noire" - FR'
    )
    assert p.id.startswith("s")
    assert p.url.startswith("https://eldartcg.com/products/")
    assert p.price == "216.00 €"
    assert p.category == "Pokémon > Displays"
    assert p.release == "17 Juillet 2026"
    assert p.availability == Availability.IN_STOCK  # released in the past
    assert p.image_url and p.image_url.startswith("https://cdn.shopify.com")


def test_ids_prefixed_and_unique():
    ids = [p.id for h in FILES for p in _parse(h)]
    assert all(i.startswith("s") for i in ids)
    assert len(ids) == len(set(ids))


def test_pepites_category_carries_game():
    products = _parse("les-pepites-deldon")
    cats = Counter(p.category for p in products)
    assert cats["Pokémon"] == 14 and cats["One Piece"] == 6
    tracked = [p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert tracked and all(
        detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) in (Game.POKEMON, Game.ONE_PIECE)
        for p in tracked
    )


def test_game_collections_tracked():
    for h, game in (("produits-scellees-pokemon", Game.POKEMON),
                    ("produits-scellees-one-piece-cg", Game.ONE_PIECE)):
        ps = _parse(h)
        assert all(is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS) for p in ps)
        assert all(detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) == game for p in ps)


def _preorder_item(available: bool, date_text: str = "1er décembre 2026") -> dict:
    return {
        "id": 1, "handle": "x", "title": "Pokémon - Display - Futur - FR",
        "tags": ["type:displays"],
        "body_html": f"<p>Précommande ! <strong>Date de sortie officielle&nbsp;: {date_text}</strong></p>",
        "variants": [{"price": "200.00", "available": available}],
        "images": [],
    }


def test_future_release_mapping(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: date(2026, 11, 4))
    s = EldarTcg(http=None)
    assert s._parse_product(_preorder_item(True), "Pokémon").availability == Availability.PREORDER
    p = s._parse_product(_preorder_item(False), "Pokémon")
    assert p.availability == Availability.COMING_SOON
    assert p.release == "1er décembre 2026"


def test_past_release_mapping(monkeypatch):
    # Frozen after the date: the same body now reads as released.
    monkeypatch.setattr(dates_fr, "today", lambda: date(2026, 12, 2))
    s = EldarTcg(http=None)
    assert s._parse_product(_preorder_item(True), "Pokémon").availability == Availability.IN_STOCK
    assert s._parse_product(_preorder_item(False), "Pokémon").availability == Availability.OUT_OF_STOCK


def test_numeric_release_date(monkeypatch):
    monkeypatch.setattr(dates_fr, "today", lambda: date(2026, 11, 4))
    p = EldarTcg(http=None)._parse_product(_preorder_item(True, "12/12/2026"), "Pokémon")
    assert p.release == "12/12/2026" and p.availability == Availability.PREORDER


def test_sold_out_without_release():
    item = _preorder_item(False)
    item["body_html"] = "<p>rien</p>"
    p = EldarTcg(http=None)._parse_product(item, "Pokémon")
    assert p.availability == Availability.OUT_OF_STOCK and p.release is None


def test_config_flags():
    assert EldarTcg.absence_means_unavailable and EldarTcg.throttle_group == "shopify"

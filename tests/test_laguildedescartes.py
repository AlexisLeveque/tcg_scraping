"""Offline tests for the laguildedescartes Shopify scraper."""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.laguildedescartes import LaGuildeDesCartes

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "laguildedescartes.json"


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all(preorder_ids=frozenset()):
    s = LaGuildeDesCartes(http=None)
    return [p for r in _raw() if (p := s._parse_product(r, set(preorder_ids)))]


def _item(title="DISPLAY TEST", tags=("Display",), available=True, pid=1):
    return {
        "id": pid, "title": title, "handle": "x", "body_html": "", "tags": list(tags),
        "images": [],
        "variants": [
            {"id": 2, "price": "300.00", "available": False},
            {"id": 3, "price": "100.00", "available": available},
        ],
    }


def test_fixture_parses_and_ids_unique():
    ps = _parse_all()
    assert len(_raw()) == 222
    assert 150 < len(ps) < 222
    assert len({p.id for p in ps}) == len(ps)


def test_display_me6():
    raw = next(r for r in _raw() if r["title"].strip() == "DISPLAY ME6 - REGNE DELTA")
    pre = {str(raw["id"])}
    p = next(p for p in _parse_all(pre) if p.id == str(raw["id"]))
    assert p.name == "DISPLAY ME6 - REGNE DELTA"
    assert p.url == "https://www.laguildedescartes.com/products/display-me6-regne-delta"
    assert p.price == "300.00 €"  # 247.93 HT x 1.21 (Belgian VAT)
    assert p.category == "Pokémon"  # the title names its own type
    assert p.availability == Availability.COMING_SOON
    plain = next(p for p in _parse_all() if p.id == str(raw["id"]))
    assert plain.availability == Availability.OUT_OF_STOCK


def test_availability_mapping_and_cheapest_orderable():
    s = LaGuildeDesCartes(http=None)
    assert s._parse_product(_item(), {"1"}).availability == Availability.PREORDER
    assert s._parse_product(_item(), set()).availability == Availability.IN_STOCK
    p = s._parse_product(_item(available=False), {"1"})
    assert p.availability == Availability.COMING_SOON
    assert s._parse_product(_item(available=False), set()).availability == (
        Availability.OUT_OF_STOCK
    )
    assert s._parse_product(_item(), set()).price == "100.00 €"


def test_game_and_language():
    s = LaGuildeDesCartes(http=None)

    def g(t):
        return s._parse_product(_item(title=t), set())

    assert g("DISPLAY RADIANCE - US").category == ""
    assert g("DISPLAY RADIANCE - US").language == "en"
    assert g("Booster Collect 151 Chinois").language == "cn"
    assert g("COFFRET JAP MID AUTUMN").language == "jp"
    assert g("DISPLAY ME6").language is None
    assert g("DISPLAY One Piece OP10").category == "One Piece"
    assert s._parse_product(_item(title="ME6 REGNE DELTA"), set()).category == (
        "Pokémon > Display"  # no type in the title: the tag is the fallback
    )


def test_singles_and_accessories_skipped():
    s = LaGuildeDesCartes(http=None)
    assert s._parse_product(_item(tags=("CARTE",)), set()) is None
    assert s._parse_product(_item(title="TOPLOADERS 35PT"), set()) is None


def test_vat_added_to_taxable_variants_only():
    s = LaGuildeDesCartes(http=None)
    it = _item()
    it["variants"] = [{"id": 2, "price": "59.51", "available": True, "taxable": True}]
    assert s._parse_product(it, set()).price == "72.01 €"
    it["variants"] = [{"id": 2, "price": "475.00", "available": True, "taxable": False}]
    assert s._parse_product(it, set()).price == "475.00 €"


def test_minitin_normalised_and_title_type_wins_over_tag():
    s = LaGuildeDesCartes(http=None)
    p = s._parse_product(_item(title="DISPLAY MINITIN JUIN 26", tags=("Booster",)), set())
    assert p.name == "DISPLAY MINI TIN JUIN 26"
    assert p.category == "Pokémon"


def test_protection_packs_and_untagged_single_skipped():
    s = LaGuildeDesCartes(http=None)
    assert s._parse_product(_item(title="5 PROTECTIONS SEMI-RIGIDES ETB", tags=("TVA",)), set()) is None
    assert s._parse_product(_item(title="Altaria ex émeraude", tags=("TVA",)), set()) is None


def test_import_language_hints():
    s = LaGuildeDesCartes(http=None)

    def lang(t):
        return s._parse_product(_item(title=t), set()).language

    assert lang("DISPLAY GEM PACK 2 CBB2C") == "cn"
    assert lang("Booster 151 collect vol 3") == "cn"
    assert lang("DISPLAY EEVEE HEROES") == "jp"

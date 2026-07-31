"""Offline tests for the LectorShop scraper.

Fixture (fixtures/lectorshop.json) is page 1 of the live store-wide root
``products.json?limit=250`` response (239 products; page 2 verified empty
live, not saved separately). All tests parse it directly — no network access
is required.
"""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.lectorshop import LectorShop

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "lectorshop.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all() -> list:
    scraper = LectorShop(http=None)  # _parse_product doesn't touch the network
    out = []
    for raw in _load_raw():
        product = scraper._parse_product(raw)
        if product is not None:
            out.append(product)
    return out


def _by_id(product_id: str):
    return next(p for p in _parse_all() if p.id == product_id)


def test_parses_all_products():
    assert len(_parse_all()) == 239


def test_ids_are_unique():
    ids = [p.id for p in _parse_all()]
    assert len(ids) == len(set(ids))


def test_required_fields_present():
    for p in _parse_all():
        assert p.id and p.name
        assert p.url.startswith("https://lectorshop.com/products/")


def test_precommande_coming_soon_display():
    """[PRECOMMANDE] marker + no variant available -> COMING_SOON, not PREORDER.

    A real price is present even though every variant is unavailable — the
    usual trap; only `available` decides orderability, never price alone.
    """
    p = _by_id("10672954376529")
    assert p.name == (
        "[PRECOMMANDE] Display - Pokémon - Equilibre Parfait - ME3 - Scellé - Français"
    )
    assert p.price == "195.00 €"
    assert p.availability is Availability.COMING_SOON


def test_precommande_coming_soon_etb():
    p = _by_id("10672901521745")
    assert "[PRECOMMANDE]" in p.name
    assert p.price == "55.00 €"
    assert p.availability is Availability.COMING_SOON


def test_in_stock_product():
    p = _by_id("10936698306897")
    assert "[PRECOMMANDE]" not in p.name.upper()
    assert p.availability is Availability.IN_STOCK
    assert p.price == "60.00 €"
    assert p.category == "Display"


def test_no_precommande_marker_and_unavailable_is_out_of_stock():
    # Require the product to actually survive parsing (non-empty variants +
    # handle) so a matched-but-dropped product can't turn `_by_id` into an
    # opaque StopIteration on a future fixture refresh — `parse_common_fields`
    # returns None (and drops) a product with no variants or no handle.
    raw = next(
        r
        for r in _load_raw()
        if "[PRECOMMANDE]" not in r["title"].upper()
        and r.get("handle")
        and (r.get("variants") or [])
        and not any(v.get("available") for v in r["variants"])
    )
    p = _by_id(str(raw["id"]))
    assert p.availability is Availability.OUT_OF_STOCK

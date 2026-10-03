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


def test_parses_all_sealed_products():
    # 239 products; two graded singles, three accessories and six binders are
    # dropped in the plugin (2026-10-03 audit).
    assert len(_load_raw()) == 239
    assert len(_parse_all()) == 228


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


# --- 2026-10-03 coverage audit -------------------------------------------------

# A slice of the live root catalogue: five sealed Pokémon products whose title
# names no game (empty tags, generic product_type), a graded single, an
# accessory, and two titles that must not be labelled.
COVERAGE = FIXTURE.parent / "lectorshop_coverage.json"


def _coverage() -> dict:
    scraper = LectorShop(http=None)
    raw = json.loads(COVERAGE.read_bytes())["products"]
    parsed = (scraper._parse_product(r) for r in raw)
    return {p.name: p for p in parsed if p is not None}


def test_titles_implying_pokemon_are_labelled_and_tracked():
    import config
    from scraper.filters import is_target

    products = _coverage()
    for name in (
        "Booster - SV9a - Heat Wave Arena - Scellé - Japonais",
        "Booster - SV8 - Super Electric Breaker - Scellé - Japonais",
        "Display SV8 Super Electric Breaker - Scellé - Japonais",
        "Mini Tins EB12.5 Zenith Suprême - Epée et Bouclier - Français - Scellé",
        "Coffret Dresseur d'Elite EV4 Faille Paradoxe - Rugit-Lune - Scellé - Français",
    ):
        p = products[name]
        assert p.category.startswith("Pokémon"), name
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), name
    # The shop's own product_type still follows the label.
    heat_wave = products["Booster - SV9a - Heat Wave Arena - Scellé - Japonais"]
    assert heat_wave.category == "Pokémon, Booster"
    assert heat_wave.availability is Availability.IN_STOCK
    # Another game, and a title that already names its game: untouched.
    lorcana = "Display - Lorcana - Givresort - Chapitre 10 - Scellé - Français"
    assert products[lorcana].category == "Display"
    op13 = "Blister - One Piece - Successeurs - OP13 - Scellé - Français"
    assert not products[op13].category.startswith("Pokémon")


def test_graded_singles_and_accessories_are_dropped():
    names = set(_coverage())
    assert "Cartes - Pokémon - Gengar - PSA 10 - CBB3C - Chinois" not in names
    assert "Protection acrylique magnétique pour ETB Pokémon" not in names


def test_exclusion_is_the_plugins_own_not_classify():
    # `classify` describes products and never selects them (CLAUDE.md,
    # "Product classification"): the exclusion is local token rules.
    import inspect

    import sites.lectorshop as module
    from sites.lectorshop import _is_single_or_accessory

    assert "from scraper.classify import" not in inspect.getsource(module)
    assert _is_single_or_accessory("Cartes - Pokémon - Gengar - PSA 10 - CBB3C - Chinois")
    assert _is_single_or_accessory("Protection acrylique magnétique pour ETB Pokémon")
    assert _is_single_or_accessory("TCG COLLECTION - Binder Zip 360 cartes Black")
    assert not _is_single_or_accessory(
        "Coffret Dresseur d'Elite EV4 Faille Paradoxe - Rugit-Lune - Scellé - Français"
    )
    assert not _is_single_or_accessory("Valisette - Pokémon - Gardevoir et Lucario - Scellé - Français")

"""Offline tests for the Monpokestore scraper.

Fixture (fixtures/monpokestore.json) is a curated 10-product subset of the live
361-product store-wide payload, hand-picked to cover both availability
branches, both target games, a rival game, the multi-variant case, the titles
that never say "Pokémon", and the mislabelled lot that is why
`product_type` is not passed through (see specs/monpokestore.md). All tests
parse it directly — no network access is required.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import config
from scraper.deal_alert import is_deal_alert
from scraper.deals import deal_info, pack_count
from scraper.filters import detect_game, is_french_product, is_target
from scraper.models import Availability, Game
from sites.monpokestore import Monpokestore

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "monpokestore.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all() -> list:
    scraper = Monpokestore(http=None)  # _parse_product doesn't touch the network
    out = []
    for raw in _load_raw():
        product = scraper._parse_product(raw)
        if product is not None:
            out.append(product)
    return out


def _by_id(product_id: str):
    return next(p for p in _parse_all() if p.id == product_id)


def _raw_by_id(product_id: str) -> dict:
    return next(r for r in _load_raw() if str(r["id"]) == product_id)


def test_parses_all_products():
    assert len(_parse_all()) == 10


def test_required_fields_present():
    for p in _parse_all():
        assert p.id and p.name
        assert p.url.startswith("https://www.monpokestore.fr/products/")
        assert p.image_url and p.image_url.startswith("https://")


def test_in_stock_product():
    p = _by_id("10912336478545")
    assert p.name == "Display 36 Boosters Pokémon Nuit Noire (ME05) – VF"
    assert p.price == "219.90 €"
    assert p.availability is Availability.IN_STOCK
    assert p.game is Game.POKEMON


def test_out_of_stock_product():
    p = _by_id("10912378618193")
    assert p.availability is Availability.OUT_OF_STOCK
    # Sold out, but the listed price is still reported (it's the real price).
    assert p.price == "69.90 €"


def test_multi_variant_takes_all_variants():
    """One plush option is sold out, five ship — the product is orderable.

    Availability is `any(variants)`, not `variants[0]` — see
    specs/monpokestore.md gotcha #3.
    """
    raw = _raw_by_id("9022285545809")
    assert len(raw["variants"]) == 6
    assert not all(v["available"] for v in raw["variants"])
    p = _by_id("9022285545809")
    assert p.availability is Availability.IN_STOCK
    assert p.price == "14.90 €"


def test_dearer_unorderable_variant_first_does_not_set_the_price():
    """The `variants[0]` regression this scraper's pricing exists to prevent.

    Every multi-variant product live today prices its options identically, so
    the fixture alone can't distinguish "cheapest orderable variant" from
    "first variant". The split *is* real, and vcollect showed the same store
    shape listing the dearer variant first, so the case is built from the
    fixture's own multi-variant product: dearer option first and sold out,
    cheaper one orderable.
    """
    raw = copy.deepcopy(_raw_by_id("9022285545809"))
    for v in raw["variants"]:
        v.update(price="29.90", available=False)
    raw["variants"][-1].update(price="14.90", available=True)

    p = Monpokestore(http=None)._parse_product(raw)
    assert p.price == "14.90 €"
    assert p.availability is Availability.IN_STOCK


def test_category_is_the_game_label_only():
    assert _by_id("10912336478545").category == "Pokémon"     # product_type "Display"
    assert _by_id("9148306096465").category == "One Piece"
    # No target-game tag -> no label at all, so the central detector decides.
    assert _by_id("8997935939921").category == ""             # Yu-Gi-Oh
    assert _by_id("8809748234577").category == ""             # untagged


def test_product_type_is_never_injected():
    """The gotcha #1 guard: no store `product_type` may reach `category`.

    Checked against the raw feed rather than a hardcoded list so a future
    change that starts appending the type fails here, whichever type it is.
    """
    for raw in _load_raw():
        product_type = (raw.get("product_type") or "").strip()
        if product_type:
            p = _by_id(str(raw["id"]))
            assert product_type.lower() not in p.category.lower()


def test_lot_typed_display_is_not_treated_as_a_display():
    """The regression that motivates dropping `product_type` entirely.

    The store types `Pokémon JCC – lot Bundle + Sleeve - IMPARFAIT` (37,90 €,
    in stock) as `Display`, and that name carries no booster count of its own.
    Injecting the type would hand it the Pokémon display default of 36
    boosters and publish a fabricated 1,05 €/booster line. With the type
    dropped, nothing claims it is a display, so no count is derived at all.

    (This particular item would *not* also reach the curated deals channel:
    `deal_alert`'s accessory guard sees "Sleeve" ahead of the type signal and
    disqualifies it. That is incidental protection from another gate — the
    38 other `Display`-typed items carry no accessory word, so the type alone
    would route any of them priced above the implausibility floor.)
    """
    raw = _raw_by_id("10749072998737")
    assert raw["product_type"] == "Display"

    p = _by_id("10749072998737")
    assert p.availability is Availability.IN_STOCK  # orderability isn't what saves us
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) is None
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)

    # Counterfactual: the same product with the store's type appended invents a
    # 36-booster count for a lot that contains no such thing.
    typed = copy.deepcopy(p)
    typed.category = f"{p.category} {raw['product_type']}"
    assert pack_count(typed, config.DEAL_PACK_DEFAULTS) == (36, True)


def test_explicit_booster_count_in_the_name_is_trusted():
    """The other side of gotcha #1: the *name's* own claim is used as-is.

    `Bundle de 6 Boosters Chaos Ascendant` is counted at exactly 6 (not
    estimated), so its 5,82 €/booster is a real great deal rather than an
    artefact of a pack-count default.
    """
    p = _by_id("10714981204305")
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) == (6, False)
    info = deal_info(
        p, config.GREAT_DEAL_THRESHOLD, config.DEAL_PACK_DEFAULTS,
        config.GREAT_DEAL_MIN,
    )
    assert info is not None and info.pack_count == 6 and not info.estimated
    assert not info.implausible
    # Sold out, so the curated channel stays shut whatever the price.
    assert p.availability is Availability.OUT_OF_STOCK
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)


def test_titles_without_a_game_word_still_pass_the_central_filter():
    """The whole point of injecting the game into `category` (gotcha #1)."""
    p = _by_id("10879521030481")
    assert "pokemon" not in p.name.lower() and "pokémon" not in p.name.lower()
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is Game.POKEMON
    assert p.game is Game.POKEMON


def test_rival_games_are_dropped_by_the_keyword_gate():
    """No target-game tag + a rival name -> never tracked."""
    for product_id in ("8997935939921", "8809748234577"):
        assert not is_target(_by_id(product_id), config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_tagged_products_are_tracked_and_routed():
    for p in _parse_all():
        if not p.category:
            continue
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
        assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is p.game


def test_import_tags_are_not_read_as_french():
    """`– JAP` suffixes keep imports out of the French-only channels."""
    assert not is_french_product(_by_id("9148306096465"))   # JAP One Piece display
    assert is_french_product(_by_id("10195164627281"))      # VF One Piece display
    assert is_french_product(_by_id("10912336478545"))      # VF Pokémon display


def test_sold_out_display_is_not_a_deal_alert():
    """Orderability gates the curated channels, whatever the price."""
    p = _by_id("10195164627281")
    assert "display" in p.name.lower()
    assert p.availability is Availability.OUT_OF_STOCK
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)

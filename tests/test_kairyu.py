"""Offline tests for the Kairyu scraper.

Fixture (fixtures/kairyu.json) is page 1 of the live ``frjap-scelle``
collection's ``products.json`` (250 products). All tests parse it directly —
no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

import config
from scraper.deal_alert import is_deal_alert
from scraper.deals import pack_count
from scraper.filters import is_target
from scraper.models import Availability, Game
from sites.kairyu import Kairyu

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "kairyu.json"


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all() -> list:
    scraper = Kairyu(http=None)  # _parse_product doesn't touch the network
    out = []
    for raw in _load_raw():
        product = scraper._parse_product(raw)
        if product is not None:
            out.append(product)
    return out


def _load_preorder_raw() -> list[dict]:
    return json.loads(
        (FIXTURES / "kairyu_precommandes.json").read_text(encoding="utf-8")
    )["products"]


def _preorder_ids() -> frozenset[str]:
    return frozenset(str(r["id"]) for r in _load_preorder_raw())


def _by_id(product_id: str):
    return next(p for p in _parse_all() if p.id == product_id)


def _by_id_with_preorders(product_id: str):
    """Parse the sealed collection with the real pre-order id set applied."""
    scraper = Kairyu(http=None)
    raw = next(r for r in _load_raw() if str(r["id"]) == product_id)
    return scraper._parse_product(raw, _preorder_ids())


def test_parses_all_products():
    assert len(_parse_all()) == 250


def test_required_fields_present():
    for p in _parse_all():
        assert p.id and p.name
        assert p.url.startswith("https://kairyu.fr/products/")


def test_a_precoscelle_handle_is_not_a_preorder():
    """The handle prefix is a frozen slug, not a state — see the module docstring.

    This product's handle says ``precoscelle-`` and it shipped in 08/2023; the
    shop does not list it in ``precommandes``. It is ordinary stock.
    """
    p = _by_id("8535481647439")
    assert p.name == "[SCELLE] Booster sous Blister EV03 - Flammes Obsidiennes [FR]"
    assert p.url == (
        "https://kairyu.fr/products/precoscelle-booster-sous-blister-ev03-flammes-obsidiennes-fr"
    )
    assert p.price == "8.90 €"
    assert p.release == "08/2023"
    assert p.language == "fr"
    assert p.id not in _preorder_ids()
    assert p.availability is Availability.IN_STOCK


def test_no_precoscelle_handle_is_in_the_preorder_collection():
    """None of the 11 ``precoscelle-`` products is a live pre-order.

    The inverse also holds — every genuine pre-order has a plain ``scelle-``
    handle — which is what makes the prefix unusable as a signal.
    """
    stale = [r for r in _load_raw() if r["handle"].startswith("precoscelle-")]
    assert len(stale) == 11, "fixture premise"
    assert _preorder_ids().isdisjoint({str(r["id"]) for r in stale})


def test_preorder_open_product():
    """In ``precommandes`` with an orderable variant -> PREORDER."""
    p = _by_id_with_preorders("15887857484111")
    assert "Coffret Méga Héro Transcendant" in p.name
    assert not p.url.startswith("https://kairyu.fr/products/precoscelle-")
    assert p.availability is Availability.PREORDER


def test_preorder_coming_soon_product():
    """In ``precommandes`` but no variant orderable yet -> COMING_SOON."""
    p = _by_id_with_preorders("15887859253583")
    assert "Coffret Poster Premium" in p.name
    assert p.availability is Availability.COMING_SOON


def test_every_preorder_collection_product_is_also_in_the_sealed_collection():
    """So the extra request buys membership, not products — 3 requests/run."""
    sealed = {str(r["id"]) for r in _load_raw()}
    assert _preorder_ids() <= sealed


def test_out_of_stock_plain_product():
    p = _by_id("16086382018895")
    assert p.availability is Availability.OUT_OF_STOCK


def test_multi_variant_cheapest_orderable_price():
    """The dearer 'Artset' variant is available; the cheaper singles are not.

    Availability and price are computed across *all* variants, not
    ``variants[0]`` blindly (see the shopify-variants-not-always-first
    memory note) — here it happens variants[0] is also correct, but the
    logic must not depend on that.
    """
    raw = next(r for r in _load_raw() if str(r["id"]) == "16236095734095")
    assert len(raw["variants"]) > 1
    p = _by_id("16236095734095")
    assert p.availability is Availability.IN_STOCK
    assert p.price == "119.90 €"
    assert "ARTSET" in p.name


def test_category_carries_the_game_and_the_language_only():
    """vendor + product_type, and no product-type word — see the module docstring.

    The game is what gets the product past ``filters.is_target``; a type word
    here would be read as the product's type by ``scraper/deals.py`` and
    ``scraper/deal_alert.py``, overriding the (accurate) title.
    """
    p = _by_id("8535481647439")
    assert p.category == "Pokémon Français"


def test_the_game_reaches_the_keyword_gate_for_set_coded_titles():
    """Most titles never name the game, so the gate depends on the category.

    ``Display EB12 - Tempête Argentée`` has no "Pokémon" in it: only 10 of the
    221 Pokémon-vendor products do. Without the vendor in ``category`` the site
    would track 12 products instead of 221.
    """
    p = _by_name_fragment("Display EB12 - Tempête Argentée")
    assert "pokemon" not in p.name.lower()
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_off_target_games_are_left_for_the_central_filter_to_drop():
    """Naruto Kayou / Lorcana are fetched but must not pass the keyword gate."""
    lorcana = _by_name_fragment("Display S1V1 - Premier Chapitre")
    assert lorcana.category == "Lorcana Français"
    assert not is_target(lorcana, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_most_of_the_catalogue_is_tracked():
    """219 of the 250 fixture products pass the gate.

    221 carry ``vendor: "Pokémon"``; the two "Coffret Tournoi Premium" items are
    dropped by ``EXCLUDE_KEYWORDS`` ("tournoi"), which is the intended central
    behaviour. The remaining 29 are Naruto Kayou / Lorcana.
    """
    tracked = [
        p for p in _parse_all()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 219


def _by_name_fragment(fragment: str):
    return next(p for p in _parse_all() if fragment in p.name)


def test_bundle_is_not_typed_as_a_display():
    """The ``Displays`` tag holds 6 Bundles and a Kit; dropping tags fixes them.

    With the tag appended, `Bundle Pokemon EV03.5 - 151` at 159,90 € took the
    Pokémon display default (36 boosters) and was routed to the curated deal
    channel as a plausible 4,44 €/booster display. The title says "Bundle", and
    the title is now the only type signal.
    """
    raw = next(
        r for r in _load_raw() if "Bundle Pokemon EV03.5 - 151" in r["title"]
    )
    assert any("Display" in str(t) for t in raw["tags"]), "fixture premise"

    p = _by_name_fragment("Bundle Pokemon EV03.5 - 151")
    assert "display" not in p.category.lower()
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) is None
    p.game = Game.POKEMON
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)


def test_prerelease_kit_is_not_typed_as_a_display():
    p = _by_name_fragment("Kit Avant Premiere ME01")
    assert "display" not in p.category.lower()
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) is None


def test_demi_display_counts_eighteen_boosters_and_is_not_a_curated_display():
    """A half display *is* a display — only its booster count differs.

    The count comes from ``config.DEAL_PACK_DEFAULTS``, which lists
    "demi display" ahead of "display" so the more specific phrase wins.
    """
    p = _by_name_fragment("Demi Display ME04")
    p.game = Game.POKEMON
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) == (18, True)
    # 119,90 € / 18 = 6,66 €/booster — the per-booster price of a 239,80 €
    # display, over the 210 € cap, so it must not reach the curated channel.
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)


def test_full_display_still_counts_thirty_six():
    # EB12 has no half-display counterpart in the fixture, so the fragment
    # can't accidentally match a "Demi Display ...".
    p = _by_name_fragment("Display EB12 - Tempête Argentée")
    p.game = Game.POKEMON
    assert pack_count(p, config.DEAL_PACK_DEFAULTS) == (36, True)

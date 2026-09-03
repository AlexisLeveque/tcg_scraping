"""Offline parse test for the cardframes scraper — a JSON fixture, not HTML."""

from __future__ import annotations

import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability, Product
from sites.cardframes import CardFrames, _detect_language

FIXTURE = Path(__file__).parent.parent / "fixtures" / "cardframes.json"


def _load_products():
    data = json.loads(FIXTURE.read_text())
    return data["products"]


def _parse_all():
    scraper = CardFrames(http=None)
    return [scraper._parse_product(p) for p in _load_products()]


def _by_id(products, product_id):
    return next(p for p in products if p.id == str(product_id))


def test_parses_every_product_no_filtering():
    # The plugin never filters by keyword/game — that's the core's job. Every
    # product in the fixture has a stable numeric id and a handle, so none
    # should be skipped.
    products = _parse_all()
    assert len(products) == 328
    assert all(p is not None for p in products)


def test_tracked_count_matches_recon():
    # is_target (the core's game/keyword gate) tracks exactly 61 Pokémon + 9
    # One Piece = 70 of the 328 products — the rest are Yu-Gi-Oh!/Magic/sports
    # cards/frames/storage and correctly fall to Game.OTHER downstream.
    products = _parse_all()
    tracked = [
        p
        for p in products
        if is_target(
            Product(id=p.id, name=p.name, url="", category=p.category),
            config.KEYWORDS,
            config.EXCLUDE_KEYWORDS,
        )
    ]
    assert len(tracked) == 70


def test_availability_buckets():
    """The four buckets over the whole 328-product fixture.

    These are not recon's original figures (269/44/11/4). Recon read the
    pre-order state from the ``Vorbestellung`` tag alone, which covers 15 of
    the 24 pre-orders this catalogue actually has; reading the tag, the body
    banner and the title together moves 5 products out of IN_STOCK and 4 out
    of OUT_OF_STOCK into the two pre-order states, which is the whole point of
    ``PREORDER_BANNER_RE``. See test_preorder_signals_are_a_union below.
    """
    products = _parse_all()
    counts = {a: 0 for a in Availability}
    for p in products:
        counts[p.availability] += 1
    assert counts[Availability.IN_STOCK] == 264
    assert counts[Availability.OUT_OF_STOCK] == 40
    assert counts[Availability.PREORDER] == 16
    assert counts[Availability.COMING_SOON] == 8
    # Nothing left over: every product landed in one of the four.
    assert sum(counts.values()) == 328


def test_coming_soon_preorder_tagged_not_yet_available():
    """Vorbestellung tag + no orderable variant -> COMING_SOON, not PREORDER."""
    products = _parse_all()
    p = _by_id(products, 16458284007769)
    assert p.name == "One Piece Card Game OP-19 We Can! Booster Display Japanisch"
    assert p.price == "129.90 €"
    assert p.availability == Availability.COMING_SOON
    assert p.release == "19.02.2027"
    assert p.category == "TCG Sealed"
    assert p.url == (
        "https://cardframes.de/products/"
        "one-piece-card-game-op-19-we-can-booster-display-japanisch-"
        "24-booster-vorbestellung-19-02-2027"
    )
    # Explicit JAP/Japanisch tag+title -> import language, not the "de" hint.
    assert p.language == "jp"


def test_preorder_tagged_and_orderable_is_preorder_open():
    """Vorbestellung tag + an orderable variant -> PREORDER (open), not COMING_SOON."""
    products = _parse_all()
    p = _by_id(products, 16525747454297)
    assert p.availability == Availability.PREORDER
    assert p.price == "139.99 €"
    assert p.release == "15.02.2027, Herstellerangabe"


def test_out_of_stock_no_preorder_tag():
    products = _parse_all()
    p = _by_id(products, 16360471527769)
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "179.00 €"
    assert p.language == "en"


def test_multi_variant_product_never_reads_variants_zero():
    """variants[0] is 15.99 (dearer); the cheaper 12.99 variant is also
    orderable, so cheapest_orderable_price must win — not variants[0]."""
    products = _parse_all()
    p = _by_id(products, 16088311038297)
    assert p.price == "12.99 €"
    assert p.availability == Availability.IN_STOCK


def test_language_japanese_import_detected():
    products = _parse_all()
    p = _by_id(products, 16458284007769)
    assert p.language == "jp"


def test_language_chinese_import_detected():
    products = _parse_all()
    p = _by_id(products, 16299818123609)
    assert p.name == "Pokémon 30th Anniversary First Partner Card Set Vol. 1 Chinesisch"
    assert p.language == "cn"


def test_language_explicit_deutsch_tag_detected():
    products = _parse_all()
    p = _by_id(products, 16481579696473)
    assert p.name == "Pokémon 2-Pack Blister August 2026 – Zarude Promo & Münze DE"
    assert p.language == "de"


def test_language_untagged_falls_through_to_hint():
    """No German-language tag on this listing: the plugin leaves ``language``
    None so ``runner.py``'s language_hint = "de" supplies the default,
    rather than the plugin guessing "de" itself."""
    products = _parse_all()
    p = _by_id(products, 16481577959769)
    assert p.language is None
    assert CardFrames.language_hint == "de"


def test_language_reads_inflected_german_adjectives():
    """German adjectives decline, and the shop writes the declined form.

    ``\\bchinesisch\\b`` misses "chinesische Sonderedition" — the same trap
    ``classify._LANG_WORDS`` spells the French feminine/plural out for. Live,
    that silently recorded a Chinese special edition as German (via the "de"
    hint), so it would have priced against German stock.
    """
    products = _parse_all()
    p = _by_id(products, 15910077399385)
    assert p.name == "Pokémon Ultra Ball Gift Box China – chinesische Sonderedition"
    assert p.language == "cn"


def test_language_stem_stays_token_bounded():
    """The declension endings must not loosen the stem into a compound:
    "Deutschland" is a country, not a language tag."""
    assert _detect_language("Versand nach Deutschland", []) is None
    assert _detect_language("Pokémon Display deutsche Ausgabe", []) == "de"
    assert _detect_language("Pokémon Display japanische Version", []) == "jp"


def test_language_ambiguous_title_falls_back_to_the_shop_default():
    """Two languages in one title names no single one, so the plugin refuses —
    but the refusal is not abstention.

    ``runner.py`` fills a None language from ``language_hint``, so the end
    state is "de", the shop default, not one of the two refused languages.
    Asserting only the plugin's None would let the test read as "unresolved"
    while the pipeline does the opposite; see the module docstring.
    """
    assert _detect_language("Pokémon Display", ["Japanisch", "Deutsch"]) is None
    # What the runner then does with that None:
    assert CardFrames.language_hint == "de"


def test_preorder_signals_are_a_union_not_just_the_tag():
    """The shop marks a pre-order three ways and uses none of them reliably.

    On this catalogue the ``Vorbestellung`` tag covers 15 products, the body
    banner 18, and their union 24 — each catches items the other misses.
    Reading the tag alone graded these four tracked One Piece pre-orders
    OUT_OF_STOCK, i.e. "épuisé" for a product that does not exist yet, and made
    EventType.RELEASED unreachable for them (a straight-to-stock release would
    fire BACK_IN_STOCK, "de retour en stock", for an item never in stock).
    """
    products = _parse_all()
    tag_only_misses = [
        16309623521625,  # Super Premium Collection Vol.1
        16309624308057,  # Treasure Chest Vol.2 TC-02
        16309622964569,  # Mini Tin Pack Set Vol.4 TS-04
        16282674299225,  # PRB-03 The Best Premium Booster
    ]
    for pid in tag_only_misses:
        prod = _by_id(products, pid)
        assert prod.availability == Availability.COMING_SOON, prod.name


def test_preorder_banner_ignores_the_boilerplate_help_section():
    """Every product carries an "Ablauf der Vorbestellung" ("how pre-ordering
    works") section, so the banner anchors on the bell rather than the bare
    word — otherwise the shop's own help text reads as a status claim."""
    from sites.cardframes import PREORDER_BANNER_RE

    assert not PREORDER_BANNER_RE.search("<h3>Ablauf der Vorbestellung</h3>")
    assert PREORDER_BANNER_RE.search(
        "<p><strong>\U0001f514 Vorbestellung \u2013 Erscheinungstermin: 27.11.2026.</strong>"
    )
    assert PREORDER_BANNER_RE.search("<p>\U0001f514 <strong>Vorbestellung.</strong>")


def test_hyphenated_set_code_is_not_read_as_a_pack_count():
    """"OP-18 ... 24 Booster" is 24 boosters, not 18.

    deals._BOOSTERS_RE guards against digits glued to a preceding word so a set
    code is not read as a count; this shop writes its codes hyphenated, which
    reached the same failure by another road. At 119.90 EUR the difference is
    6.66 EUR/booster (no flag) against 5.00 EUR (a real great deal).
    """
    from scraper import deals

    products = _parse_all()
    p = _by_id(products, 16458283942233)  # OP-18 Booster Display, 24 Booster
    count = deals.pack_count(p, config.DEAL_PACK_DEFAULTS)
    assert count is not None
    assert count[0] == 24

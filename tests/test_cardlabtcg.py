"""Offline parse test for the cardlabtcg scraper — a JSON fixture, not HTML."""

from __future__ import annotations

import json
from pathlib import Path

from scraper.models import Availability
from sites.cardlabtcg import CardLabTcg

FIXTURE = Path(__file__).parent.parent / "fixtures" / "cardlabtcg.json"


def _load_products():
    data = json.loads(FIXTURE.read_text())
    return data["products"]


def _parse_all():
    scraper = CardLabTcg(http=None)
    return [scraper._parse_product(p) for p in _load_products()]


def test_parses_every_product_no_filtering():
    # The plugin never filters by keyword/game — that's the core's job. All
    # 244 fixture products have a stable id, so none should be skipped.
    products = _parse_all()
    assert len(products) == 244
    assert all(p is not None for p in products)


def test_game_classification_matches_recon_counts():
    products = _parse_all()
    pokemon = sum(1 for p in products if p.category.startswith("Pokémon"))
    one_piece = sum(1 for p in products if p.category.startswith("One Piece"))
    unattributed = sum(1 for p in products if p.category == "")

    assert pokemon == 157
    assert one_piece == 53
    # 5 Yu-Gi-Oh! + 29 genuinely unclassifiable titles, per specs/cardlabtcg.md.
    assert unattributed == 34


def test_availability_cross_tab():
    # Recon's first cross-tab (19/39/68/118) read a bare "date de sortie" as a
    # pre-order tell. On this store that is a spec-sheet line quoting a *past*
    # date on ordinary sold-out stock, so 37 of those COMING_SOON rows were
    # really OUT_OF_STOCK and two in-stock products were graded PREORDER.
    products = _parse_all()
    counts = {a: 0 for a in Availability}
    for p in products:
        counts[p.availability] += 1

    assert counts[Availability.PREORDER] == 17
    assert counts[Availability.IN_STOCK] == 41
    assert counts[Availability.COMING_SOON] == 32
    assert counts[Availability.OUT_OF_STOCK] == 154
    assert sum(counts.values()) == 244


def test_past_release_date_is_not_a_preorder_tell():
    # "One Piece BASE SHOP Vol.1" is in stock and its description quotes a past
    # release date; it must not be announced as a pre-order.
    products = _parse_all()
    p = next(x for x in products if "BASE SHOP Vol.1" in x.name)
    assert p.availability == Availability.IN_STOCK


def test_release_string_is_a_date_not_a_paragraph():
    # The regex is matched against the raw body_html, where `<` ends the
    # sentence at its element boundary. Run over tag-stripped text it used to
    # swallow up to 80 characters of the following marketing prose, and
    # Product.snapshot() stores that verbatim for the Discord embed.
    products = _parse_all()
    with_release = [p for p in products if p.release]
    assert len(with_release) == 52
    for p in with_release:
        assert "\n" not in p.release
        assert len(p.release) <= 60


def test_language_is_read_for_imports():
    # Without a per-product language an untagged import defaults to French and
    # becomes eligible for the French-only curated deal channels.
    products = _parse_all()
    langs = {}
    for p in products:
        langs[p.language] = langs.get(p.language, 0) + 1
    assert langs.get("jp") == 62
    assert langs.get("cn") == 22
    assert langs.get("fr") == 17

    # The signal is the explicit "Langue :" spec line, never a bare "Japon" -
    # which appears in "date de sortie au Japon" on French-language products
    # and describes the set's original release, not what is in the box.
    jp = next(x for x in products if "Storm Emeralda" in x.name)
    assert jp.language == "jp"


def test_eb_codes_stay_one_piece_but_pokemon_eb_does_not():
    # EB is One Piece's Extra Booster AND Pokemon's Epee & Bouclier. All seven
    # EB titles on this store are One Piece Extra Boosters, and four of them
    # carry no other One Piece token - so the code cannot simply be dropped.
    products = _parse_all()
    eb = [p for p in products if "EB0" in p.name or "EB1" in p.name]
    assert len(eb) == 7
    for p in eb:
        assert p.category.startswith("One Piece"), p.name

    # ...but a Pokemon Epee & Bouclier code must not read as One Piece.
    from sites.cardlabtcg import _detect_game

    assert _detect_game("Display EB12 Tempête Argentée", "") == "Pokémon"


def test_single_variant_product_fields():
    scraper = CardLabTcg(http=None)
    p = next(x for x in _load_products() if x["id"] == 16286775738703)
    product = scraper._parse_product(p)

    assert product.id == "16286775738703"
    assert product.name == "Kaido OP17-062 SP Keisuke Itakagi Baki"
    assert product.url == (
        "https://cardlabtcg.com/products/kaido-op17-062-sp-keisuke-itakagi-baki"
    )
    assert product.category.startswith("One Piece")
    # available: true + pre-order wording in body_html -> PREORDER.
    assert product.availability == Availability.PREORDER
    assert product.release is not None
    assert "septembre" in product.release.lower()


def test_title_with_no_game_keyword_still_gets_a_game_category():
    """Regression: 90% of titles carry no bare "pokemon"/"one piece" keyword.

    "ETB EV10 Rivalités Destinées FR" names neither game by name — the set-code
    regex (EV10) plus the "etb" keyword must still resolve it to Pokémon, or
    it silently falls out of filters.is_target's game+category gate.
    """
    scraper = CardLabTcg(http=None)
    p = next(
        x for x in _load_products() if x["id"] == 16263738261839
    )
    assert "pokemon" not in p["title"].lower()
    product = scraper._parse_product(p)
    assert product.category.startswith("Pokémon")
    assert product.availability == Availability.OUT_OF_STOCK
    assert product.price is None  # Shopify "0.00" placeholder, not a real price


def test_multi_variant_product_takes_cheapest_orderable_variant():
    """variants[0] would lie here: the first variant is sold out at 59.90 €,

    the second (also sold out) is 169.90 €, and only the third — "x1 Carte
    avec magazine" at 69.90 € — is orderable. cheapest_orderable_price must
    pick that one, and the product must read as available.
    """
    scraper = CardLabTcg(http=None)
    p = next(x for x in _load_products() if x["id"] == 16058394771791)
    variants = p["variants"]
    assert variants[0]["available"] is False
    assert variants[0]["price"] == "59.90"

    product = scraper._parse_product(p)
    assert product.price == "69.90 €"
    assert product.availability in (Availability.IN_STOCK, Availability.PREORDER)


def test_yugioh_products_are_yielded_but_uncategorized():
    """Yu-Gi-Oh! products must not be silently dropped by the plugin — the

    core filters them out via the keyword gate because `category` carries no
    game token, but fetch() itself must still yield them. 3 of the 5 name
    Yu-Gi-Oh! directly in the title; 2 ("Bundle x3 Limit Over Collection…")
    only reveal it in body_html.
    """
    yugioh_ids = {
        15979026678095,
        15978602234191,
        15978600399183,
        15977727557967,
        15977727459663,
    }
    products = {p["id"]: p for p in _load_products()}
    assert yugioh_ids <= products.keys()

    scraper = CardLabTcg(http=None)
    for product_id in yugioh_ids:
        product = scraper._parse_product(products[product_id])
        assert product is not None
        assert product.category == ""

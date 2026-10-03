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
    parsed = (scraper._parse_product(p) for p in _load_products())
    return [p for p in parsed if p is not None]


def test_parses_every_sealed_product():
    # The plugin never filters by keyword/game — that's the core's job. Of the
    # 244 fixture products, the 57 single cards and Elite Lab Bags are the only
    # ones dropped: a class the core cannot tell apart (2026-10-03 audit).
    assert len(_load_products()) == 244
    assert len(_parse_all()) == 187


def test_game_classification_matches_recon_counts():
    products = _parse_all()
    pokemon = sum(1 for p in products if p.category.startswith("Pokémon"))
    one_piece = sum(1 for p in products if p.category.startswith("One Piece"))
    unattributed = sum(1 for p in products if p.category == "")

    assert pokemon == 135
    assert one_piece == 34
    # 5 Yu-Gi-Oh! + the house "Booster Mystère" boxes and a few titles no rule
    # reaches. (157/53/34 before the singles were dropped and the "Poke-Lab"
    # vendor started answering for unattributed Pokémon stock.)
    assert unattributed == 18


def test_availability_cross_tab():
    # Recon's first cross-tab (19/39/68/118) read a bare "date de sortie" as a
    # pre-order tell. On this store that is a spec-sheet line quoting a *past*
    # date on ordinary sold-out stock, so 37 of those COMING_SOON rows were
    # really OUT_OF_STOCK and two in-stock products were graded PREORDER.
    products = _parse_all()
    counts = {a: 0 for a in Availability}
    for p in products:
        counts[p.availability] += 1

    assert counts[Availability.PREORDER] == 10
    assert counts[Availability.IN_STOCK] == 38
    assert counts[Availability.COMING_SOON] == 15
    assert counts[Availability.OUT_OF_STOCK] == 124
    assert sum(counts.values()) == 187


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
    assert len(with_release) == 44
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
    assert langs.get("jp") == 60
    assert langs.get("cn") == 20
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
    # (Three of the seven are single cards, now dropped by the plugin.)
    products = _parse_all()
    eb = [p for p in products if "EB0" in p.name or "EB1" in p.name]
    assert len(eb) == 4
    for p in eb:
        assert p.category.startswith("One Piece"), p.name

    # ...but a Pokemon Epee & Bouclier code must not read as One Piece.
    from sites.cardlabtcg import _detect_game

    assert _detect_game("Display EB12 Tempête Argentée", "") == "Pokémon"


def test_single_variant_product_fields():
    scraper = CardLabTcg(http=None)
    p = next(x for x in _load_products() if x["id"] == 16283480457551)
    product = scraper._parse_product(p)

    assert product.id == "16283480457551"
    assert product.name == "One Piece Saikyo JUMP 2026 Luffy / Ace / Whitebeard SET"
    assert product.url == (
        "https://cardlabtcg.com/products/"
        "one-piece-saikyo-jump-2026-luffy-ace-whitebeard-set"
    )
    assert product.price == "49.90 €"
    assert product.category.startswith("One Piece")
    # available: true + pre-order wording in body_html -> PREORDER.
    assert product.availability == Availability.PREORDER
    assert product.release == "Expédition prévue Fin Août 2026"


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
    """variants[0] would lie here: the first variant is sold out at 144.90 €,

    and only the second, at 149.90 €, is orderable. cheapest_orderable_price
    must pick that one, and the product must read as available.
    """
    scraper = CardLabTcg(http=None)
    p = next(x for x in _load_products() if x["id"] == 15589841305935)
    variants = p["variants"]
    assert variants[0]["available"] is False
    assert variants[0]["price"] == "144.90"

    product = scraper._parse_product(p)
    assert product.price == "149.90 €"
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


# --- 2026-10-03 coverage audit -------------------------------------------------

# A slice of the live root catalogue: Pokémon stock whose title and body name
# no game (vendor "Poke-Lab™"), single cards in the shapes the shop writes them,
# an Elite Lab Bag, and sealed products that must survive the singles rule.
COVERAGE = Path(__file__).parent.parent / "fixtures" / "cardlabtcg_coverage.json"


def _coverage():
    scraper = CardLabTcg(http=None)
    raw = json.loads(COVERAGE.read_text())["products"]
    parsed = (scraper._parse_product(p) for p in raw)
    return {p.name: p for p in parsed if p is not None}


def _tracked(products):
    import config
    from scraper.filters import is_target

    return {
        p.name for p in products
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    }


def test_pokelab_vendor_attributes_untitled_pokemon_stock():
    products = _coverage()
    tracked = _tracked(products.values())
    for name in (
        # In stock on the day of the audit, and never tracked until then.
        "Display Sun & Moon Dream Come True (Set A)",
        "Display Sun & Moon All Stars Collection (Set A)",
        "Booster Super Electric Breaker",
        'Display Shadow Of The Blue Sea "Lost Origin"',
        # A CardLab-vendor title, attributed by its product-line keyword.
        "Premium Trainer Box Mega",
    ):
        assert name in tracked, name
        assert products[name].category.startswith("Pokémon")
    # The vendor only answers when nothing else did, and never for Yu-Gi-Oh!
    # or the shop's own mystery boxes (vendor "CardLab™").
    yugioh = "Display Japonaise Yu-Gi-Oh! Limit Over Collection - The Heroes"
    assert products[yugioh].category == ""
    assert products["Booster Mystère"].category == ""


def test_single_cards_and_bags_are_dropped():
    names = set(_coverage())
    for name in (
        "Lugia 142/103 30TH M6a",                     # classify's card number
        "Pikachu ex 131/M-P Futuristic Rare 30TH",    # promo number
        "Charizard No.006 Base Set",
        "Mewtwo de Rocket Exclusif ELB™ - SAR",       # trailing rarity
        "Baggy P-084 Gołd SP",                        # One Piece promo
        'Elite Lab Bag™ "Card Edition"',
    ):
        assert name not in names, name
    for name in (
        "Display Mega Dream ex - M2a",
        "Deck Set Premium 30th Celebration Noctali & Mentali - Japonais",
        'ELB 01 - Elite Lab Box™ "Rocket Edition" - Vague 2',
    ):
        assert name in names, name


def test_singles_rule_is_the_plugins_own_not_classify():
    # `classify` describes products and never selects them (CLAUDE.md,
    # "Product classification"): the exclusion is local token rules.
    import inspect

    import sites.cardlabtcg as module
    from sites.cardlabtcg import _is_single_or_bag

    assert "from scraper.classify import" not in inspect.getsource(module)
    assert _is_single_or_bag("Lugia 142/103 30TH M6a")
    assert _is_single_or_bag("Monkey D. Luffy Manga OP05-119")
    assert not _is_single_or_bag("Display SV8 Super Electric Breaker")
    assert not _is_single_or_bag("Booster EB04 - Egghead Crisis")

"""Offline tests for the Snooop scraper.

The fixtures (``fixtures/snooop_pokemon.json``, ``fixtures/snooop_one_piece.json``)
are curated subsets of the real collection feeds captured 2026-08-19, hand-picked
to cover every branch documented in ``specs/snooop.md``. Every test parses them
directly — no network access.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import config
import sites.snooop as snooop
from scraper.deals import deal_info
from scraper.filters import is_french_product, is_target
from scraper.models import Availability
from sites.snooop import Snooop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "snooop_pokemon.json"
ONE_PIECE = FIXTURES / "snooop_one_piece.json"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["products"]


def _parse(path: Path, game_label: str):
    scraper = Snooop(http=None)  # _parse_product never touches the network
    return [
        product
        for raw in _load(path)
        if (product := scraper._parse_product(raw, game_label)) is not None
    ]


def _pokemon():
    return _parse(POKEMON, "Pokémon")


def _one_piece():
    return _parse(ONE_PIECE, "One Piece")


def _by_id(products, product_id: str):
    return next(p for p in products if p.id == product_id)


def test_every_fixture_product_parses():
    assert len(_pokemon()) == 11
    assert len(_one_piece()) == 6


def test_ids_are_unique():
    products = _pokemon() + _one_piece()
    assert len({p.id for p in products}) == len(products)


def test_in_stock_product_fields():
    p = _by_id(_pokemon(), "15394597634371")
    assert p.name == "Display | Pokémon | Abyss Eye (m5) | 🇯🇵"
    assert p.url == "https://snooop.gg/products/display-pokemon-abyss-eye-m5"
    assert p.price == "129.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Display"
    assert p.language == "jp"
    assert p.image_url is not None and p.image_url.startswith("https://cdn.shopify.com/")


def test_price_and_availability_come_from_the_cheapest_orderable_variant():
    """variants[0] here is a sold-out 259,90 € "Dracaufeu"; three orderable
    variants sit behind it at 229,90 €. Reading the first variant would report
    the product out of stock at a price nobody can pay (spec gotcha #1)."""
    p = _by_id(_pokemon(), "15259881308483")
    assert p.availability == Availability.IN_STOCK
    assert p.price == "229.90 €"


def test_fully_sold_out_multi_variant_keeps_the_cheapest_listed_price():
    """Nothing orderable -> OUT_OF_STOCK, but the listed price is still the
    useful preview of what it costs when it comes back."""
    p = _by_id(_pokemon(), "15347884032323")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "14.90 €"


def test_announced_product_with_placeholder_price_has_no_price():
    """The store lists an "A Paraitre" item at 0.00 until it sets a real price.
    Emitting "0.00 €" would fire a bogus PRICE_APPEARED now and a bogus drop
    later (spec gotcha #2)."""
    p = _by_id(_pokemon(), "15384581177667")
    assert p.name.startswith("A Paraitre ETB")
    assert p.availability == Availability.COMING_SOON
    assert p.price is None


def test_announced_multi_variant_placeholder_price_has_no_price():
    p = _by_id(_pokemon(), "15384576622915")
    assert p.availability == Availability.COMING_SOON
    assert p.price is None


def test_accented_a_paraitre_prefix_is_recognised_and_keeps_its_real_price():
    p = _by_id(_pokemon(), "15172201775427")
    assert p.name.startswith("A Paraître")
    assert p.availability == Availability.COMING_SOON
    assert p.price == "119.90 €"


def test_precommande_items_are_coming_soon_while_not_orderable():
    """Both live pre-orders are announced but sold out; the price is known, so
    it is carried, and the release date is read out of body_html."""
    for product_id, price in (("15383161241923", "239.90 €"), ("15383169892675", "21.90 €")):
        p = _by_id(_one_piece(), product_id)
        assert p.name.startswith("Précommande")
        assert p.availability == Availability.COMING_SOON
        assert p.price == price
        assert p.release == "28/08/2026"


def test_preorder_branch_opens_when_a_variant_becomes_orderable():
    """No live product exercises this today (spec gotcha under "Availability"),
    but it is the transition the whole project exists to catch: the same title,
    now orderable, must read PREORDER so diff emits PREORDER_OPEN."""
    availability = Snooop._availability

    assert availability("Précommande Display | One Piece | OP-17", True) == Availability.PREORDER
    assert availability("Précommande Display | One Piece | OP-17", False) == Availability.COMING_SOON
    assert availability("A Paraitre ETB | Pokémon", True) == Availability.PREORDER
    assert availability("A Paraître | Coffret | Pokémon", False) == Availability.COMING_SOON
    assert availability("Display | Pokémon | Abyss Eye (m5)", True) == Availability.IN_STOCK
    assert availability("Display | Pokémon | Abyss Eye (m5)", False) == Availability.OUT_OF_STOCK


def test_announced_prefix_must_lead_the_title():
    """"à paraître" in the middle of a name is prose, not a state marker."""
    assert Snooop._availability(
        "Display | Pokémon | EB12 (produit à paraître ailleurs)", True
    ) == Availability.IN_STOCK


def test_release_date_accepts_a_bare_month_and_rejects_a_confirmer():
    """The store writes "à confirmer" when it has no date yet — that is not a
    date, and must not be shown as one."""
    assert _by_id(_pokemon(), "15356960375107").release == "Juillet 2026"
    assert _by_id(_pokemon(), "15384581177667").release is None


def test_release_date_survives_the_markup_the_description_was_written_with():
    """Two products state the same date; one wraps it in a bare <strong>, the
    other in the attributed <strong data-start=…> Shopify's editor emits (16/695
    products, incl. every "30e Anniversaire" pre-order). Matching the tags
    themselves dropped the whole attributed half."""
    assert _by_id(_pokemon(), "15356999369027").release == "Juillet 2026"


def test_release_date_reads_dates_from_any_tag_soup():
    body = (
        '<li>📅 Date de sortie officielle :\xa0'
        '<strong data-start="1300" data-end="1315">28/08/2026</strong></li>'
    )
    assert snooop._release_of(body) == "28/08/2026"
    assert snooop._release_of(
        "<p><span style='x'>Date de sortie</span> : <em>14 novembre 2025</em></p>"
    ) == "14 novembre 2025"
    assert snooop._release_of(
        "<li>Date de sortie officielle : <strong>à confirmer</strong></li>"
    ) is None
    assert snooop._release_of("") is None


def test_language_comes_from_the_title_flag_not_the_french_prose():
    """Titles are French whatever the product's language, so filters.is_french
    would read every import as French (spec gotcha #3)."""
    pokemon = _pokemon()
    assert _by_id(pokemon, "9633435353411").language == "en"       # 🇬🇧
    assert _by_id(pokemon, "15356960375107").language == "fr"      # 🇫🇷
    assert _by_id(_one_piece(), "15392346374467").language == "cn"  # 🇨🇳

    jp = _by_id(pokemon, "15394597634371")
    assert jp.language == "jp"
    assert not is_french_product(jp)


def test_a_flagless_title_leaves_the_central_heuristic_in_charge():
    p = _by_id(_pokemon(), "15187335545155")
    assert p.language is None
    assert is_french_product(p)


def test_category_carries_both_the_game_label_and_the_product_type():
    """The keyword gate needs the game (14/695 titles never name it); deal
    detection needs the type. One field, two consumers."""
    assert _by_id(_one_piece(), "15384128422211").category == "One Piece Deck"
    assert _by_id(_pokemon(), "15347884032323").category == "Pokémon Coffret"


def test_game_label_in_category_keeps_an_unnamed_product_tracked():
    """"Inscription | Combat de Ligue | …" names no game at all — the label is
    what makes the central keyword gate see it (and "tournoi" then drops it)."""
    ticket = _by_id(_pokemon(), "15388611838275")
    assert "pokemon" not in ticket.name.lower()
    assert ticket.category == "Pokémon Tournoi"


def test_tournament_tickets_are_excluded_by_the_central_keyword_gate():
    """Event tickets sit in the game collections with a Tournoi product_type;
    config.EXCLUDE_KEYWORDS already covers them — but only because the type is
    carried into category (spec gotcha #4)."""
    for products, product_id in ((_pokemon(), "15388611838275"),
                                 (_one_piece(), "15388560261443")):
        p = _by_id(products, product_id)
        assert not is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_real_products_pass_the_keyword_gate():
    tracked = [
        p for p in _pokemon() + _one_piece()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 15  # all 17 minus the two Tournoi tickets


def test_display_gets_a_per_booster_price_from_its_explicit_count():
    """"Display (36 boosters)" spells the count out, so the per-booster figure
    is exact rather than the ×36 default estimate."""
    p = _by_id(_pokemon(), "15356960375107")
    info = deal_info(p, config.GREAT_DEAL_THRESHOLD, config.DEAL_PACK_DEFAULTS,
                     config.GREAT_DEAL_MIN)
    assert info is not None
    assert info.pack_count == 36
    assert info.estimated is False
    assert round(info.price_per_pack, 2) == 6.39
    assert info.implausible is False


def test_availability_spread_across_the_fixtures():
    counts = Counter(p.availability for p in _pokemon() + _one_piece())
    assert counts[Availability.IN_STOCK] == 7
    assert counts[Availability.OUT_OF_STOCK] == 5
    assert counts[Availability.COMING_SOON] == 5


def test_products_without_a_handle_or_variants_are_skipped():
    """A missing handle would build a dead /products/ link on a hot pre-order;
    no variants means nothing to price. Skipping beats emitting junk."""
    scraper = Snooop(http=None)
    base = {"id": 1, "title": "Display | Pokémon", "handle": "d",
            "variants": [{"price": "10.00", "available": True}]}

    assert scraper._parse_product(base, "Pokémon") is not None
    assert scraper._parse_product({**base, "id": None}, "Pokémon") is None
    assert scraper._parse_product({**base, "handle": None}, "Pokémon") is None
    assert scraper._parse_product({**base, "variants": []}, "Pokémon") is None


def test_product_without_image_is_still_parsed():
    scraper = Snooop(http=None)
    raw = {"id": 2, "title": "Display | Pokémon", "handle": "d", "images": [],
           "variants": [{"price": "10.00", "available": True}]}
    product = scraper._parse_product(raw, "Pokémon")
    assert product is not None and product.image_url is None


def test_fetch_reads_both_collections_and_dedupes_by_id(monkeypatch):
    seen: list[str] = []

    def fake_iter(scraper, handle):
        seen.append(handle)
        source = POKEMON if "pokemon" in handle else ONE_PIECE
        return _load(source)

    monkeypatch.setattr("sites.snooop.iter_collection_products", fake_iter)
    products = list(Snooop(http=None).fetch())

    assert seen == ["trading-card-game-pokemon", "trading-card-game-one-piece"]
    assert len(products) == 17
    assert len({p.id for p in products}) == 17


def test_site_is_enabled_and_declares_the_shopify_guards():
    assert "snooop" in config.SITES
    assert Snooop.throttle_group == "shopify"
    assert Snooop.impersonate == "chrome"

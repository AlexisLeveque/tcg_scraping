"""Offline tests for the Jap'On Demande scraper.

Fixtures were captured from the Shopify ``products.json`` API (curated 13-product
samples, not full page dumps — see specs/japondemande.md gotcha #10):
  - fixtures/japondemande_pokemon.json    (collections/cards-games-pokemon)
  - fixtures/japondemande_one_piece.json  (collections/cards-anime-one-piece)

All tests call ``_parse_product()`` directly — no network access is required.
The sealed-goods filter (spec gotcha #1) means single-card entries in the
fixtures are expected to parse to ``None`` and be excluded.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from scraper.models import Availability
from sites.japondemande import JaponDemande

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON = FIXTURES / "japondemande_pokemon.json"
ONE_PIECE = FIXTURES / "japondemande_one_piece.json"


#: The day the fixtures were captured. Every "future release date" in them is
#: future *relative to this*, and to nothing else.
CAPTURED_ON = date(2026, 7, 15)


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    """Read the fixtures on the day they were captured.

    ``JaponDemande._availability`` compares the shop's hand-written release date
    against ``datetime.now()``, so the whole "is this a pre-order?" half of this
    file has an expiry date: on 2026-08-25 the OP-17 display's 25/08/2026 became
    today, the assertion flipped to ``IN_STOCK``, and CI went red on a scraper
    nobody had touched in weeks. A saved fixture is a photograph — the honest
    thing is to look at it from where it was taken, not to keep pushing its
    dates forward every few weeks.

    Autouse because a *new* clock-dependent test written here would otherwise
    inherit the same time bomb by default.
    """
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(CAPTURED_ON.year, CAPTURED_ON.month, CAPTURED_ON.day, 12)

    monkeypatch.setattr("sites.japondemande.datetime", FrozenDatetime)


def _load(fixture_path: Path) -> list:
    scraper = JaponDemande(http=None)  # _parse_product doesn't touch the network
    data = json.loads(fixture_path.read_text())
    results = []
    for p in data.get("products", []):
        parsed = scraper._parse_product(p)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_only_sealed_pokemon_products():
    """13 products in the fixture, but only the sealed ones (displays, a
    starter deck, a booster) survive the sealed-goods filter — the 6 single
    cards are dropped."""
    products = _load(POKEMON)
    assert len(products) == 6
    ids = {p.id for p in products}
    assert "9021719380156" not in ids  # single card, excluded


def test_parses_only_sealed_one_piece_products():
    """13 products in the fixture, but only the sealed ones survive the
    sealed-goods filter — the 7 single cards are dropped."""
    products = _load(ONE_PIECE)
    assert len(products) == 6
    ids = {p.id for p in products}
    assert "9392216015036" not in ids  # single card, excluded


def test_open_preorder_product():
    """Future release date + available:true -> PREORDER (open, orderable now)."""
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "9408257196220")
    assert p.name == "Display One Piece Card Game OP-17 The World's Strongest Warriors"
    assert p.url == (
        "https://japondemande.com/products/"
        "display-one-piece-card-game-op-17-the-worlds-strongest-warriors"
    )
    assert p.price == "229.90 €"
    assert p.release == "25/08/2026"
    assert p.availability == Availability.PREORDER


def test_sold_out_sealed_product():
    """No parseable release date + available:false -> OUT_OF_STOCK."""
    products = _load(ONE_PIECE)
    p = next(p for p in products if p.id == "9135190966460")
    assert p.name == (
        "Carton Display PRB-02 One Piece Card Game Premium Booster The Best Vol.02 20Pcs"
    )
    assert p.price == "549.90 €"
    assert p.release is None
    assert p.availability == Availability.OUT_OF_STOCK


def test_in_stock_sealed_product():
    """Past release date + available:true -> IN_STOCK."""
    products = _load(POKEMON)
    p = next(p for p in products if p.id == "8772064313532")
    assert p.name == "Display Pokemon White Flare Sv11 Pokemon"
    assert p.price == "184.90 €"
    assert p.release == "09/06/2025"
    assert p.availability == Availability.IN_STOCK


def test_out_of_stock_sealed_product_with_partial_release_date():
    """A "Date de sortie" of just "08/2025" (no day) doesn't match the
    DD/MM/YYYY regex, so release is None; availability still derives cleanly
    from `available`."""
    products = _load(POKEMON)
    p = next(p for p in products if p.id == "8942307705020")
    assert p.name == "Booster Pokemon x McDonald's"
    assert p.release is None
    assert p.availability == Availability.OUT_OF_STOCK


def test_impossible_release_date_does_not_crash():
    """A hand-typed impossible date (day 35 / month 25) matches RELEASE_RE but
    is rejected by strptime; the guard must treat it as no release instead of
    raising and aborting the whole run. release passes through raw for display."""
    scraper = JaponDemande(http=None)
    bad_date = {
        "id": 9999999999999,
        "title": "Display Pokemon Broken Date Sv99 Pokemon",
        "handle": "display-pokemon-broken-date",
        "body_html": "<ul><li><b> Date de sortie : 35/07/2026</b></li></ul>",
        "product_type": "Cartes",
        "tags": ["Cards", "Pokemon"],
        "variants": [{"price": "99.90", "available": True}],
        "images": [],
    }
    p = scraper._parse_product(bad_date)
    assert p is not None
    assert p.release == "35/07/2026"  # raw string still surfaced for display
    assert p.availability == Availability.IN_STOCK  # not PREORDER — date unparseable


def test_single_card_entries_excluded_by_sealed_filter():
    """Single-card titles (e.g. "Pokemon M2 013/080 RR Pokemon Mega Inferno X",
    "ST30-001 L One Piece Card Game") also contain "Pokemon"/"One Piece", so
    only the sealed-goods filter (not the central keyword filter) keeps them
    out of scope."""
    scraper = JaponDemande(http=None)
    single_card = {
        "id": 9021719380156,
        "title": "Pokemon M2 013/080 RR Pokemon Mega Inferno X",
        "handle": "pokemon-m2-013-080-rr-pokemon-mega-inferno-x",
        "body_html": "<ul><li><b>Materiel : Papier</b></li></ul>",
        "product_type": "Cartes",
        "tags": ["Cards", "Pokemon"],
        "variants": [{"price": "14.90", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(single_card) is None


def test_product_with_no_id_returns_none():
    scraper = JaponDemande(http=None)
    bad = {
        "id": "",
        "title": "Ghost Display Pokemon",
        "handle": "ghost",
        "product_type": "Cartes",
        "tags": [],
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_product_with_no_variants_returns_none():
    scraper = JaponDemande(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless Display Pokemon",
        "handle": "variantless",
        "product_type": "Cartes",
        "tags": [],
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad) is None


def test_image_url_extracted():
    products = _load(POKEMON)
    p = next(p for p in products if p.id == "9428320190652")
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0642/2059/4364/files/"
        "product_cards_pokemon_display_mega-storm-emeralda.jpg?v=1783380310"
    )


def test_site_is_tagged_japanese_and_excluded_from_french_deal_channels():
    """The whole catalogue is Japanese import and the titles never say so, so
    the site declares it — otherwise every product reads as French and lands in
    the French-only curated deal channels."""
    from scraper.deal_alert import is_deal_alert
    from scraper.models import Game

    assert JaponDemande.language_hint == "jp"

    product = _load(POKEMON)[0]
    product.game = Game.POKEMON
    product.availability = Availability.IN_STOCK
    product.category = "display"
    product.price = "10,00 €"
    rules = {Game.POKEMON: [("display", 200.0)]}

    assert is_deal_alert(product, rules)   # untagged JP name reads as French...
    product.language = JaponDemande.language_hint
    assert not is_deal_alert(product, rules)   # ...the site language excludes it.

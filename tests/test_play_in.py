"""Offline tests for the Play-in scraper.

Play-in is JS-rendered: the live scraper drives a headless browser (Playwright)
to obtain the catalogue Server Action response. These tests never touch the
network or a browser — they exercise the pure parsing/mapping helpers against a
real captured page-1 flight response saved in ``fixtures/play-in_catalog.txt``.

The fixture is stored as the raw response **bytes**, which Play-in serves as
double-encoded UTF-8; the test decodes it exactly like ``render.Captured.text``
does (``utf-8``/replace) so the ``_fix`` repair is exercised end-to-end.
"""

from __future__ import annotations

from pathlib import Path

from scraper.models import Availability, Game
from sites.play_in import (
    PlayIn,
    _availability,
    _fix,
    _game,
    _parse_catalog,
    _slug,
    _to_product,
)

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "play-in_catalog.txt"
BASE_URL = "https://www.play-in.com"


def _load_env() -> dict:
    text = FIXTURE.read_bytes().decode("utf-8", "replace")
    env = _parse_catalog(text)
    assert env is not None, "fixture should contain a catalogue payload"
    return env


def _products() -> list:
    env = _load_env()
    out = []
    for item in env["catalog"]["items"]:
        sp = item.get("sealedProduct")
        if sp:
            p = _to_product(sp, BASE_URL)
            if p is not None:
                out.append(p)
    return out


def test_parse_catalog_envelope():
    env = _load_env()
    assert env["totalCount"] == 179          # full Pokémon catalogue size
    assert env["itemsPerPage"] == 50
    assert env["page"] == 1
    assert len(env["catalog"]["items"]) >= 40  # a full first page


def test_parses_a_full_page_of_products():
    products = _products()
    assert len(products) >= 40
    assert all(p.id and p.name and p.url for p in products)
    assert all(p.url.startswith(f"{BASE_URL}/fr/produit/") for p in products)


def test_known_preorder_product_fields():
    # Booster Méga-Évolution – Nuit Noire (id 650368): a priced, orderable
    # pre-order — exercises accents, price format, availability and URL.
    product = next(p for p in _products() if p.id == "650368")
    assert product.name == "Booster Méga-Évolution – Nuit Noire - Pokémon FR"
    assert product.game == Game.POKEMON
    assert product.category == "Booster Pokémon français"
    assert product.price == "6,90 €"
    assert product.availability == Availability.PREORDER
    assert product.release == "17/07/2026"
    assert product.url == (
        f"{BASE_URL}/fr/produit/650368/"
        "booster-mega-evolution-nuit-noire-pokemon-fr"
    )
    assert product.image_url and product.image_url.startswith("https://media.play-in.com/")


def test_availability_states_are_mapped():
    states = {p.availability for p in _products()}
    # The captured page mixes released stock and a live pre-order.
    assert Availability.IN_STOCK in states
    assert Availability.OUT_OF_STOCK in states
    assert Availability.PREORDER in states
    assert Availability.UNKNOWN not in states  # every item classified


def test_fix_repairs_double_encoded_utf8():
    assert _fix("PokÃ©mon") == "Pokémon"
    assert _fix("Ã‰volution") == "Évolution"
    assert _fix("plain ascii") == "plain ascii"
    assert _fix("") == ""


def test_slug_is_url_safe():
    assert _slug("Booster Méga-Évolution – Nuit Noire - Pokémon FR") == (
        "booster-mega-evolution-nuit-noire-pokemon-fr"
    )
    assert _slug("Deck ST-30 (One Piece)") == "deck-st-30-one-piece"


def test_game_mapping_from_family():
    assert _game({"family": {"transName": "PokÃ©mon"}}) == Game.POKEMON
    assert _game({"family": {"transName": "One Piece"}}) == Game.ONE_PIECE
    assert _game({"family": {"transName": "Accessoires"}}) == Game.OTHER
    assert _game({}) == Game.OTHER


def test_availability_preorder_split():
    # PreOrder + sellable → orderable pre-order; PreOrder + not sellable →
    # announced-not-yet-orderable (drives the PREORDER_OPEN transition).
    assert _availability({"schemaAvailability": "PreOrder", "sellable": True}) == (
        Availability.PREORDER
    )
    assert _availability({"schemaAvailability": "PreOrder", "sellable": False}) == (
        Availability.COMING_SOON
    )
    assert _availability({"schemaAvailability": "InStock", "sellable": True}) == (
        Availability.IN_STOCK
    )
    assert _availability({"schemaAvailability": "OutOfStock", "sellable": False}) == (
        Availability.OUT_OF_STOCK
    )


def test_registered_name():
    assert PlayIn.name == "play-in"
    assert PlayIn.base_url == BASE_URL

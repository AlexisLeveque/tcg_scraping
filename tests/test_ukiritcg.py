import copy
import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability, Game
from sites.ukiritcg import UkiriTCG, _category, _language

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ITEMS = json.loads((FIXTURES / "ukiritcg.json").read_text(encoding="utf-8"))


def _scraper(items=ITEMS) -> UkiriTCG:
    def fake_get(url: str) -> str:
        assert "/wp-json/wc/store/v1/products" in url and "per_page=100" in url
        # "per_page=100" contains "page=1" too: match the page parameter itself.
        return json.dumps(items if "&page=1&" in url or url.endswith("&page=1") else [])

    s = UkiriTCG(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s


def _by_id(items=ITEMS) -> dict:
    return {p.id: p for p in _scraper(items).fetch()}


def test_counts_singles_scoped_out_and_all_tracked():
    products = list(_scraper().fetch())
    assert len(products) == len({p.id for p in products}) == 48
    ids = {p.id for p in products}
    assert "1392" not in ids  # single card
    assert "1108" not in ids  # graded slab
    assert "1270" not in ids  # master set of singles
    assert "1312" in ids  # sealed promo booster kept
    tracked = [
        p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 48


def test_out_of_stock_display():
    p = _by_id()["1226"]
    assert p.name == "Display – Pokémon – Tempête argentée – EB12 – Français"
    assert p.url.startswith("https://www.ukiritcg.com/")
    assert p.price == "349,90 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon Display"
    assert p.language == "fr"
    assert UkiriTCG.game_hint == Game.POKEMON


def test_in_stock_coffret_without_game_in_title_dependency():
    p = _by_id()["1430"]
    assert p.price == "434,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.image_url


def test_never_preorder():
    assert {p.availability for p in _scraper().fetch()} == {
        Availability.IN_STOCK,
        Availability.OUT_OF_STOCK,
    }


def test_category_carries_game_and_type():
    assert _category("BLISTER MEGA EVOLUTION") == "Pokémon Blister"
    assert _category("TRIPACK MEGA EVOLUTION") == "Pokémon Tripack"
    assert _category("Display One Piece OP-09") == "One Piece Display"


def test_language():
    assert _language("BOOSTER 151C VOLUME 3 – CN") == "cn"
    assert _language("DISPLAY FEARLESS TERASTAL – VERSION CHINOISE") == "cn"
    assert _language("Display Mega brave M1B – JPN") == "jp"
    assert _language("DISPLAY POKÉMON STELLAR MIRACLE – SV7") == "jp"
    assert _language("BLISTER POKEMON ÉVOLUTION À PALDEA – 1 BOOSTER – EV02") is None
    assert _language("BLISTER MEGA EVOLUTION") is None
    # The shop's language category, read by the same vocabulary as the title.
    assert _language("Classeur gempack 2 – Nymphali", "Pokemon chinois") == "cn"
    assert _language("BLISTER MEGA EVOLUTION", "Pokemon français") == "fr"
    # A decimal subset is the international code a French title writes.
    assert _language("Coffret Destinées de Paldea SV4.5") is None
    assert _language("booster sv8 promo") is None  # codes are upper-case only


def test_accessory_without_card_keyword_is_yielded():
    """Only the singles categories scope out; the core types the rest."""
    assert "976" in _by_id(ITEMS)


def test_no_price_is_none():
    items = copy.deepcopy(ITEMS)
    for i in items:
        if i["id"] == 1226:
            i["prices"]["price"] = "0"
    assert _by_id(items)["1226"].price is None

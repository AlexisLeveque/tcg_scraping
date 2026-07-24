"""Offline tests for the Relic TCG scraper.

Fixture (fixtures/relictcg.json) is a curated 6-product subset of the live
221-product union of the 5 scraped collections, hand-picked to cover both
availability branches, both games, the multi-variant case and the titles that
never say "Pokémon" (see specs/relictcg.md). All tests parse it directly — no
network access is required.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import config
from scraper.deal_alert import is_deal_alert
from scraper.filters import detect_game, is_french_product, is_target
from scraper.models import Availability, Game
from sites.relictcg import RelicTCG

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "relictcg.json"

# The collection each fixture product was drawn from pins its game — every
# scraped listing on this store is single-game (see specs/relictcg.md).
_GAMES = {
    "16318713430361": Game.POKEMON,    # pokemon (IN_STOCK, FR display)
    "7815512621279": Game.POKEMON,     # pokemon (OUT_OF_STOCK, no game word)
    "15127726424409": Game.POKEMON,    # pokemon-japonais (IN_STOCK, JP import)
    "8015495692511": Game.POKEMON,     # pokemon-coffrets (multi-variant ETB)
    "16387140845913": Game.ONE_PIECE,  # one-piece (IN_STOCK, EN import)
    "16169056207193": Game.ONE_PIECE,  # one-piece (OUT_OF_STOCK, FR display)
}


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all() -> list:
    scraper = RelicTCG(http=None)  # _parse_product doesn't touch the network
    out = []
    for raw in _load_raw():
        product = scraper._parse_product(raw, _GAMES[str(raw["id"])])
        if product is not None:
            out.append(product)
    return out


def _by_id(product_id: str):
    return next(p for p in _parse_all() if p.id == product_id)


def test_parses_all_products():
    assert len(_parse_all()) == 6


def test_required_fields_present():
    for p in _parse_all():
        assert p.id and p.name
        assert p.url.startswith("https://www.relictcg.com/products/")
        assert p.image_url and p.image_url.startswith("https://")


def test_in_stock_product():
    p = _by_id("16318713430361")
    assert p.name == "Display - Pokémon - Méga-Évolution - Nuit Noire [ME05] - FR"
    assert p.price == "210.00 €"
    assert p.availability is Availability.IN_STOCK
    assert p.game is Game.POKEMON


def test_out_of_stock_product():
    p = _by_id("16169056207193")
    assert p.availability is Availability.OUT_OF_STOCK
    # Sold out, but the listed price is still reported (it's the real price).
    assert p.price == "150.00 €"


def test_multi_variant_takes_all_variants():
    """Both colour variants are sold out, so the product is OUT_OF_STOCK.

    Availability is `any(variants)`, not `variants[0]`, so a box still buyable
    in one colour would read as orderable — see specs/relictcg.md gotcha #2.
    """
    p = _by_id("8015495692511")
    raw = next(r for r in _load_raw() if str(r["id"]) == "8015495692511")
    assert len(raw["variants"]) == 2
    assert p.availability is Availability.OUT_OF_STOCK
    assert p.price == "60.00 €"


def test_dearer_unorderable_variant_first_does_not_set_the_price():
    """The `variants[0]` regression this scraper's pricing exists to prevent.

    Every multi-variant product live today has identical prices across the
    split, so the fixture alone can't distinguish "cheapest orderable variant"
    from "first variant". The split *is* real (3 products) and vcollect showed
    the same store shape listing the dearer variant first, so the case is
    built here from the fixture's own multi-variant product: dearer variant
    first and sold out, cheaper one orderable. Reverting `_cheapest_price` to
    `variants[0]` would quote 95.00 € for a box the buyer can only get at
    60.00 €, and mark it IN_STOCK off the wrong variant.
    """
    raw = copy.deepcopy(
        next(r for r in _load_raw() if str(r["id"]) == "8015495692511")
    )
    raw["variants"][0].update(price="95.00", available=False)
    raw["variants"][1].update(price="60.00", available=True)

    p = RelicTCG(http=None)._parse_product(raw, Game.POKEMON)
    assert p.price == "60.00 €"
    assert p.availability is Availability.IN_STOCK


def test_category_carries_the_game_and_type():
    # product_type present -> both halves; absent -> game label alone.
    assert _by_id("16318713430361").category == "Pokémon Jeux de cartes"
    assert _by_id("7815512621279").category == "Pokémon"
    assert _by_id("16387140845913").category == "One Piece Jeux de cartes"


def test_titles_without_a_game_word_still_pass_the_central_filter():
    """The whole point of injecting the game into `category` (gotcha #3)."""
    p = _by_id("7815512621279")
    assert "pokemon" not in p.name.lower() and "pokémon" not in p.name.lower()
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is Game.POKEMON


def test_all_products_are_tracked_and_routed():
    for p in _parse_all():
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
        assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) is p.game


def test_import_tags_are_not_read_as_french():
    """`- JPN` / `- EN` suffixes keep imports out of the French-only channels."""
    assert not is_french_product(_by_id("15127726424409"))  # JPN display
    assert not is_french_product(_by_id("16387140845913"))  # EN booster
    assert is_french_product(_by_id("16318713430361"))      # FR display


def test_sold_out_etb_is_not_a_deal_alert():
    """Orderability gates the curated channels, whatever the price."""
    p = _by_id("8015495692511")
    assert "dresseur" in p.name.lower()
    assert not is_deal_alert(p, config.DEAL_ALERT_RULES)

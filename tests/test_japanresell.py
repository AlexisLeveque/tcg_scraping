"""Offline tests for the japanresell Shopify scraper."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import config
import sites.japanresell as jr
from scraper.filters import is_target
from scraper.models import Availability
from sites.japanresell import JapanResell

EXPECTED_PARSED = 45
EXPECTED_TRACKED = 45
FIX = Path(__file__).resolve().parent.parent / "fixtures"


def _raw(name: str) -> list[dict]:
    return json.loads((FIX / name).read_bytes())["products"]


def _parse_all() -> list:
    s = JapanResell(http=None)
    out = []
    for fixture, game in (
        ("japanresell.json", "Pokémon"),
        ("japanresell_one-piece-card-game.json", "One Piece"),
    ):
        out += [s._parse_product(r, game) for r in _raw(fixture)]
    return [p for p in out if p]


def _by_name(prefix: str):
    return next(p for p in _parse_all() if p.name.startswith(prefix))


def test_fixture_counts():
    ps = _parse_all()
    assert len(ps) == EXPECTED_PARSED
    assert len({p.id for p in ps}) == len(ps)
    tracked = [p for p in ps if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(tracked) == EXPECTED_TRACKED


def test_scope_outs():
    names = [p.name for p in _parse_all()]
    assert not any("Booster Pokémon Case" in n for n in names)
    assert not any("Saikyo Jump" in n or "CHOPPER" in n for n in names)
    # A sealed deck merely sold via a magazine is a real product.
    assert any(n.startswith("Starter Deck Ace & Sabo & Luffy") for n in names)


def test_magazine_scope_out_is_anchored_on_the_lead_noun():
    s = JapanResell(http=None)
    base = dict(_raw("japanresell.json")[0], product_type="TCG - Scellé", tags=[])
    assert s._parse_product(dict(base, title="CoroCiao! Vol.1 (Bonus Deck)"), "Pokémon") is None
    kept = s._parse_product(
        dict(base, title="Starter Deck Luffy (Weekly Shonen Jump 4-5, 2026)"), "One Piece"
    )
    assert kept is not None


def test_btob_is_dropped():
    s = JapanResell(http=None)
    p = dict(_raw("japanresell.json")[0], product_type="TCG - Scellé", tags=["btob"])
    assert s._parse_product(p, "Pokémon") is None


def test_known_product():
    p = _by_name("Display Pokémon MEGA Evolution - 30 ans")
    assert p.id == "16076919472462"
    assert p.url == (
        "https://japanresell.fr/products/"
        "display-pokemon-mega-evolution-30th-anmiversary-m6a"
    )
    assert p.price and p.price.startswith("209.90")
    assert p.availability == Availability.IN_STOCK
    # The display's own count, from "1 display = 20 boosters" in the body.
    assert p.category == "Pokémon Display 20 boosters"
    assert p.language is None  # untagged: the runner applies language_hint "jp"
    assert JapanResell.language_hint == "jp"


def test_shrink_variant_prices_cheapest_orderable():
    # Shrink variant sold out at 89.90, No Shrink in stock at 84.90.
    p = _by_name("Display Pokémon MEGA Evolution - Mega Symphonia")
    assert p.availability == Availability.IN_STOCK
    assert p.price and p.price.startswith("84.90")


def test_out_of_stock():
    p = _by_name("Display One Piece Card Game Anime25th")
    assert p.availability == Availability.OUT_OF_STOCK
    # "1 Booster = 6 cartes" must not beat "24 Boosters au total".
    assert p.category == "One Piece Display 24 boosters"


def test_languages():
    assert _by_name("Display Pokémon Gem Pack Vol.5").language == "cn"
    assert _by_name("Display Pokémon Collect 151 Journey").language == "cn"
    assert _by_name("One Piece Display OP15").language == "en"
    assert _by_name("Display One Piece Card Game Royal Bloodline").language is None


def test_no_preorder_availability():
    assert {p.availability for p in _parse_all()} <= {
        Availability.IN_STOCK,
        Availability.OUT_OF_STOCK,
    }


def test_every_request_honours_the_crawl_delay(monkeypatch):
    """Pagination included: the pacing lives in ``get``, not between listings."""
    sleeps: list[float] = []
    now = [100.0]
    monkeypatch.setattr(jr, "_sleep", sleeps.append)
    monkeypatch.setattr(jr, "_clock", lambda: now[0])

    class _Http:
        def get_text(self, url, **kw):
            return "{}"

    s = JapanResell(http=_Http())
    s._last_request = None
    s.get("https://japanresell.fr/a")
    now[0] += 3.0
    s.get("https://japanresell.fr/b")
    assert sleeps == [jr.CRAWL_DELAY - 3.0] and jr.CRAWL_DELAY >= 10


def test_fetch_dedupes(monkeypatch):
    pages = {
        "pokemon": _raw("japanresell.json"),
        "one-piece-card-game": _raw("japanresell_one-piece-card-game.json"),
    }
    # Same sealed product listed in both collections must be yielded once.
    dup = next(r for r in pages["pokemon"] if r.get("product_type") == "TCG - Scellé")
    pages["one-piece-card-game"] = pages["one-piece-card-game"] + [dup]
    monkeypatch.setattr(
        jr, "iter_collection_products", lambda scraper, handle: iter(pages[handle])
    )
    out = list(JapanResell(http=None).fetch())
    assert len(out) == len({p.id for p in out}) == EXPECTED_PARSED


def test_distribution_sanity():
    c = Counter(p.language for p in _parse_all())
    assert c[None] > c["cn"] >= 1  # None = untagged JP, filled by language_hint

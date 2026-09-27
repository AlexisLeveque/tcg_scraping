import json
import logging
import math
from pathlib import Path

import pytest

from scraper.models import Availability
from sites.pokecop import PayloadFormatError, Pokecop, _resolve_devalue

# /liens/_payload.json: the site-wide invitations index (10 series).
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "pokecop.json"


def _fetch_products(payload=None):
    scraper = Pokecop(http=None)  # fetch() below never touches the network
    data = payload if payload is not None else json.loads(FIXTURE.read_text())

    # Monkeypatch get_json to return the fixture payload directly, so we still
    # exercise the real fetch() (devalue resolution + filtering) rather than a
    # copy-pasted parsing helper.
    scraper.get_json = lambda url, **kwargs: data
    return list(scraper.fetch())


def test_parses_every_amazon_invitation_on_the_site():
    products = _fetch_products()
    # 10 series; 45 Amazon suppliers with availability == "invitation".
    assert len(products) == 45
    assert len({p.id for p in products}) == 45


def test_covers_every_series_with_an_invitation():
    # 9 of the 10 series; ME06 has no invitation yet.
    categories = {p.category for p in _fetch_products()}
    assert categories == {
        "Pokemon 30e Anniversaire",
        "Pokemon Chaos Ascendant",
        "Pokemon Flammes Fantasmagoriques",
        "Pokemon Héros Transcendants",
        "Pokemon Méga-Évolution",
        "Pokemon Nuit Noire",
        "Pokemon Pokébox",
        "Pokemon Premiers Partenaires",
        "Pokemon Équilibre Parfait",
    }


def test_ids_are_asins():
    for p in _fetch_products():
        assert len(p.id) == 10
        assert p.id.isupper()
        assert p.id.isalnum()


def test_all_products_are_preorder():
    for p in _fetch_products():
        assert p.availability == Availability.PREORDER


def test_sample_etb_product_fields():
    p = next(p for p in _fetch_products() if p.id == "B0H8SVJL9F")
    # Set name leads (item names repeat across sets); "30TH" is a placeholder
    # code, not an expansion, so it is not appended.
    assert p.name == "30e Anniversaire — Coffret Dresseur d'Élite 30 ans (ETB)"
    # pokecop's reference price is not Amazon's, so none is carried.
    assert p.price is None
    assert p.url.startswith("https://www.amazon.fr/dp/B0H8SVJL9F")
    assert "tag=pcop-21" in p.url
    assert p.category == "Pokemon 30e Anniversaire"
    assert p.release == "2026-09-16T00:00:00.000Z"


def test_real_set_code_is_appended():
    p = next(p for p in _fetch_products() if p.id == "B0FTFZMJGG")
    assert p.name == "Flammes Fantasmagoriques — Bundle 6 boosters [ME02]"
    names = {p.name for p in _fetch_products()}
    assert not any("[ME--]" in n or "[30TH]" in n for n in names)


def test_plain_amazon_link_excluded():
    """'Bundle 6 boosters' (30e Anniversaire) has an Amazon link but
    availability == 'link', not 'invitation' — it must not be yielded."""
    assert not any(p.id == "B0H8T1LY94" for p in _fetch_products())


def test_series_without_invitation_yields_nothing():
    """ME06 Règne Delta lists only Cardmarket 'upcoming' links today."""
    assert not any("Règne Delta" in p.name for p in _fetch_products())


def test_cardmarket_only_items_excluded():
    names = {p.name for p in _fetch_products()}
    assert not any("Ultra Premium Collection : Noctali" in n for n in names)
    assert not any("Coffret Figurine Mew" in n for n in names)


def test_not_recorded_in_price_history():
    assert Pokecop.record_history is False


def test_no_product_carries_a_price():
    assert all(p.price is None for p in _fetch_products())


def test_devalue_special_values_resolve_instead_of_raising():
    # -1 undefined, -2 hole, -3 NaN, -4 +inf, -5 -inf, -6 -0
    payload = [{"a": -1, "b": 1, "c": -4}, [-2, -3, -5, -6]]
    out = _resolve_devalue(payload)
    assert out["a"] is None and out["c"] == float("inf")
    hole, nan, neg_inf, neg_zero = out["b"]
    assert hole is None and math.isnan(nan) and neg_inf == float("-inf")
    assert neg_zero == 0 and math.copysign(1, neg_zero) == -1


def test_undefined_field_in_live_shape_still_parses():
    # An item gaining an `undefined` field (devalue -1) must not break the run.
    data = json.loads(FIXTURE.read_text())
    for slot in data:
        if isinstance(slot, dict) and "suppliers" in slot:
            slot["priceMax"] = -1
    assert len(_fetch_products(data)) == 45


@pytest.mark.parametrize(
    "url, asin",
    [
        ("https://www.amazon.fr/dp/B0H8SVJL9F?tag=pcop-21", "B0H8SVJL9F"),
        ("https://www.amazon.fr/gp/product/B0H8SVJL9F/ref=x", "B0H8SVJL9F"),
        ("https://www.amazon.fr/dp/b0h8svjl9f", "B0H8SVJL9F"),
    ],
)
def test_asin_forms(url, asin):
    supplier = {"name": "Amazon", "availability": "invitation", "url": url}
    p = Pokecop._parse_supplier("Pokemon", {"name": "S"}, {"name": "I"}, supplier)
    assert p.id == asin


def test_invitation_without_asin_is_skipped_loudly(caplog):
    supplier = {"name": "Amazon", "availability": "invitation", "url": "https://amzn.to/3xYz"}
    with caplog.at_level(logging.WARNING, logger="sites.pokecop"):
        assert Pokecop._parse_supplier("Pokemon", {"name": "S"}, {"name": "I"}, supplier) is None
    assert "without an ASIN" in caplog.text


def test_absence_marks_invitation_closed():
    # A closed invitation stops being yielded; the runner must read that as
    # OUT_OF_STOCK so a re-opening fires PREORDER_OPEN instead of nothing.
    assert Pokecop.absence_means_unavailable is True


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"not": "a list"},
        [{"data": 1}, {"elsewhere": 2}, []],
        [{"data": 1}, {"invitations": 2}, {"games": 3}, [4], {"game": 5, "series": 6}, "Pokemon", []],
    ],
)
def test_malformed_or_empty_payload_raises(payload):
    # With absence_means_unavailable, yielding nothing would mark every open
    # invitation closed — a broken payload must raise instead.
    with pytest.raises(PayloadFormatError):
        _fetch_products(payload)

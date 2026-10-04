import json
from pathlib import Path

import pytest

from scraper.models import Availability
from sites.uchotaku import Uchotaku, _is_reservation

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _parse():
    items = _load("uchotaku.json")
    kept = [i for i in items if not _is_reservation(i)]
    scraper = Uchotaku(http=None)
    return {p.id: p for p in scraper._parse_all(kept, _load("uchotaku_variations.json"))}


def test_counts_and_reservations_excluded():
    products = _parse()
    assert len(products) == 24  # 17 simple + 7 variations
    assert "6765" not in products  # variable parent not emitted
    private = {str(i["id"]) for i in _load("uchotaku.json") if i["is_password_protected"]}
    assert len(private) == 15
    assert not private & set(products)


def test_variation_expansion():
    products = _parse()
    assert all(str(i) in products for i in range(6766, 6773))
    p = products["6766"]
    assert p.name == "30 Ans – Precommande – Fr – ETB"
    assert p.price == "65,00 €"
    assert p.availability is Availability.COMING_SOON
    assert "Pokemon" in p.category
    assert "ETB" in p.url
    assert products["6772"].price == "15,00 €"


def test_availability_mapping():
    products = _parse()
    assert products["6370"].availability is Availability.PREORDER
    assert products["6370"].release == "12 juin 2026"
    assert products["6700"].availability is Availability.COMING_SOON
    assert products["6700"].price == "25,00 €"
    assert products["6700"].release == "28 août 2026"


def test_entities_unescaped_and_category_passed_through():
    products = _parse()
    assert all("&#" not in p.name for p in products.values())
    assert "–" in products["6700"].name
    assert any("Riftbound" in p.category for p in products.values())


def test_orphan_variation_ignored():
    simple = [i for i in _load("uchotaku.json") if i["type"] != "variable"]
    variations = _load("uchotaku_variations.json")
    ids = {str(v["id"]) for v in variations}
    out = Uchotaku(http=None)._parse_all(simple, variations)
    assert not any(p.id in ids for p in out)


def test_preorder_spellings_and_first_of_month_release():
    from sites.uchotaku import _availability, _release
    for name in ("Display – Pré-commande – FR", "Display Pre commande", "PRÉCOMMANDE"):
        assert _availability(name, True) is Availability.PREORDER
    assert _availability("Display – FR", False) is Availability.OUT_OF_STOCK
    assert _release({"short_description": "<p>Sortie prévue le 1er novembre 2026</p>"}) == (
        "1er novembre 2026"
    )
    assert _release({"short_description": "sortie prévue : 18 septembre 2026"}) == (
        "18 septembre 2026"
    )


def _fetch_with(pages):
    """Run the real fetch() over scripted answers; return (products, urls)."""
    urls = []
    answers = list(pages)
    scraper = Uchotaku(http=None)

    def fake_get(url, **kwargs):
        urls.append(url)
        return answers.pop(0)

    scraper.get = fake_get
    return list(scraper.fetch()), urls


def test_fetch_wires_filter_and_variation_call():
    listing = (FIXTURES / "uchotaku.json").read_text(encoding="utf-8")
    variations = (FIXTURES / "uchotaku_variations.json").read_text(encoding="utf-8")
    products, urls = _fetch_with([listing, variations])
    assert len(products) == 24
    assert len(urls) == 2 and "type=variation" in urls[1]
    assert all("orderby=id" in u for u in urls)


def test_fetch_skips_variation_call_without_variable_item():
    simple = [i for i in _load("uchotaku.json") if i["type"] != "variable"]
    products, urls = _fetch_with([json.dumps(simple)])
    assert len(urls) == 1
    assert len(products) == 17


def test_empty_variation_answer_fails_loudly():
    listing = (FIXTURES / "uchotaku.json").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        _fetch_with([listing, "[]"])

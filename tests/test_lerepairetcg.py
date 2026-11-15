import copy
import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.lerepairetcg import LeRepaireTCG, _language, _release

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ITEMS = json.loads((FIXTURES / "lerepairetcg.json").read_text(encoding="utf-8"))


def _scraper(items=ITEMS) -> LeRepaireTCG:
    def fake_get(url: str) -> str:
        assert "index.php?rest_route=" in url and "&per_page=100" in url
        return json.dumps(items if "&page=1&" in url + "&" else [])

    s = LeRepaireTCG(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s


def _by_id(items=ITEMS) -> dict:
    return {p.id: p for p in _scraper(items).fetch()}


def test_counts_and_singles_dropped():
    products = list(_scraper().fetch())
    assert len(products) == len({p.id for p in products})
    singles = [
        i for i in ITEMS if any(c["slug"] == "cartes-a-lunite" for c in i["categories"])
    ]
    assert len(products) == len(ITEMS) - len(singles) == 99
    tracked = [
        p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 83


def test_fields():
    p = _by_id()["5817"]
    assert p.name == "Case Blisters Les Nouveaux Empereurs OP09"
    assert p.url == "https://lerepairetcg.com/?product=case-blisters-les-nouveaux-empereurs-op09"
    assert p.price == "399,99 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.language == "fr"
    assert "One Piece" in p.category


def test_in_stock_and_name_whitespace():
    p = _by_id()["4829"]
    assert p.name == "Tripack Origine Perdue EB11"
    assert p.availability == Availability.IN_STOCK
    assert p.image_url


def test_release_parsing():
    assert _by_id()["5894"].release == "8 mai 2026"
    assert _release("<li><strong>Date de sortie</strong> : 8 mai 2026</li>") == "8 mai 2026"
    assert _release("<p>Date de sortie : 10 octobre 20250</p>") is None
    assert _release("<p>rien</p>") is None


def test_future_release_grades_preorder_and_coming_soon():
    items = copy.deepcopy(ITEMS)
    chosen = {}
    for i in items:
        want = "in" if i["is_in_stock"] else "out"
        if want not in chosen and not any(
            c["slug"] == "cartes-a-lunite" for c in i["categories"]
        ):
            chosen[want] = i
            i["description"] = "<p>Date de sortie : 1 janvier 2099</p>"
    got = _by_id(items)
    assert got[str(chosen["in"]["id"])].availability == Availability.PREORDER
    assert got[str(chosen["out"]["id"])].availability == Availability.COMING_SOON
    assert got[str(chosen["in"]["id"])].release == "1 janvier 2099"


def test_language():
    assert _language("Display One Piece OP13 JP", set()) == "jp"
    assert _language("Display Foo", {"produits-chinois"}) == "cn"
    assert _language("Display Foo", {"produits-op-japonais"}) == "jp"
    assert _language("Display Foo", {"pokemon"}) is None


def test_backorder_alone_is_not_a_preorder():
    from sites.lerepairetcg import _availability
    item = {"is_in_stock": True, "is_on_backorder": True}
    assert _availability(item, None) == Availability.IN_STOCK


def test_disagreeing_import_slugs_give_no_language():
    from sites.lerepairetcg import _language
    assert _language("Display X", {"produits-chinois", "produits-japonais-pokemon"}) is None
    assert _language("Display X", {"produits-chinois"}) == "cn"

import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.allofgeek import Allofgeek, _release

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ITEMS = json.loads((FIXTURES / "allofgeek.json").read_text(encoding="utf-8"))
TRACKED = 12


def _scraper() -> Allofgeek:
    def fake_get(url: str) -> str:
        assert "per_page=100" in url and "short_description" in url
        return json.dumps(ITEMS if "&page=1" in url else [])

    s = Allofgeek(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s


def _by_id() -> dict:
    return {p.id: p for p in _scraper().fetch()}


def test_scoped_out_classes():
    ids = set(_by_id())
    # jeux, accessoires, live, pca, and the insurance product
    for gone in ("8049", "8614", "7557", "7200", "7101", "1705"):
        assert gone not in ids


def test_tracked_count():
    tracked = [
        p
        for p in _scraper().fetch()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == TRACKED
    assert {"9774", "9771", "9767"} <= {p.id for p in tracked}


def test_preorders_coming_soon_with_release_and_game():
    products = _by_id()
    for pid in ("9774", "9771", "9767"):
        p = products[pid]
        assert p.availability is Availability.COMING_SOON
        assert "Pokémon" in p.category and "precommandes" in p.category
        assert p.name.startswith("Précommande")
    p = products["9767"]
    assert p.price == "219,90 €"
    assert p.release == "06/11/2026"
    assert p.url.endswith("me06-regne-delta-display-x36-fr")


def test_released_preorder_reads_in_stock():
    p = _by_id()["9225"]
    assert p.availability is Availability.IN_STOCK
    assert "Pokémon" in p.category


def test_one_piece_out_of_stock():
    p = _by_id()["8278"]
    assert "One Piece" in p.category
    assert p.availability is Availability.OUT_OF_STOCK


def test_language():
    products = _by_id()
    assert products["9826"].language == "cn"
    assert products["9767"].language == "fr"


def test_unique_ids():
    products = list(_scraper().fetch())
    assert len(products) == len({p.id for p in products})


def test_release_parsing():
    assert _release("<p>Date de sortie: <strong>06/11/2026</strong></p>") == "06/11/2026"
    assert _release("<p>rien</p>") is None



def _item(name, slugs=("precommandes",), in_stock=False, backorder=False, pid=1):
    return {
        "id": pid, "name": name, "permalink": f"https://www.allofgeek.store/p/{pid}/",
        "is_in_stock": in_stock, "is_on_backorder": backorder,
        "prices": {"price": "19990", "currency_code": "EUR", "currency_minor_unit": 2},
        "images": [], "categories": [{"id": i, "name": s, "slug": s} for i, s in enumerate(slugs)],
        "short_description": "",
    }


def _parse(item):
    return Allofgeek(http=None)._parse_item(item)


def test_open_preorder_is_preorder_and_backorder_counts():
    assert _parse(_item("Précommande – Display ME07 – FR", in_stock=True)).availability == (
        Availability.PREORDER
    )
    p = _parse(_item("Display ME03 – FR", slugs=("pokemon",), in_stock=True, backorder=True))
    assert p.availability == Availability.PREORDER


def test_preorder_prefix_spellings():
    for name in ("Precommande – Display ME07 – FR", "Pré-commande – Display ME07 – FR"):
        assert _parse(_item(name, slugs=("pokemon",))).availability == Availability.COMING_SOON


def test_game_words_beat_ambiguous_eb_and_preorders_default_to_pokemon():
    p = _parse(_item("Précommande – Pokémon – Display EB12.5 Zénith Suprême – FR"))
    assert p.category.startswith("Pokémon")
    assert "One Piece" in _parse(_item("Précommande – Starter Deck ST-21 – FR")).category
    assert "One Piece" in _parse(_item("Précommande – Display One Piece EB-03 – FR")).category
    p = _parse(_item("Précommande – Coffret Dresseur d'Élite – Flammes Obsidiennes – FR"))
    assert p.category.startswith("Pokémon")
    p = _parse(_item("Précommande – Disney Lorcana Display – FR"))
    assert not p.category.startswith(("Pokémon", "One Piece"))


def test_game_category_survives_a_scope_out_cotag():
    assert _parse(_item("Display ME05 – FR", slugs=("pokemon", "live"))) is not None
    assert _parse(_item("Boxbreak spot", slugs=("live",))) is None
    assert _parse(_item("ASSURANCE colis", slugs=("pokemon",))) is None


# --- shop on pause (2026-12-19): Store API 404 + homepage 503 notice ---------

import pytest
import requests
from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

from scraper.base import SiteClosed

_PAUSE_PAGE = (
    "<html><head><title>On prépare les nouveautés ! · All of Geek</title></head>"
    "<body><h1>Boutique en pause</h1><p>On prépare les nouveautés !</p></body></html>"
)


class _Resp:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


def _shut_scraper(home, api_status=404):
    """API fails with ``api_status``; the homepage does whatever ``home`` says."""
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        if "/wp-json/" in url:
            raise requests.HTTPError(f"{api_status}", response=_Resp(api_status))
        if isinstance(home, BaseException):
            raise home
        return home

    s = Allofgeek(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s, calls


def test_pause_page_is_site_closed_with_one_probe():
    s, calls = _shut_scraper(CurlHTTPError("503", response=_Resp(503, _PAUSE_PAGE)))
    with pytest.raises(SiteClosed):
        list(s.fetch())
    home = [c for c in calls if "/wp-json/" not in c[0]]
    assert home == [("https://www.allofgeek.store/", {"impersonate": "chrome"})]


@pytest.mark.parametrize(
    "home",
    [
        "<html>new shop</html>",  # 200: the shop is up, the API is gone → broken
        CurlHTTPError("503", response=_Resp(503, "<h1>Service Unavailable</h1>")),
        OSError("connection reset"),  # no response at all
    ],
)
def test_api_404_without_the_pause_page_still_fails(home):
    s, _ = _shut_scraper(home)
    with pytest.raises(requests.HTTPError):
        list(s.fetch())


def test_other_api_errors_never_probe_the_homepage():
    s, calls = _shut_scraper(
        CurlHTTPError("503", response=_Resp(503, _PAUSE_PAGE)), api_status=500
    )
    with pytest.raises(requests.HTTPError):
        list(s.fetch())
    assert all("/wp-json/" in c[0] for c in calls)

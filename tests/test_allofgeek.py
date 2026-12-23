import json
from pathlib import Path

import pytest
from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

import config
from scraper.base import SiteClosed
from scraper.filters import is_target
from scraper.models import Availability
from sites.allofgeek import Allofgeek

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "allofgeek.html"
PAGE = FIXTURE.read_bytes().decode("utf-8")


def _scraper(page=PAGE, calls=None) -> Allofgeek:
    """A scraper whose one request returns ``page`` (or raises it)."""

    def fake_get(url, **kwargs):
        if calls is not None:
            calls.append(url)
        if isinstance(page, BaseException):
            raise page
        return page

    s = Allofgeek(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s


def _by_id() -> dict:
    return {p.id: p for p in _scraper().fetch()}


def test_one_request_and_full_catalogue():
    calls = []
    products = list(_scraper(calls=calls).fetch())
    assert calls == ["https://www.allofgeek.store/"]
    # 44 items minus the two Switch games filed under "Pokémon".
    assert len(products) == 42
    assert len({p.id for p in products}) == 42
    assert not {"8049", "8046"} & {p.id for p in products}


def test_tracked():
    tracked = {
        p.id: (p.availability, p.price)
        for p in _scraper().fetch()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    }
    pre, stock = Availability.PREORDER, Availability.IN_STOCK
    assert tracked == {
        "9910": (pre, "18,90 €"),
        "9909": (pre, "39,90 €"),
        "9908": (pre, "6,00 €"),
        "9907": (pre, "200,00 €"),
        "9826": (stock, "9,00 €"),
        "9225": (stock, "215,00 €"),
        "9009": (stock, "199,90 €"),
        "8740": (stock, "35,90 €"),
    }


def test_fields():
    products = _by_id()
    p = products["9907"]
    assert p.name.endswith("ME07 Poings Fluides (Display x36) - FR")
    assert p.url == "https://www.allofgeek.store/#produit-9907"
    assert p.image_url.startswith("https://www.allofgeek.store/?image=")
    assert p.category == "Pokémon"
    assert p.release == "06/02/2027"
    assert p.language == "fr"
    assert products["9909"].release is None
    assert products["9826"].language == "cn"
    assert products["9282"].availability is Availability.OUT_OF_STOCK


def _item(**over) -> dict:
    item = {"i": 1, "name": "Display ME07 - FR", "cat": "Pokémon", "price": 19990,
            "pre": False, "stock": True, "img": "", "desc": ""}
    return {**item, **over}


def _page(data) -> str:
    return f"<script>const data={json.dumps(data)};</script>"


def _one(**over):
    return next(iter(_scraper(_page([_item(**over)])).fetch()))


def test_preorder_states():
    assert _one(pre=True, stock=False).availability is Availability.COMING_SOON
    assert _one(pre=True).availability is Availability.PREORDER
    p = _one(name="Pré-commande - Display - FR", stock=False)
    assert p.availability is Availability.COMING_SOON


def test_release_with_colon_and_missing_price():
    p = _one(desc="Date de sortie: 06/11/2026", price=None)
    assert p.release == "06/11/2026"
    assert p.price is None


def test_accessories_scoped_out():
    assert list(_scraper(_page([_item(cat="Accessoires")])).fetch()) == []


@pytest.mark.parametrize(
    "page",
    [
        "<html>new shop</html>",
        "<script>const data={};</script>",
        "<script>const data=[{\"i\":1,</script>",
        _page([_item(), {"name": "no id"}]),
        _page([_item(i=None)]),
        _page(["x"]),
    ],
)
def test_bad_payload_raises_before_yielding(page):
    with pytest.raises(ValueError):
        next(iter(_scraper(page).fetch()))


# --- shop on pause -----------------------------------------------------------


class _Resp:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def test_pause_page_is_site_closed():
    error = CurlHTTPError("503", response=_Resp(503, "<h1>Boutique en pause</h1>"))
    with pytest.raises(SiteClosed):
        list(_scraper(error).fetch())


def test_pause_page_served_with_200_is_site_closed():
    with pytest.raises(SiteClosed):
        list(_scraper("<html><h1>Boutique en pause</h1></html>").fetch())


def test_page_without_catalogue_or_pause_notice_fails():
    with pytest.raises(ValueError):
        list(_scraper("<html><h1>Bienvenue</h1></html>").fetch())


@pytest.mark.parametrize(
    "response",
    [
        _Resp(503, "<h1>Service Unavailable</h1>"),
        _Resp(500, "<h1>Boutique en pause</h1>"),
        None,
    ],
)
def test_other_http_errors_still_fail(response):
    error = CurlHTTPError("error", response=response)
    with pytest.raises(CurlHTTPError):
        list(_scraper(error).fetch())

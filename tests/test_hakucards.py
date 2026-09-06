import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

import config
from scraper.base import SiteClosed
from scraper.filters import is_target
from scraper.models import Availability
from sites.hakucards import Hakucards

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "hakucards.json"


def _parse_fixture():
    scraper = Hakucards(http=None)  # _parse_product doesn't touch the network
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [
        p
        for raw in data["products"]
        if (p := scraper._parse_product(raw)) is not None
    ]


def test_parses_all_products():
    products = _parse_fixture()
    assert len(products) == 10


def test_tracked_count_via_is_target():
    products = _parse_fixture()
    tracked = [
        p
        for p in products
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 10


def test_preorder_titled_products_are_coming_soon_not_preorder():
    products = _parse_fixture()
    preorder_titled = [p for p in products if "précommande" in p.name.lower()]
    assert len(preorder_titled) == 8
    assert all(p.availability == Availability.COMING_SOON for p in preorder_titled)
    assert not any(p.availability == Availability.PREORDER for p in preorder_titled)


def test_non_preorder_products_are_out_of_stock():
    products = _parse_fixture()
    non_preorder = [p for p in products if "précommande" not in p.name.lower()]
    assert len(non_preorder) == 2
    assert all(p.availability == Availability.OUT_OF_STOCK for p in non_preorder)


def test_both_game_categories_present():
    categories = {p.category for p in _parse_fixture()}
    assert "Pokémon" in categories
    assert "One Piece" in categories


def test_prices_parse_to_real_values():
    products = _parse_fixture()
    priced = [p for p in products if p.price is not None]
    assert priced  # not all None
    assert all(p.price.endswith("€") for p in priced)


def test_absence_does_not_mean_unavailable():
    """This shop lists its sold-out items, so absence is a fetch gap.

    Every product in the fixture carries `available: false` and is still in the
    feed, so the variant flag already is the sell-out signal and OUT_OF_STOCK
    fires from it. Turning the flag on would make any catalogue shrink — the
    owner tidying a shipped pre-order, an unpublish-to-edit — a mass stockout
    for no gain. Same call as sites/ironshop.py.
    """
    assert Hakucards.absence_means_unavailable is False


def test_specific_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "15800187978076")
    assert p.name == "Pokémon TCG - ETB 30 Ans (Précommande)"
    assert p.url == "https://hakucards.fr/products/pokemon-tcg-etb-30-ans-precommande"
    assert p.price == "75.00 €"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon"


class _FakeHttp:
    """Stand-in for HttpClient whose get_text raises a canned HTTP error."""

    def __init__(self, exc: Exception):
        self._exc = exc

    def get_text(self, url, **kwargs):
        raise self._exc

    def get_json(self, url, **kwargs):
        raise self._exc


def test_401_raises_site_closed():
    """The password-gate closed state must raise SiteClosed, not yield nothing."""
    response = SimpleNamespace(status_code=401)
    exc = CurlHTTPError("401 Client Error", response=response)
    scraper = Hakucards(http=_FakeHttp(exc))
    with pytest.raises(SiteClosed):
        list(scraper.fetch())


def test_non_401_http_error_propagates():
    """A genuine failure (e.g. 500) must NOT be swallowed as a closed store."""
    response = SimpleNamespace(status_code=500)
    exc = CurlHTTPError("500 Server Error", response=response)
    scraper = Hakucards(http=_FakeHttp(exc))
    with pytest.raises(CurlHTTPError):
        list(scraper.fetch())


class _StaticHttp:
    """Answers every request with one canned JSON body."""

    def __init__(self, body: str):
        self._body = body

    def get_text(self, url, **kwargs):
        return self._body

    def get_json(self, url, **kwargs):
        import json

        return json.loads(self._body)


def test_empty_catalogue_raises_site_closed():
    """A 200 carrying zero products is the same fact as a closed shop.

    Reachable in three ways (the owner unpublishing everything while restocking,
    an edge/CDN cache answering 200 with an empty array, a password-gate variant
    answering 200 rather than 401). Left unguarded it slips past both the 401
    branch and ``strict=True``, and the run would report a catalogue the shop
    never served: a green "0 vus / 0 suivis" board entry indistinguishable from
    a scraper that silently stopped finding products.
    """
    scraper = Hakucards(http=_StaticHttp('{"products": []}'))
    with pytest.raises(SiteClosed):
        list(scraper.fetch())


def test_curl_cffi_is_not_imported_at_module_scope():
    """A missing optional dep must break this site, never the whole fleet.

    ``registry.discover()`` imports every module in ``sites/`` with no
    per-module error isolation, so a module-scope curl_cffi import would raise
    ImportError out of ``get_enabled()`` and kill every site (and
    ``run.py --list``) on a box without the library — defeating the deliberate
    lazy import and ``ImpersonateUnavailable`` isolation in ``scraper/http.py``.
    """
    import ast
    import inspect

    import sites.hakucards as module

    tree = ast.parse(inspect.getsource(module))
    top_level = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            top_level.append(node.module or "")
    offenders = [m for m in top_level if "curl_cffi" in m]
    assert not offenders, (
        f"{offenders} imported at module scope; import curl_cffi inside fetch() "
        f"so a missing optional dependency cannot break registry.discover()"
    )

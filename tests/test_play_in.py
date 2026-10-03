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

import contextlib
from pathlib import Path

import pytest

from scraper import render
from scraper.models import Availability, Game, Product
from scraper.render import RenderBlocked, RenderUnavailable, is_challenge_page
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


# --- failure reporting (2026-10-03) ----------------------------------------
# Since 2026-09-30 play-in serves Cloudflare's interactive Turnstile instead of
# the catalogue. The scraper used to warn, retry 3× per game and yield nothing,
# which the runner read as a green "fetched 0". These pin the replacement:
# detect the challenge, stop spending navigations on it, and fail loudly.

CHALLENGE = Path(__file__).resolve().parent.parent / "fixtures" / "play-in_challenge.html"
POKEMON_URL, ONE_PIECE_URL = PlayIn._catalogue_urls


def test_the_saved_turnstile_page_is_recognised_as_a_challenge():
    # logs/play-in-fail-pokemon.html from the cron box, 2026-09-30 onwards.
    assert is_challenge_page(CHALLENGE.read_text(encoding="utf-8"))


def test_an_ordinary_page_is_not_a_challenge():
    assert not is_challenge_page(FIXTURE.read_bytes().decode("utf-8", "replace"))
    assert not is_challenge_page(
        '<html><script src="https://static.cloudflareinsights.com/beacon.min.js">'
        "</script></html>"
    )
    assert not is_challenge_page("")
    assert not is_challenge_page(None)


class _FakePage:
    url = "https://www.play-in.com/fr/gamme/3/pokemon/catalogue"

    def __init__(self, html):
        self._html = html

    def on(self, *_):
        pass

    def goto(self, *_, **__):
        pass

    def wait_for_timeout(self, *_):
        pass

    def content(self):
        return self._html

    def title(self):
        return "Un instant…"

    def close(self):
        pass


class _FakeContext:
    def __init__(self, html):
        self._html = html

    def new_page(self):
        return _FakePage(self._html)


def _capture(html):
    session = render.Session(_FakeContext(html), "ua")
    return session.capture(
        POKEMON_URL, keep=lambda *a: False, until=lambda caps: False, timeout_ms=0
    )


def test_capture_raises_render_blocked_on_a_challenge():
    with pytest.raises(RenderBlocked):
        _capture(CHALLENGE.read_text(encoding="utf-8"))


def test_capture_times_out_quietly_on_an_ordinary_page():
    """Slow hydration (the ~5% case) is still an empty capture, not a block."""
    assert _capture("<html><body>…</body></html>") == []


class _FakeBrowser:
    @contextlib.contextmanager
    def session(self):
        yield object()


def _scraper(monkeypatch, behaviour):
    """A PlayIn whose per-game fetch is ``behaviour[url]`` (list or exception)."""
    calls: list[str] = []

    def fake_fetch_game(self, session, url):
        calls.append(url)
        outcome = behaviour[url]
        if isinstance(outcome, Exception):
            raise outcome
        return iter(outcome)

    monkeypatch.setattr(PlayIn, "_fetch_game", fake_fetch_game)
    return PlayIn(http=None), calls


def _one(pid):
    return Product(id=pid, name=f"Booster Pokémon {pid}", url=f"{BASE_URL}/{pid}")


def test_a_challenge_on_every_game_fails_the_site_and_is_not_retried(monkeypatch):
    blocked = RenderBlocked("Cloudflare challenge")
    scraper, calls = _scraper(
        monkeypatch, {POKEMON_URL: blocked, ONE_PIECE_URL: blocked}
    )

    with pytest.raises(RuntimeError, match="challenge Cloudflare"):
        list(scraper._fetch_all(_FakeBrowser()))
    # One navigation per game, not _MAX_ATTEMPTS of them.
    assert calls == [POKEMON_URL, ONE_PIECE_URL]


def test_a_challenge_on_one_game_still_yields_the_other(monkeypatch):
    scraper, _ = _scraper(
        monkeypatch,
        {POKEMON_URL: [_one("1")], ONE_PIECE_URL: RenderBlocked("challenge")},
    )

    assert [p.id for p in scraper._fetch_all(_FakeBrowser())] == ["1"]


def test_no_capture_at_all_fails_the_site(monkeypatch):
    """Not a challenge, but nothing on any game: fail rather than read green."""
    scraper, calls = _scraper(monkeypatch, {POKEMON_URL: [], ONE_PIECE_URL: []})

    with pytest.raises(RuntimeError, match="aucun catalogue"):
        list(scraper._fetch_all(_FakeBrowser()))
    assert len(calls) == 6  # the flaky-load retries are kept for this case


def test_missing_browser_still_degrades_to_a_warning(monkeypatch):
    """RenderUnavailable keeps its documented behaviour at the plugin level.

    (Once the site has state, the runner's empty-catalogue guard turns that
    empty yield into a failure — see test_runner.py.)
    """

    @contextlib.contextmanager
    def no_browser(**_):
        raise RenderUnavailable("Playwright is not installed")
        yield  # pragma: no cover

    monkeypatch.setattr("sites.play_in.browser_session", no_browser)
    assert list(PlayIn(http=None).fetch()) == []

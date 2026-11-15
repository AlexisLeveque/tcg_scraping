import json
from collections import Counter
from pathlib import Path

import pytest

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.ecardstore import EcardStore, _game_label, _language

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _scraper(html: str | None = None) -> EcardStore:
    items = json.loads((FIXTURES / "ecardstore.json").read_text(encoding="utf-8"))
    page = (
        html
        if html is not None
        else (FIXTURES / "ecardstore.html").read_text(encoding="utf-8")
    )

    def fake_get(url: str) -> str:
        if "/precommandes/" in url:
            return page
        # Serve the 387 products as pages of 100, the way the API does.
        n = int(url.split("&page=")[1].split("&")[0])
        return json.dumps(items[(n - 1) * 100 : n * 100])

    s = EcardStore(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    return s


def _by_id() -> dict:
    return {p.id: p for p in _scraper().fetch()}


def test_counts_and_unique_ids():
    products = list(_scraper().fetch())
    assert len(products) == len({p.id for p in products})
    # Other games are yielded too (the core decides what is tracked); the
    # tracked sealed Pokémon / One Piece set is ~216 of them.
    tracked = [p for p in products if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert 200 <= len(tracked) <= 230


def test_open_preorder():
    p = _by_id()["19969"]
    assert p.availability == Availability.PREORDER
    assert p.release == "Sortie le 20 novembre 2026"
    assert p.price == "209,90 €"
    assert p.url.startswith("https://ecardstore.fr/product/")
    assert p.language == "fr"
    assert "One Piece" in p.category


def test_sold_out_preorder_is_coming_soon():
    p = _by_id()["18869"]
    assert p.availability == Availability.COMING_SOON
    assert p.release == "Sortie le 27 novembre 2026"


def test_backorder_is_preorder_without_release():
    p = _by_id()["18400"]
    assert p.availability == Availability.PREORDER
    assert p.release is None
    assert p.language == "jp"


def test_stale_precommande_category_is_not_a_tell():
    assert _by_id()["3704"].availability == Availability.OUT_OF_STOCK


def test_game_label_added_when_name_lacks_it():
    p = _by_id()["16817"]
    assert "Pokémon" in p.category
    assert p.availability == Availability.IN_STOCK


def test_singles_dropped():
    ids = _by_id()
    assert "4045" not in ids and "14937" not in ids


def test_language_us_and_untagged():
    ids = _by_id()
    assert ids["19974"].language == "en"
    assert ids["4543"].language is None


def test_en_francais_is_not_english():
    assert _language("Coffret ETB en français", set()) == "fr"
    assert _language("Coffret ETB en stock", set()) is None
    assert _language("Display EN", set()) == "en"


def test_availability_distribution():
    c = Counter(p.availability for p in _scraper().fetch())
    assert c[Availability.COMING_SOON] >= 4
    assert c[Availability.PREORDER] >= 5


def test_non_preorder_page_raises():
    with pytest.raises(ValueError):
        list(_scraper("<html>Just a moment...</html>").fetch())


def test_empty_preorder_grid_is_fine():
    html = '<html><main class="ecard-preorder-page"></main></html>'
    products = {p.id: p for p in _scraper(html).fetch()}
    assert products["19969"].availability == Availability.IN_STOCK


def test_paginated_preorder_page_raises():
    html = (
        '<main class="ecard-preorder-page"><ul class="ecard-preorder-grid"></ul>'
        '<nav class="woocommerce-pagination">'
        '<a class="next" href="/precommandes/page/2/">2</a></nav></main>'
    )
    with pytest.raises(ValueError):
        list(_scraper(html).fetch())


def test_korean_masculine_word_is_korean():
    assert _language("DISPLAY SV8A Terastal Festival COREEN", set()) == "kr"
    assert _language("Display Eevee Heroes s6a Booster – Coréen", set()) == "kr"


def test_eb_slug_is_not_pokemon_and_one_piece_slugs_win():
    assert _game_label({"eb05-heroines-edition"}, "Display EB-05") is None
    assert _game_label({"display-one-piece-tcg"}, "Display EB-02 Anime 25th") == "One Piece"
    assert _game_label({"op16-the-time-of-battle"}, "Display OP-16") == "One Piece"


def test_pokemon_set_code_at_end_of_slug():
    assert _game_label({"regne-delta-me06"}, "ETB Règne Delta") == "Pokémon"


def test_game_not_duplicated_in_category():
    for p in _scraper().fetch():
        assert (p.category or "").lower().count("pokémon") <= 1, p.category

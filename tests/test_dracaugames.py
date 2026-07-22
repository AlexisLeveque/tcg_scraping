"""Offline tests for the DracauGames scraper.

Fixtures (fixtures/dracaugames_pokemon.json, fixtures/dracaugames_one_piece.json,
fixtures/dracaugames_precommande_sample.json) are curated subsets of the real,
larger live products.json responses. All tests parse them directly via
``_parse_product()`` — no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

from scraper.diff import diff_product
from scraper.events import EventType
from scraper.filters import is_target
from scraper.models import Availability
from scraper.shopify import PAGE_SIZE
from sites.dracaugames import DracauGames

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES / "dracaugames_pokemon.json"
ONE_PIECE_FIXTURE = FIXTURES / "dracaugames_one_piece.json"
PRECOMMANDE_FIXTURE = FIXTURES / "dracaugames_precommande_sample.json"


def _load_raw(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["products"]


def _parse_all(path: Path):
    scraper = DracauGames(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in _load_raw(path)
        if (p := scraper._parse_product(raw)) is not None
    ]


class _FakeHttp:
    """Serves the saved fixtures per collection handle, recording every URL.

    Lets fetch() — the collection list, the pagination stop condition, and the
    cross-collection dedup — be exercised offline. A page beyond the fixture's
    contents returns an empty product list, as the real API does.
    """

    def __init__(self, by_handle: dict[str, list[dict]]):
        self.by_handle = by_handle
        self.urls: list[str] = []

    def get_text(self, url: str, **kwargs) -> str:
        self.urls.append(url)
        handle = url.split("/collections/")[1].split("/")[0]
        page = int(url.split("page=")[1])
        products = self.by_handle.get(handle, [])
        # Fixtures are far smaller than PAGE_SIZE, so page 1 is always the last.
        return json.dumps({"products": products if page == 1 else []})


def _fetch_with_fixtures(by_handle: dict[str, list[dict]]):
    http = _FakeHttp(by_handle)
    scraper = DracauGames(http=http)
    return list(scraper.fetch()), http


def test_fetch_reads_both_collections_and_yields_their_products():
    products, http = _fetch_with_fixtures({
        "pokemon-2": _load_raw(POKEMON_FIXTURE),
        "jeux-de-cartes-one-piece": _load_raw(ONE_PIECE_FIXTURE),
    })
    assert len(products) == 30  # 6 Pokémon + 24 One Piece
    # Exactly one request per collection: each fixture page is short, which is
    # the stop condition — no wasted confirming request.
    assert len(http.urls) == 2
    assert [u.split("/collections/")[1].split("/")[0] for u in http.urls] == [
        "pokemon-2",
        "jeux-de-cartes-one-piece",
    ]
    assert all(f"limit={PAGE_SIZE}" in u for u in http.urls)


def test_fetch_deduplicates_a_cross_listed_product():
    """A product present in both collections must yield once, not twice."""
    shared = _load_raw(POKEMON_FIXTURE)[:1]
    products, _ = _fetch_with_fixtures({
        "pokemon-2": _load_raw(POKEMON_FIXTURE),
        "jeux-de-cartes-one-piece": shared + _load_raw(ONE_PIECE_FIXTURE),
    })
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids))
    assert len(ids) == 30


def test_fetch_survives_a_non_json_response():
    """A Cloudflare interstitial for one collection must not lose the other."""
    class BadHttp(_FakeHttp):
        def get_text(self, url: str, **kwargs) -> str:
            if "pokemon-2" in url:
                return "<html>error</html>"
            return super().get_text(url, **kwargs)

    scraper = DracauGames(http=BadHttp({
        "jeux-de-cartes-one-piece": _load_raw(ONE_PIECE_FIXTURE),
    }))
    assert len(list(scraper.fetch())) == 24


def test_parses_all_pokemon_products():
    """All 6 fixture products parse (id + variants present on every one);
    game filtering (Yu-Gi-Oh!/Accessoires noise) is the central filter's job,
    not the scraper's."""
    assert len(_parse_all(POKEMON_FIXTURE)) == 6


def test_parses_all_one_piece_products():
    assert len(_parse_all(ONE_PIECE_FIXTURE)) == 24


def test_in_stock_sealed_display():
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "15513330254164")
    assert p.name == (
        "Pokémon - Display de 36 Boosters ME05 - Méga-Évolution : Nuit Noire"
    )
    assert p.url == (
        "https://www.dracaugames.com/products/"
        "pokemon-display-de-36-boosters-me05-mega-evolution-nuit-noire"
    )
    assert p.price == "229.90 €"
    assert p.release == "17/07/2026"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"


def test_out_of_stock_already_released_display():
    """Already-released, sold-out item: available=false with no [PRÉCOMMANDE]
    marker must map to OUT_OF_STOCK, not COMING_SOON."""
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "12353167065428")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "299.90 €"


def test_multi_variant_etb_uses_variants_zero():
    """The ETB has a 'Comme Neuf'/'Endommagé' condition variant pair; the
    scraper must use variants[0] (the mint/default one) for price/availability."""
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "15394716189012")
    assert p.price == "74.90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.release == "22/05/2026"


def test_french_month_release_regex():
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "12132970299732")
    assert p.release == "5 Novembre 2020"


def test_yugioh_noise_item_is_dropped_by_central_filter():
    """Lives inside pokemon-2, but its name has no 'pokemon'/'one piece' text
    (category is 'Yu-Gi-Oh!') so the central filter must reject it."""
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "12132970299732")
    assert p.category == "Yu-Gi-Oh!"
    assert not is_target(p, ["one piece", "pokemon"], [])


def test_accessoire_noise_item_is_still_tracked_via_name():
    """category='Accessoires' but the name says 'Pokémon', so is_target must
    still pass (name+category match)."""
    p = next(p for p in _parse_all(POKEMON_FIXTURE) if p.id == "12439715709268")
    assert p.category == "Accessoires"
    assert p.availability == Availability.OUT_OF_STOCK
    assert is_target(p, ["one piece", "pokemon"], [])


def test_one_piece_display_out_of_stock():
    p = next(p for p in _parse_all(ONE_PIECE_FIXTURE) if p.id == "12331018486100")
    assert p.name == "One Piece - Display 24 Boosters OP-13 : Successeurs *FRANCAIS*"
    assert p.price == "399.90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_one_piece_in_stock_item():
    p = next(p for p in _parse_all(ONE_PIECE_FIXTURE) if p.id == "12483647734100")
    assert p.price == "99.90 €"
    assert p.availability == Availability.IN_STOCK


def test_precommande_open_maps_to_preorder():
    """[PRÉCOMMANDE DD/MM/YYYY] marker + available=true -> PREORDER (open,
    orderable now)."""
    p = next(p for p in _parse_all(PRECOMMANDE_FIXTURE) if p.id == "15548863447380")
    assert p.name == (
        "[PRÉCOMMANDE 24/07/2026] Disney Lorcana TCG - Display 24 Boosters "
        "Chapitre 13 : Invasion Épineuse"
    )
    assert p.price == "119.90 €"
    assert p.availability == Availability.PREORDER


def test_sold_out_precommande_maps_to_out_of_stock():
    """A pre-order whose quota is exhausted keeps its marker but goes
    available=false. It *was* orderable, so it is OUT_OF_STOCK, not
    COMING_SOON — that distinction decides whether the later restock reads as
    BACK_IN_STOCK or (wrongly) RELEASED. No live Pokémon/One Piece example
    exists at recon time (spec gotcha #1), hence the synthetic dict."""
    scraper = DracauGames(http=None)
    raw = {
        "id": 999,
        "title": "[PRÉCOMMANDE 01/01/2027] Pokémon - Display Test",
        "handle": "pokemon-display-test",
        "body_html": "<ul><li>Date de sortie : 01/01/2027</li></ul>",
        "product_type": "Pokémon",
        "variants": [{"available": False, "price": "89.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.release == "01/01/2027"


def test_sold_out_preorder_reopening_fires_preorder_open():
    """The reason the mapping above matters: OUT_OF_STOCK -> PREORDER must be
    the event the whole project exists to catch."""
    scraper = DracauGames(http=None)
    raw = {
        "id": 999,
        "title": "[PRÉCOMMANDE 01/01/2027] Pokémon - Display Test",
        "handle": "pokemon-display-test",
        "product_type": "Pokémon",
        "variants": [{"available": True, "price": "89.90"}],
        "images": [],
    }
    reopened = scraper._parse_product(raw)
    assert reopened.availability == Availability.PREORDER
    previous = {"availability": "out_of_stock", "price": reopened.price}
    events = diff_product(previous, reopened)
    assert [e.type for e in events] == [EventType.PREORDER_OPEN]


def test_release_falls_back_to_the_marker_date():
    """No 'Date de sortie :' in the body, but the title marker carries the
    date — the alert must still show it."""
    scraper = DracauGames(http=None)
    p = scraper._parse_product({
        "id": 42,
        "title": "[PRÉCOMMANDE 24/07/2026] Pokémon - Display Test",
        "handle": "pokemon-display-test",
        "body_html": "<p>Un display de 36 boosters.</p>",
        "variants": [{"available": True, "price": "89.90"}],
        "images": [],
    })
    assert p.release == "24/07/2026"


def test_bare_marker_leaves_release_unset():
    scraper = DracauGames(http=None)
    p = scraper._parse_product({
        "id": 43,
        "title": "[PRÉCOMMANDE] Pokémon - Display Test",
        "handle": "pokemon-display-test-2",
        "body_html": "<p>Aucune date.</p>",
        "variants": [{"available": True, "price": "89.90"}],
        "images": [],
    })
    assert p.release is None
    assert p.availability == Availability.PREORDER


def test_product_without_id_is_skipped():
    scraper = DracauGames(http=None)
    assert scraper._parse_product({"title": "No id", "variants": [{"available": True}]}) is None


def test_product_without_variants_is_skipped():
    scraper = DracauGames(http=None)
    assert scraper._parse_product(
        {"id": 1, "title": "No variants", "handle": "h", "variants": []}
    ) is None


def test_product_without_handle_is_skipped():
    """A missing/null handle would build a dead .../products/None link — skip
    it rather than alert with an unclickable URL."""
    scraper = DracauGames(http=None)
    for handle in (None, "", "missing"):
        raw = {"id": 1, "title": "T", "variants": [{"available": True, "price": "1.00"}]}
        if handle != "missing":
            raw["handle"] = handle
        assert scraper._parse_product(raw) is None


def test_zero_price_placeholder_is_treated_as_no_price():
    """Shopify's "0.00" is a truthy string but not a real price; passing it
    through as "0.00 €" would fire a spurious PRICE_APPEARED then a
    PRICE_CHANGED 'drop' when the real price lands."""
    scraper = DracauGames(http=None)
    p = scraper._parse_product({
        "id": 44,
        "title": "Pokémon - Display Test",
        "handle": "pokemon-display-test-3",
        "variants": [{"available": True, "price": "0.00"}],
        "images": [],
    })
    assert p.price is None


def test_no_image_yields_none_image_url():
    scraper = DracauGames(http=None)
    raw = {
        "id": 2,
        "title": "Pokémon - Test No Image",
        "handle": "pokemon-test-no-image",
        "variants": [{"available": True, "price": "1.00"}],
        "images": [],
    }
    p = scraper._parse_product(raw)
    assert p.image_url is None

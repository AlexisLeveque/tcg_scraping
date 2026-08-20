import json
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scraper.filters import is_target
from scraper.models import Availability, Game
from scraper.woocommerce import PAGE_SIZE
from sites.deuxnains import (
    LABEL_BY_GAME,
    LISTINGS,
    PREORDER_SLUG,
    DeuxNains,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
# One fixture per listing, in the same order as LISTINGS — each is the verbatim
# response for that category.
FIXTURE_FOR = {
    "pokemon": FIXTURES / "2nains_pokemon.json",
    "one-piece": FIXTURES / "2nains_one_piece.json",
    PREORDER_SLUG: FIXTURES / "2nains_pre_commandes.json",
}


def _load(slug: str) -> list[dict]:
    return json.loads(FIXTURE_FOR[slug].read_text(encoding="utf-8"))


def _scraper(pages: dict[str, list[dict]] | None = None) -> DeuxNains:
    """A scraper whose `get` serves `pages` — so `fetch` itself is tested.

    Defaults to the saved fixtures. The listing is taken from the request's own
    `?category=` parameter, and page 2 of anything is empty, which is how the
    real endpoint ends a listing.
    """
    if pages is None:
        pages = {slug: _load(slug) for slug in FIXTURE_FOR}

    def fake_get(url: str) -> str:
        query = parse_qs(urlparse(url).query)
        if int(query["page"][0]) > 1:
            return "[]"
        return json.dumps(pages[query["category"][0]])

    scraper = DeuxNains(http=None)  # fake_get replaces the only network call
    scraper.get = fake_get  # type: ignore[method-assign]
    return scraper


def _parse() -> list:
    """Every product `fetch` yields, over the three saved listings."""
    return list(_scraper().fetch())


def _by_id() -> dict:
    return {p.id: p for p in _parse()}


def test_fixture_parses_to_expected_counts():
    products = _parse()
    # 32 Pokémon + 23 One Piece. The 21 products of the pre-order listing are
    # all other games today (MTG, Lorcana, Riftbound…) and are dropped, so they
    # can never reach the runner's watchlist gate.
    assert len(products) == 55
    counts = Counter(p.game for p in products)
    assert counts[Game.POKEMON] == 32
    assert counts[Game.ONE_PIECE] == 23
    assert counts[Game.OTHER] == 0


def test_no_duplicate_ids():
    products = _parse()
    assert len({p.id for p in products}) == len(products)


def test_every_product_has_the_fields_alerts_need():
    for p in _parse():
        assert p.id and p.name and p.url
        assert p.image_url, p.name
        assert p.url.startswith("https://2nains.ch/")


def test_names_are_html_unescaped():
    for p in _parse():
        assert "&#" not in p.name and "&amp;" not in p.name, p.name
    # &#8211; -> en dash, &rsquo; -> curly apostrophe
    assert _by_id()["161242"].name == "Pokémon Coffret Dresseur d’Elite – Nuit Noire"


# --- prices ---------------------------------------------------------------

def test_prices_are_chf_with_a_decimal_point():
    """Swiss format, and the one `deals.parse_price` documents for CHF."""
    from scraper.deals import parse_price

    for p in _parse():
        if p.price is None:
            continue
        assert p.price.endswith(" CHF"), p.price
        assert "," not in p.price, p.price
        parsed = parse_price(p.price)
        assert parsed is not None, p.price
        assert parsed[1] == "CHF"

    assert _by_id()["161242"].price == "73.90 CHF"  # 7390 minor units
    assert _by_id()["121834"].price == "6.90 CHF"  # a sub-10 price keeps its cents


def test_zero_price_becomes_none():
    """Unpurchasable variable products report "0" — that is "no price yet"."""
    p = _by_id()["116533"]  # Pokémon Deck Combat-Ex, is_purchasable False
    assert p.price is None
    assert sum(1 for x in _parse() if x.price is None) == 5


# --- availability ---------------------------------------------------------

def test_in_stock_product_fields():
    p = _by_id()["161242"]
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon, Pokémon"
    assert p.availability == Availability.IN_STOCK
    assert p.release is None
    assert p.language is None  # left to filters.is_french (title tags FR/EN)
    assert p.url == "https://2nains.ch/shop/pokemon-nuit-noire-mega-evolution-etb/"


def test_out_of_stock_products():
    """Sold-out items stay in the catalogue, so absence_means_unavailable is off."""
    assert DeuxNains.absence_means_unavailable is False
    oos = [p for p in _parse() if p.availability is Availability.OUT_OF_STOCK]
    assert len(oos) == 16  # 9 Pokémon + 7 One Piece
    assert _by_id()["96019"].availability is Availability.OUT_OF_STOCK


def test_the_preorder_term_is_the_preorder_signal():
    """These carry is_in_stock True / is_on_backorder False, like any product.

    No tracked-game product is on pre-order today, so this is asserted on the
    raw fixture rather than on a parsed product.
    """
    scraper = DeuxNains(http=None)
    raw = next(r for r in _load(PREORDER_SLUG) if r["id"] == 161245)
    assert raw["is_in_stock"] and not raw["is_on_backorder"]
    # Attributed to a game so it survives the drop, the term still rules.
    raw = {**raw, "categories": raw["categories"] + [{"name": "Pokémon", "slug": "pokemon"}]}
    p = scraper._parse_item(raw, PREORDER_SLUG)
    assert p.availability is Availability.PREORDER
    assert "pré-commandes" in p.category.lower()


def test_a_sold_out_preorder_is_not_advertised_as_orderable():
    """Stock is checked before the term, or NOTIFY_ONLY_ORDERABLE is defeated."""
    scraper = DeuxNains(http=None)
    raw = next(r for r in _load(PREORDER_SLUG) if r["id"] == 158219)
    assert not raw["is_in_stock"]
    raw = {**raw, "categories": raw["categories"] + [{"name": "Pokémon", "slug": "pokemon"}]}
    assert scraper._parse_item(raw, PREORDER_SLUG).availability is (
        Availability.OUT_OF_STOCK
    )


def test_backorder_still_maps_to_preorder():
    """The generic WooCommerce pre-order shape, if the shop ever switches."""
    scraper = DeuxNains(http=None)
    raw = {
        "id": 1,
        "name": "Pokémon – Display – ME06",
        "permalink": "https://2nains.ch/shop/x/",
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "prices": {"price": "17900", "currency_minor_unit": 2},
        "is_in_stock": True,
        "is_on_backorder": True,
    }
    assert scraper._parse_item(raw, "pokemon").availability is Availability.PREORDER


# --- game attribution -----------------------------------------------------

def test_game_comes_from_the_game_listing():
    """The game is a property of the request, never guessed from the product."""
    scraper = DeuxNains(http=None)
    raw = {
        "id": 2,
        "name": "Coffret premium — édition limitée",  # names no game
        "permalink": "https://2nains.ch/shop/y/",
        "categories": [{"name": "Coffrets", "slug": "coffrets"}],
        "prices": {"price": "5999", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    assert scraper._parse_item(raw, "pokemon").game == Game.POKEMON


def test_preorder_listing_reads_the_game_off_the_product():
    scraper = DeuxNains(http=None)
    raw = {
        "id": 3,
        "name": "Précommande — Coffret",
        "permalink": "https://2nains.ch/shop/z/",
        "categories": [
            {"name": "One Piece", "slug": "one-piece"},
            {"name": "Pré-commandes", "slug": PREORDER_SLUG},
        ],
        "prices": {"price": "2400", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    p = scraper._parse_item(raw, PREORDER_SLUG)
    assert p.game == Game.ONE_PIECE
    assert p.category.startswith("One Piece, ")
    assert p.availability is Availability.PREORDER


def test_preorder_listing_falls_back_to_the_name():
    """A tracked game named only in the title is still attributed, not dropped."""
    scraper = DeuxNains(http=None)
    raw = {
        "id": 4,
        "name": "Pokémon – Coffret Dresseur d’Elite – ME06",
        "permalink": "https://2nains.ch/shop/w/",
        "categories": [{"name": "Pré-commandes", "slug": PREORDER_SLUG}],
        "prices": {"price": "7390", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    p = scraper._parse_item(raw, PREORDER_SLUG)
    assert p.game is Game.POKEMON
    assert p.category.startswith("Pokémon, ")


def test_preorder_listing_drops_an_untracked_game():
    """Or a gameless watchlist rule ("display") would track MTG pre-orders.

    The runner keeps a product on `is_target(...) or matched_watchlist(...)`,
    and a watchlist rule that omits its game matches on name alone — so these
    cannot be left for the keyword gate to drop.
    """
    scraper = DeuxNains(http=None)
    raw = {
        "id": 5,
        "name": "Mtg Display de 30 Boosters EN – Reality Fracture",
        "permalink": "https://2nains.ch/shop/w/",
        "categories": [
            {"name": "Magic the Gathering", "slug": "magic_the_gathering"},
            {"name": "Pré-Commandes", "slug": PREORDER_SLUG},
        ],
        "prices": {"price": "13000", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    assert scraper._parse_item(raw, PREORDER_SLUG) is None


def test_a_gameless_watchlist_rule_cannot_reach_another_games_preorder():
    """The live fixture's 21 MTG/Lorcana/Riftbound pre-orders, end to end.

    `matched_watchlist` is the runner's *other* tracking gate and ignores the
    game when the rule omits it, so this holds only because they were dropped.
    """
    from scraper.watchlist import WatchRule, matched_watchlist

    rules = [WatchRule(keyword="display")]  # gameless, the bare-keyword shape
    for p in _parse():
        if matched_watchlist(p, rules):
            assert p.game in (Game.POKEMON, Game.ONE_PIECE), p.name


def test_fetch_yields_a_product_in_two_listings_once_and_attributed():
    """A tracked game's pre-order is returned by both listings.

    Driven through the real `fetch()`. Note this does *not* discriminate
    first-wins from last-wins: `_parse_item` attributes the pre-order-listing
    copy from the product's own game term, so both copies are identical — see
    the module docstring on why the ordering is kept anyway.
    """
    raw = {
        "id": 6,
        "name": "Coffret Dresseur d’Elite — ME06",  # no game in the title
        "permalink": "https://2nains.ch/shop/v/",
        "categories": [
            {"name": "Pokémon", "slug": "pokemon"},
            {"name": "Pré-commandes", "slug": PREORDER_SLUG},
        ],
        "prices": {"price": "7390", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    # An empty *game* listing raises, so One Piece keeps its real fixture.
    pages = {
        "pokemon": [raw],
        "one-piece": _load("one-piece"),
        PREORDER_SLUG: [raw],
    }
    products = [p for p in _scraper(pages).fetch() if p.id == "6"]
    assert len(products) == 1  # yielded once, not twice
    assert products[0].game == Game.POKEMON
    assert products[0].availability is Availability.PREORDER  # the term applies


def test_fetch_yields_each_product_once():
    """The real fetch over the real fixtures — not the test's own dedup."""
    products = _parse()
    assert len(products) == len({p.id for p in products})


def test_game_label_keeps_a_gameless_product_past_the_keyword_gate():
    """`is_target` matches KEYWORDS against name + category."""
    import config

    for pid in ("160163", "154411"):  # names carry no game word
        p = _by_id()[pid]
        assert "pokemon" not in p.name.lower() and "pokémon" not in p.name.lower()
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name


def test_every_tracked_game_product_passes_the_keyword_gate():
    import config

    for p in _parse():
        if p.game in (Game.POKEMON, Game.ONE_PIECE):
            assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name


def test_game_labels_carry_no_type_word():
    """A hardcoded per-listing *type* is the displayz bug — labels are games."""
    from scraper.deal_alert import _TYPE_KEYWORDS

    words = {kw.lower() for kws in _TYPE_KEYWORDS.values() for kw in kws}
    for label in LABEL_BY_GAME.values():
        assert not any(w in label.lower() for w in words), label


# --- configuration --------------------------------------------------------

def test_site_is_registered_and_enabled():
    import config
    from scraper.registry import all_scrapers

    assert all_scrapers()["2nains"] is DeuxNains
    assert "2nains" in config.SITES


def test_no_impersonate_or_throttle_group():
    """Plain WooCommerce Store API on its own host — verified 2026-08-18."""
    assert DeuxNains.impersonate is None
    assert DeuxNains.throttle_group is None


def test_an_empty_game_listing_raises():
    """A game category is never empty, so an empty one is a broken query."""
    import pytest

    scraper = DeuxNains(http=None)
    scraper.get = lambda url: "[]"  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="empty catalogue"):
        list(scraper._fetch_listing("pokemon"))


def test_an_empty_preorder_listing_is_an_ordinary_state(caplog):
    """A shop between releases has no pre-orders — that must not fail the site.

    It warns rather than logging quietly: an empty listing is also the only
    symptom of the term being renamed, which would silently make every
    pre-order on the site read as in stock.
    """
    pages = {slug: _load(slug) for slug in FIXTURE_FOR}
    pages[PREORDER_SLUG] = []
    with caplog.at_level("WARNING", logger="sites.deuxnains"):
        products = list(_scraper(pages).fetch())
    assert len(products) == 55  # both game listings unaffected
    assert "renamed" in caplog.text


def test_a_non_json_response_raises_for_every_listing():
    """A 200 that isn't JSON is a WAF challenge, never an empty catalogue."""
    import pytest

    scraper = DeuxNains(http=None)
    scraper.get = lambda url: "<!doctype html><html>…"  # type: ignore[method-assign]
    for slug in LISTINGS:
        with pytest.raises(ValueError, match="non-JSON"):
            list(scraper._fetch_listing(slug))


def test_page_size_matches_the_server_cap():
    assert PAGE_SIZE == 100
    for slug in LISTINGS:
        assert len(_load(slug)) < PAGE_SIZE  # every listing fits one page today

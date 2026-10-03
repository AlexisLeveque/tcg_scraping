"""Offline tests for the Hikaru Distribution scraper.

Fixture (fixtures/hikaru.json) is a curated 6-product subset of the real
139-product live payload across the 3 scraped collections, hand-picked to cover
all four Availability branches and both games (see specs/hikaru.md). All tests
parse it directly — no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import config
from scraper.deals import deal_info
from scraper.filters import detect_game, is_target
from scraper.models import Availability, Game
from sites.hikaru import _LISTINGS as Hikaru_LISTINGS
from sites.hikaru import Hikaru

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "hikaru.json"

# The listing each fixture product was drawn from, i.e. the forced game the
# scraper would pass. The two single-game collections pin the game; the two
# items that stand in for the mixed `nouveautes` feed are parsed with None so
# the central detector has to classify them from tags — the harder path.
_FORCED = {
    "10719833063757": Game.POKEMON,     # precommandes-pokemon (COMING_SOON)
    "10647981588813": Game.POKEMON,     # precommandes-pokemon (PREORDER open)
    "10640469950797": None,             # nouveautes (IN_STOCK, mixed feed)
    "9731469115725": Game.POKEMON,      # precommandes-pokemon (OUT_OF_STOCK)
    "10727714980173": Game.ONE_PIECE,   # one-piece-card-game (PREORDER, multi-variant)
    "10664009793869": Game.ONE_PIECE,   # one-piece-card-game (OUT_OF_STOCK)
}


def _load_raw() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]


def _parse_all() -> list:
    scraper = Hikaru(http=None)  # _parse_product doesn't touch the network
    out = []
    for raw in _load_raw():
        forced = _FORCED[str(raw["id"])]
        p = scraper._parse_product(raw, forced)
        if p is not None:
            out.append(p)
    return out


def _by_id(pid: str):
    return next(p for p in _parse_all() if p.id == pid)


def test_parses_all_products():
    assert len(_parse_all()) == 6


def test_no_duplicate_ids():
    products = _parse_all()
    assert len({p.id for p in products}) == len(products)


def test_all_availability_branches_and_both_games_present():
    """The fixture is curated to exercise every branch — guard that it does."""
    products = _parse_all()
    assert {p.availability for p in products} == {
        Availability.COMING_SOON,
        Availability.PREORDER,
        Availability.IN_STOCK,
        Availability.OUT_OF_STOCK,
    }
    # Forced-game items carry their game; the nouveautes item is left OTHER for
    # the runner to detect (its category still classifies as Pokémon — see below).
    assert Game.POKEMON in {p.game for p in products}
    assert Game.ONE_PIECE in {p.game for p in products}


def test_coming_soon_pokemon_preorder():
    """available:false + 'PRECOMMANDE' body -> COMING_SOON (announced, pending)."""
    p = _by_id("10719833063757")
    assert p.name == "Mega Pack - Nuit Noire - ME05"
    assert p.url == (
        "https://hikarudistribution.com/products/mega-pack-nuit-noire-me05"
    )
    assert p.price == "334.90 €"
    assert p.availability == Availability.COMING_SOON
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon FR"


def test_preorder_open_pokemon():
    """available:true + 'PRECOMMANDE' body -> PREORDER (orderable now)."""
    p = _by_id("10647981588813")
    assert p.name == "Bundle Pokémon - Nuit Noire - ME05"
    assert p.price == "54.90 €"
    assert p.availability == Availability.PREORDER
    assert p.game == Game.POKEMON


def test_in_stock_from_mixed_nouveautes():
    """available:true, no pre-order signal -> IN_STOCK; parsed via the mixed
    feed (forced game None) so the game label must come from tags."""
    p = _by_id("10640469950797")
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.OTHER  # runner will detect from name+category
    # "<game label> <product_type>" — the game read off the tags, never the
    # tags themselves (see test_merchandising_tags_never_reach_category).
    assert p.category == "Pokémon M3 FR"


def test_out_of_stock_released_pokemon():
    """available:false, no pre-order signal -> OUT_OF_STOCK (old sold-out set)."""
    p = _by_id("9731469115725")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.game == Game.POKEMON


def test_one_piece_preorder_multi_variant_uses_variants_zero():
    """P-159 promo has 2 variants (holo available, big-set not); price comes
    from variants[0], availability from ANY variant, and the 'pre-order' tag
    plus PRECOMMANDE body mark it PREORDER."""
    p = _by_id("10727714980173")
    assert p.price == "14.90 €"
    assert p.availability == Availability.PREORDER
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_one_piece_out_of_stock():
    p = _by_id("10664009793869")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.game == Game.ONE_PIECE
    assert p.image_url is not None


def test_forced_category_makes_products_pass_the_central_filter():
    """Load-bearing: 'Mega Pack - Nuit Noire - ME05' has no 'pokemon' text, so
    only the injected category makes is_target()/detect_game() classify it."""
    pokemon = _by_id("10719833063757")
    assert "pokemon" not in pokemon.name.lower()  # the whole reason category matters
    assert is_target(pokemon, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert detect_game(
        f"{pokemon.name} {pokemon.category}", config.GAME_KEYWORDS
    ) == Game.POKEMON

    one_piece = _by_id("10664009793869")
    assert is_target(one_piece, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert detect_game(
        f"{one_piece.name} {one_piece.category}", config.GAME_KEYWORDS
    ) == Game.ONE_PIECE


def test_mixed_feed_item_passes_the_central_filter_via_tags():
    """The nouveautes item is left Game.OTHER; its tag-derived category must
    still let the central filter keep it and the detector classify it."""
    p = _by_id("10640469950797")
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS) == Game.POKEMON


def test_merchandising_tags_never_reach_category():
    """A "Duo Pack" tag must not become a pack-count claim the product never
    makes: deals.pack_count and deal_alert both read name + category, so a raw
    tag there silently types the product. Live regression — "Collection
    Illustration Premiers Partenaires" is tagged "Duo Pack" and was scoring a
    confident (non-estimated) 2 boosters, printing "17,45 € / booster"."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 5,
        "title": "Collection Illustration Premiers Partenaires — Série 2",
        "handle": "collection-illustration-s2",
        "body_html": "",
        "product_type": "M3 FR",
        "tags": ["Duo Pack", "duo pack pokemon", "First partners", "display"],
        "variants": [{"available": True, "price": "34.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw, None)
    # Game survives (it is what the central filter needs); the tags do not.
    assert p.category == "Pokémon M3 FR"
    assert "duo pack" not in p.category.lower()
    assert "display" not in p.category.lower()
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    p.game = Game.POKEMON
    assert deal_info(
        p, config.GREAT_DEAL_THRESHOLD, config.DEAL_PACK_DEFAULTS, config.GREAT_DEAL_MIN
    ) is None


def test_type_keyword_in_the_name_still_counts():
    """The fix must not cost real type detection — the name is the product's
    own claim, so a display named "Display …" still gets the ×36 default."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 6,
        "title": "Display - Origine Perdue - EB11 - Français",
        "handle": "display-origine-perdue-eb11",
        "body_html": "",
        "product_type": "DR",
        "tags": ["Carte Pokémon", "display", "fr"],
        "variants": [{"available": True, "price": "459.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw, None)
    p.game = Game.POKEMON
    info = deal_info(
        p, config.GREAT_DEAL_THRESHOLD, config.DEAL_PACK_DEFAULTS, config.GREAT_DEAL_MIN
    )
    assert info is not None and info.estimated
    assert info.price_per_pack == 459.90 / 36


def test_zero_price_is_reported_as_no_price():
    """A "0.00" placeholder must be None, not "0.00 €": NOTIFY_PRICE_INCREASE
    is False, so 0.00 -> real price would be a suppressed *rise* and the alert
    would never fire. None makes the same moment a PRICE_APPEARED instead."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 7,
        "title": "One Piece Devil Fruits Collection Vol.3 - DF-03",
        "handle": "df-03",
        "body_html": "",
        "tags": [],
        "variants": [{"available": False, "price": "0.00"}],
        "images": [],
    }
    assert scraper._parse_product(raw, Game.ONE_PIECE).price is None


def test_unpriceable_variant_reports_no_price():
    """A price that doesn't parse to a positive amount is "no price yet" — the
    shared helper's rule, which keeps diff._has_price and deals.parse_price
    agreeing instead of one seeing a price the other rejects."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 8, "title": "Odd price", "handle": "odd", "body_html": "", "tags": [],
        "variants": [{"available": True, "price": "sur devis"}], "images": [],
    }
    assert scraper._parse_product(raw, Game.POKEMON).price is None


@pytest.mark.parametrize(
    "body, expected",
    [
        ("<p>Date de sortie : 24 juillet 2026</p>", "24 juillet 2026"),
        ("<p>Date de sortie :  Mai 2026</p>", "Mai 2026"),
        ("<p>Sortie prévue : juin 2026</p>", "juin 2026"),
        ("<p>🔥 Date de sortie officiel 13 Mars 2026</p>", "13 Mars 2026"),
        ("<p>Date de sortie :  Vendredi 17 Juillet 2026</p>", "17 Juillet 2026"),
        ("<p>disponible au  Japon le 1 juillet 2026 .</p>", "1 juillet 2026"),
        ("<p>📅 Sortie japonaise : 4 septembre 2026</p>", "4 septembre 2026"),
        ("<p>Sortie officielle le 12/09/2026</p>", "12/09/2026"),
    ],
)
def test_release_date_phrasings(body, expected):
    """All eight are real phrasings from this store; a tighter earlier regex
    matched only 17 of the 46 live bodies that mention a date."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 9, "title": "T", "handle": "t", "body_html": body, "tags": [],
        "variants": [{"available": True, "price": "10.00"}], "images": [],
    }
    assert scraper._parse_product(raw, Game.POKEMON).release == expected


@pytest.mark.parametrize(
    "body",
    [
        "<p>100% des boosters sont sortie de display.</p>",
        "<p>dans la limite des stocks disponibles.</p>",
        "<p>Disponible initialement exclusivement sur le Pokémon Center</p>",
    ],
)
def test_release_regex_does_not_false_positive(body):
    """A trailing date is always required, so prose that merely uses the
    trigger words yields no release."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 10, "title": "T", "handle": "t", "body_html": body, "tags": [],
        "variants": [{"available": True, "price": "10.00"}], "images": [],
    }
    assert scraper._parse_product(raw, Game.POKEMON).release is None


def test_preorder_tag_alone_marks_preorder():
    """A 'pre-order' tag with no 'précommande' text still flags a pre-order."""
    scraper = Hikaru(http=None)
    raw = {
        "id": 1,
        "title": "Display Something - No French Word",
        "handle": "display-something",
        "body_html": "<p>Nothing here.</p>",
        "tags": ["Pre-Order"],
        "variants": [{"available": True, "price": "89.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw, Game.ONE_PIECE)
    assert p.availability == Availability.PREORDER


def test_release_regex_extracts_date():
    scraper = Hikaru(http=None)
    raw = {
        "id": 2,
        "title": "Precommande Display Test",
        "handle": "display-test",
        "body_html": "<p>PRECOMMANDE — Date de sortie : 24 juillet 2026</p>",
        "tags": [],
        "variants": [{"available": False, "price": "119.90"}],
        "images": [],
    }
    p = scraper._parse_product(raw, Game.POKEMON)
    assert p.release == "24 juillet 2026"
    assert p.availability == Availability.COMING_SOON


def test_product_without_id_is_skipped():
    scraper = Hikaru(http=None)
    raw = {"title": "No id", "handle": "h", "variants": [{"available": True, "price": "1.00"}]}
    assert scraper._parse_product(raw, None) is None


def test_product_without_handle_is_skipped():
    scraper = Hikaru(http=None)
    raw = {"id": 3, "title": "No handle", "variants": [{"available": True, "price": "1.00"}]}
    assert scraper._parse_product(raw, None) is None


def test_product_without_variants_is_skipped():
    scraper = Hikaru(http=None)
    raw = {"id": 4, "title": "No variants", "handle": "h", "variants": []}
    assert scraper._parse_product(raw, None) is None


def test_fetch_dedupes_across_listings_single_game_wins(monkeypatch):
    """An id present in both nouveautes and a single-game collection yields
    once; nouveautes is fetched first so the single-game parse — which pins the
    game — wins the merge (availability is identical across endpoints anyway)."""
    scraper = Hikaru(http=None)
    calls: list[str] = []

    # A set-code-only title with no game-bearing tag: without the pinned game
    # from precommandes-pokemon this would be dropped by the central filter.
    row = {
        "id": 100, "title": "Booster - Nuit Noire - ME05", "handle": "b",
        "body_html": "PRECOMMANDE", "tags": [],
        "variants": [{"available": False, "price": "50.00"}], "images": [],
    }

    def fake_get(url, **kwargs):
        calls.append(url)
        if "page=1" in url and ("nouveautes" in url or "precommandes-pokemon" in url):
            return json.dumps({"products": [row]})
        return json.dumps({"products": []})

    monkeypatch.setattr(scraper, "get", fake_get)
    products = list(scraper.fetch())

    # 7 collections, each a single (short) page -> 7 requests, no extra pages.
    assert len(calls) == len(Hikaru_LISTINGS) == 7
    assert all("limit=250" in u for u in calls)
    assert len(products) == 1
    p = products[0]
    assert p.availability == Availability.COMING_SOON
    # The single-game (precommandes-pokemon) parse won: game is pinned and the
    # category carries "Pokémon", so the central filter keeps it despite the
    # set-code-only title and empty tags.
    assert p.game == Game.POKEMON
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


# --- 2026-10-03 coverage audit: the released Pokémon catalogue ---------------

# A slice of the live `display-pokemon` collection: an in-stock Japanese display
# whose title never says "Pokémon", a French display, a sealed starter deck the
# shop types "Carte Pokémon - Japonais", and a "Set Complet" of single cards.
CATALOGUE_FIXTURE = FIXTURES / "hikaru_catalogue.json"


def _parse_catalogue():
    scraper = Hikaru(http=None)
    raw = json.loads(CATALOGUE_FIXTURE.read_text(encoding="utf-8"))["products"]
    return [p for r in raw if (p := scraper._parse_product(r, Game.POKEMON))]


def test_released_pokemon_catalogue_is_fetched():
    # The pre-order feed loses an item once it ships; these listings are what
    # keeps a released display tracked (and a restock alerting).
    for handle in ("display-pokemon", "coffret-pokemon", "booster-pokemon", "pokemon-francais"):
        assert Hikaru_LISTINGS[handle] is Game.POKEMON


def test_catalogue_display_is_tracked_with_pinned_game():
    p = next(p for p in _parse_catalogue() if p.id == "9886171562317")
    assert p.name == "Display Black Bolt - SV11B - Japonais"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_single_card_sets_are_dropped_sealed_decks_kept():
    names = {p.name for p in _parse_catalogue()}
    assert "Set Complet 12/12 AR - Ninja Spinner M4" not in names
    assert "MEGA START DECK 100 - BATTLE COLLECTION" in names
    assert "Display Pokémon - Équilibre Parfait - ME03 - Français" in names
    assert len(names) == 3


def test_catalogue_listing_paginates(monkeypatch):
    """pokemon-francais holds ~400 products: a full first page must be
    followed by a second one (through the shared, page-capped helper)."""
    scraper = Hikaru(http=None)
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "pokemon-francais" in url and "page=1" in url:
            rows = [
                {"id": i, "title": f"Display {i}", "handle": f"d{i}",
                 "variants": [{"available": True, "price": "200.00"}]}
                for i in range(1, 251)
            ]
            return json.dumps({"products": rows})
        return json.dumps({"products": []})

    monkeypatch.setattr(scraper, "get", fake_get)
    products = list(scraper.fetch())
    assert len(products) == 250
    assert sum("pokemon-francais" in u for u in calls) == 2

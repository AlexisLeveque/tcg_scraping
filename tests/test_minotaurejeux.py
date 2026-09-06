import json
from collections import Counter
from pathlib import Path

import pytest

from scraper.deals import parse_price
from scraper.models import Availability, Game
from scraper.woocommerce import MAX_PAGES, PAGE_SIZE
from sites.minotaurejeux import FIELDS, LIST_URL, LISTINGS, MinotaureJeux

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
# One fixture per listing, in the same order as LISTINGS.
FIXTURE_FOR = {
    "pokemon": FIXTURES / "minotaurejeux_pokemon.json",
    "one-piece": FIXTURES / "minotaurejeux_onepiece.json",
}


def _load(slug: str) -> list[dict]:
    return json.loads(FIXTURE_FOR[slug].read_text(encoding="utf-8"))


def _parse():
    """Every product, parsed the way `fetch` would dispatch the listings."""
    scraper = MinotaureJeux(http=None)  # _parse_item doesn't touch the network
    products = []
    for slug, game, label in LISTINGS:
        for raw in _load(slug):
            p = scraper._parse_item(raw, game, label)
            if p is not None:
                products.append(p)
    return products


def _by_id() -> dict:
    return {p.id: p for p in _parse()}


def test_fixture_parses_to_expected_counts():
    products = _parse()
    assert len(products) == 24
    counts = Counter(p.game for p in products)
    assert counts[Game.POKEMON] == 17
    assert counts[Game.ONE_PIECE] == 7


def test_no_duplicate_ids():
    products = _parse()
    ids = {p.id for p in products}
    assert len(ids) == len(products)


def test_every_product_has_the_fields_alerts_need():
    for p in _parse():
        assert p.id and p.name and p.url
        assert p.price, p.name
        assert p.image_url, p.name
        assert p.url.startswith("https://minotaurejeux.ch/")
        assert p.release is None
        # All 24 current products are plain in-stock (see fixtures/spec).
        assert p.availability == Availability.IN_STOCK


def test_pokemon_product_fields():
    p = _by_id()["22054"]
    assert p.name == "Pokémon: Nessecaire du Dresseur 2025"
    assert p.url == "https://minotaurejeux.ch/produit/pokemon-nessecaire-du-dresseur-2025/"
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon, Jeux de cartes à collectionner, Pokémon"
    assert p.price == "44.90 CHF"
    assert p.availability == Availability.IN_STOCK
    # Price parses back as CHF, not EUR (this is a Swiss shop).
    amount, currency = parse_price(p.price)
    assert currency == "CHF"
    assert amount == 44.90


def test_one_piece_product_fields():
    p = _by_id()["20983"]
    assert p.name == "One Piece: Deck De Démarrage ST22 – Ace et Newgate"
    assert p.game == Game.ONE_PIECE
    assert p.category.startswith("One Piece, ")
    assert p.price == "25.00 CHF"
    assert p.availability == Availability.IN_STOCK


def test_category_prepends_game_even_when_taxonomy_is_sloppy():
    """id 22981 is filed under jeux-de-role, not jeux-de-cartes (see spec
    gotchas); the game label prepended by the plugin must still land the
    game name in `category` regardless of what the shop's own terms say."""
    p = _by_id()["22981"]
    assert p.category.startswith("Pokémon, ")


def test_coming_soon_when_not_purchasable():
    """A backorder-flagged item that isn't actually orderable yet must not
    read as PREORDER — is_purchasable is the deciding field (see spec)."""
    scraper = MinotaureJeux(http=None)
    item = {
        "id": 17068,
        "name": "Fairy Tile",
        "permalink": "https://minotaurejeux.ch/produit/fairy-tile/",
        "prices": {"price": "0", "currency_code": "CHF"},
        "images": [],
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "is_purchasable": False,
        "is_in_stock": True,
        "is_on_backorder": True,
    }
    p = scraper._parse_item(item, Game.POKEMON, "Pokémon")
    assert p.availability == Availability.COMING_SOON
    assert p.price is None


def test_preorder_when_purchasable_and_backordered():
    scraper = MinotaureJeux(http=None)
    item = {
        "id": 21746,
        "name": "Exemple Précommande",
        "permalink": "https://minotaurejeux.ch/produit/exemple-precommande/",
        "prices": {"price": "3990", "currency_code": "CHF", "currency_minor_unit": 2},
        "images": [],
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "is_purchasable": True,
        "is_in_stock": True,
        "is_on_backorder": True,
    }
    p = scraper._parse_item(item, Game.POKEMON, "Pokémon")
    assert p.availability == Availability.PREORDER
    assert p.price == "39.90 CHF"


# --- the payload contract the availability mapping depends on -------------
# `is_purchasable` is not in scraper.woocommerce.FIELDS; this module adds it to
# its own `_fields`. The Store API accepts an unknown `_fields` entry silently
# (that is how `images.src` returns [] for every product), so a typo or a WC
# change could drop the field without any request failing.

def test_fixtures_carry_exactly_the_requested_fields():
    """The fixtures must be a faithful capture of what the scraper receives.

    Captured with a *wider* `_fields` than the scraper sends, a fixture proves
    nothing about the real payload — the offline tests would pass on keys
    production never sees. Both directions are asserted.
    """
    requested = set(FIELDS.split(","))
    for slug in FIXTURE_FOR:
        for raw in _load(slug):
            assert set(raw) == requested, (slug, raw.get("id"), sorted(set(raw) ^ requested))


def test_missing_is_purchasable_raises_rather_than_reading_as_false():
    """Absent must not be graded as un-orderable.

    `.get()` would answer None for every product, mark the whole catalogue
    COMING_SOON, and NOTIFY_ONLY_ORDERABLE would then drop every alert this
    shop can produce — with the fetch succeeding, so the status board stays
    green and nothing reports the shop has gone dark.
    """
    scraper = MinotaureJeux(http=None)
    item = {
        "id": 1,
        "name": "Pokémon – Display – Test",
        "permalink": "https://minotaurejeux.ch/produit/test/",
        "prices": {"price": "1000", "currency_code": "CHF", "currency_minor_unit": 2},
        "images": [],
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "is_in_stock": True,
        "is_on_backorder": False,
    }
    with pytest.raises(ValueError, match="is_purchasable"):
        scraper._parse_item(item, Game.POKEMON, "Pokémon")


def test_out_of_stock_is_still_mapped_if_the_shop_ever_lists_one():
    """The shop hides sold-out products today, so this branch is unreachable
    live — but `absence_means_unavailable` is about products that *vanish*, and
    a listed-and-sold-out one must still read correctly if the setting changes.
    """
    scraper = MinotaureJeux(http=None)
    item = {
        "id": 2,
        "name": "Pokémon – Display – Épuisé",
        "permalink": "https://minotaurejeux.ch/produit/epuise/",
        "prices": {"price": "1000", "currency_code": "CHF", "currency_minor_unit": 2},
        "images": [],
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "is_purchasable": True,
        "is_in_stock": False,
        "is_on_backorder": False,
    }
    p = scraper._parse_item(item, Game.POKEMON, "Pokémon")
    assert p.availability == Availability.OUT_OF_STOCK


def test_product_without_id_is_skipped():
    scraper = MinotaureJeux(http=None)
    assert scraper._parse_item({"name": "No id", "categories": []},
                               Game.POKEMON, "Pokémon") is None


def test_category_label_carries_no_product_type_word():
    """A hardcoded per-listing *type* word would type every product in it.

    This is the displayz bug (a mystery box read as a sealed display). Only the
    game name may be hardcoded; the type must come from the merchant's terms.
    """
    type_words = (
        "display", "presentoir", "etb", "elite trainer", "dresseur", "upc",
        "ultra premium", "duopack", "booster", "tin", "coffret", "bundle",
    )
    for _slug, _game, label in LISTINGS:
        assert not any(w in label.lower() for w in type_words), label


# --- fetch / pagination ---------------------------------------------------

class _FakeHttp:
    """Serves canned bodies per URL and records what was asked for."""

    def __init__(self, bodies: dict):
        self.bodies = bodies
        self.urls: list[str] = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies.get(url, "[]")


def _url(slug: str, page: int) -> str:
    return LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)


def _product(pid: int) -> dict:
    return {
        "id": pid,
        "name": f"Pokémon – Display – {pid}",
        "permalink": f"https://minotaurejeux.ch/produit/{pid}/",
        "categories": [{"name": "Pokémon", "slug": "pokemon"}],
        "prices": {"price": "1000", "currency_code": "CHF", "currency_minor_unit": 2},
        "images": [],
        "is_purchasable": True,
        "is_in_stock": True,
        "is_on_backorder": False,
    }


def test_fetch_requests_one_listing_per_game():
    http = _FakeHttp({
        _url("pokemon", 1): json.dumps([_product(1)]),
        _url("one-piece", 1): json.dumps([_product(2)]),
    })
    products = list(MinotaureJeux(http=http).fetch())
    assert len(products) == 2
    assert http.urls == [_url("pokemon", 1), _url("one-piece", 1)]
    # The game comes from the listing, never from the product.
    assert [p.game for p in products] == [Game.POKEMON, Game.ONE_PIECE]


def test_fetch_costs_two_requests_on_the_live_catalogue_shape():
    """17 and 7 products both fit one page, so a run is exactly 2 requests.

    This runs 288x/day; a listing that silently started paginating would
    quadruple the load on a small shop without anything else noticing.
    """
    http = _FakeHttp({
        _url("pokemon", 1): json.dumps([_product(i) for i in range(1, 18)]),
        _url("one-piece", 1): json.dumps([_product(100 + i) for i in range(7)]),
    })
    products = list(MinotaureJeux(http=http).fetch())
    assert len(products) == 24
    assert len(http.urls) == 2


def test_fetch_paginates_until_a_short_page():
    """A full page must be followed by another request; a short one ends it."""
    full = json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)])
    tail = json.dumps([_product(1000 + i) for i in range(3)])
    http = _FakeHttp({
        _url("pokemon", 1): full,
        _url("pokemon", 2): tail,
        _url("one-piece", 1): json.dumps([_product(2000)]),
    })
    products = list(MinotaureJeux(http=http).fetch())
    assert len(products) == PAGE_SIZE + 3 + 1
    assert http.urls == [_url("pokemon", 1), _url("pokemon", 2), _url("one-piece", 1)]


def test_a_later_empty_page_is_ordinary_pagination():
    """An exact multiple of PAGE_SIZE asks for one more page and gets `[]`.

    That is the end of the listing, not a failure — only an empty *first* page
    is a broken query.
    """
    http = _FakeHttp({
        _url("pokemon", 1): json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)]),
        _url("pokemon", 2): "[]",
        _url("one-piece", 1): json.dumps([_product(2000)]),
    })
    products = list(MinotaureJeux(http=http).fetch())
    assert len(products) == PAGE_SIZE + 1


# --- fetch must never yield a partial catalogue ---------------------------
# `absence_means_unavailable` makes a missing product read as sold out, so a
# silently-truncated run would mark the shortfall OUT_OF_STOCK and alert the lot
# as BACK_IN_STOCK next run. Every malformed response must raise instead.

def test_the_scraper_declares_absence_means_unavailable():
    assert MinotaureJeux.absence_means_unavailable is True


def test_both_games_are_listed():
    """Dropping a listing would report that whole game's catalogue sold out."""
    assert [slug for slug, _game, _label in LISTINGS] == ["pokemon", "one-piece"]
    assert {game for _slug, game, _label in LISTINGS} == {Game.POKEMON, Game.ONE_PIECE}


def test_non_json_response_raises():
    http = _FakeHttp({_url("pokemon", 1): "<html>Cloudflare challenge</html>"})
    with pytest.raises(ValueError, match="non-JSON"):
        list(MinotaureJeux(http=http).fetch())


def test_non_list_json_raises():
    http = _FakeHttp({_url("pokemon", 1): '{"code":"rest_invalid_param"}'})
    with pytest.raises(ValueError, match="expected a JSON array"):
        list(MinotaureJeux(http=http).fetch())


def test_empty_first_page_raises():
    http = _FakeHttp({_url("pokemon", 1): "[]"})
    with pytest.raises(ValueError, match="empty catalogue"):
        list(MinotaureJeux(http=http).fetch())


def test_a_failing_second_listing_fails_the_whole_fetch():
    """The One Piece listing failing must not let the 17 Pokémon products stand
    alone as "the catalogue" — that would bury the other game's 7 as sold out."""
    http = _FakeHttp({
        _url("pokemon", 1): json.dumps([_product(1)]),
        _url("one-piece", 1): "<html>error</html>",
    })
    with pytest.raises(ValueError):
        list(MinotaureJeux(http=http).fetch())


def test_page_cap_raises_rather_than_truncating():
    full = json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)])
    http = _FakeHttp({
        _url("pokemon", p): full for p in range(1, MAX_PAGES + 1)
    })
    with pytest.raises(ValueError, match="page cap"):
        list(MinotaureJeux(http=http).fetch())

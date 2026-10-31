import json
from collections import Counter
from pathlib import Path

import pytest

from scraper.filters import is_target
from scraper.filters import is_french_product
from scraper.models import Availability, Game
from scraper.woocommerce import PAGE_SIZE
from sites.lecoindesbarons import LISTINGS, LeCoinDesBarons

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
# One fixture per listing, in the same order as LISTINGS — each is the verbatim
# response for that game's top-level category.
FIXTURE_FOR = {
    "cartes-pokemon": FIXTURES / "lecoindesbarons_pokemon.json",
    "cartes-onepiece": FIXTURES / "lecoindesbarons_one_piece.json",
}


def _load(slug: str) -> list[dict]:
    return json.loads(FIXTURE_FOR[slug].read_text(encoding="utf-8"))


def _parse():
    """Every product, parsed the way `fetch` would dispatch the listings."""
    scraper = LeCoinDesBarons(http=None)  # _parse_item doesn't touch the network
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
    assert len(products) == 111
    counts = Counter(p.game for p in products)
    assert counts[Game.POKEMON] == 83
    assert counts[Game.ONE_PIECE] == 28


def test_fetched_with_a_chrome_fingerprint():
    # Cloudflare answers urllib3 a 403 here since 2026-09; see the docstring.
    assert LeCoinDesBarons.impersonate == "chrome"


def test_no_duplicate_ids():
    products = _parse()
    ids = {p.id for p in products}
    assert len(ids) == len(products)


def test_every_product_has_the_fields_alerts_need():
    for p in _parse():
        assert p.id and p.name and p.url
        assert p.price, p.name
        assert p.image_url, p.name
        assert p.url.startswith("https://lecoindesbarons.com/")


def test_preorder_product_fields():
    """id 188663: is_on_backorder True -> PREORDER (the shop's 'Précommande')."""
    p = _by_id()["188663"]
    assert p.name == (
        "One Piece – Double Pack – Les Guerriers les Plus Puissants au Monde "
        "– DP12 – en français"
    )
    assert p.url == (
        "https://lecoindesbarons.com/tradingcard-game/cartes-onepiece/"
        "booster-one-piece/one-piece-double-pack-les-guerriers-les-plus-"
        "puissants-au-monde-dp12-en-francais/"
    )
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece, Booster One Piece, One Piece"
    assert p.price == "23,99 €"
    assert p.availability == Availability.PREORDER
    assert p.language == "fr"
    assert p.image_url == (
        "https://lecoindesbarons.com/wp-content/uploads/2026/07/One-Piece-"
        "Double-Pack-Les-Guerriers-les-Plus-Puissants-au-Monde-DP12-en-francais.png"
    )


def test_in_stock_product_fields():
    """id 174569: is_in_stock True, not on backorder -> IN_STOCK."""
    p = _by_id()["174569"]
    assert p.name == (
        "Pokémon – Display – Nuit Noire – ME05 – Boite de 36 boosters en français"
    )
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon, Display Pokémon, Pokémon"
    assert p.price == "229,99 €"
    assert p.availability == Availability.IN_STOCK
    assert p.release is None


# --- game attribution -----------------------------------------------------

def test_game_comes_from_the_listing_not_the_product():
    """The whole point of fetching one listing per game.

    Two child terms of the queried categories name no game at all
    (`coffret-dresseur-delite`, `collection-de-cartes`), and this shop files
    products under a subcategory alone (id 170781 carries only `pack-pokemon`).
    Reading the game back off the product would drop such an item silently.
    """
    scraper = LeCoinDesBarons(http=None)
    raw = {
        "id": 1,
        "name": "Coffret Dresseur d’Élite — Équilibre Parfait",  # no game in the title
        "permalink": "https://lecoindesbarons.com/p/1/",
        # A term that names neither game, and no parent slug alongside it.
        "categories": [{"name": "Coffret Dresseur d’Élite", "slug": "coffret-dresseur-delite"}],
        "prices": {"price": "5999", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    p = scraper._parse_item(raw, Game.POKEMON, "Pokémon")
    assert p is not None
    assert p.game == Game.POKEMON


def test_game_label_keeps_a_gameless_product_past_the_keyword_gate():
    """`category` must carry the game label, or the runner drops the product.

    `is_target` matches KEYWORDS against name + category; a product whose
    taxonomy is only "Collection de cartes" and whose title omits the game
    would otherwise never be tracked.
    """
    import config

    scraper = LeCoinDesBarons(http=None)
    raw = {
        "id": 2,
        "name": "Collection Anniversaire — édition limitée",  # names no game
        "permalink": "https://lecoindesbarons.com/p/2/",
        "categories": [{"name": "Collection de cartes", "slug": "collection-de-cartes"}],
        "prices": {"price": "2999", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    p = scraper._parse_item(raw, Game.ONE_PIECE, "One Piece")
    assert p.category.startswith("One Piece")
    assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_every_parsed_product_passes_the_keyword_gate():
    import config

    for p in _parse():
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name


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


# --- availability ---------------------------------------------------------
# Written out by hand from the fixture rather than derived from the parser, so
# this is an independent oracle: inverting the backorder branch flips all five.
_EXPECTED_PREORDERS = {"166977", "179892", "179894", "188459", "188663"}


def test_exactly_the_backordered_products_are_preorders():
    products = _parse()
    preorders = {p.id for p in products if p.availability == Availability.PREORDER}
    assert preorders == _EXPECTED_PREORDERS
    # Everything else is in stock: this shop hides sold-out products, so
    # OUT_OF_STOCK should never appear (see the scraper's module docstring).
    others = {p.availability for p in products if p.id not in _EXPECTED_PREORDERS}
    assert others == {Availability.IN_STOCK}


def test_backorder_wins_over_in_stock():
    """Both flags are True on a pre-order; testing stock first would hide it."""
    scraper = LeCoinDesBarons(http=None)
    p = scraper._parse_item({
        "id": 1,
        "name": "Pokémon – Display – Test",
        "permalink": "https://lecoindesbarons.com/p/1/",
        "categories": [{"name": "Pokémon", "slug": "cartes-pokemon"}],
        "prices": {"price": "1000", "currency_minor_unit": 2},
        "is_in_stock": True,
        "is_on_backorder": True,
    }, Game.POKEMON, "Pokémon")
    assert p.availability == Availability.PREORDER


def test_html_entities_are_unescaped_in_name_and_category():
    for p in _parse():
        assert "&#8211;" not in p.name
        assert "&rsquo;" not in p.name
        assert "&#" not in p.category
        assert "&rsquo;" not in p.category


# --- language -------------------------------------------------------------
# The point of reading the language here: `filters.is_french` has no Korean
# tag, so without it all 14 of these read as French and reach the French-only
# curated deal channels.
_KOREAN_IDS = {
    "155390", "155391", "155392", "155398", "155407",
    "168638", "168641", "168643", "168645", "168646",
    "168647", "168648", "168649", "168650",
}


def test_korean_imports_are_tagged_and_excluded_from_french_channels():
    products = _parse()
    korean = {p.id for p in products if p.language == "kr"}
    assert korean == _KOREAN_IDS
    for p in products:
        if p.id in _KOREAN_IDS:
            assert "coréen" in p.name.lower(), p.name
            assert not is_french_product(p), p.name


def test_language_is_read_from_the_title_tag():
    by_id = _by_id()
    assert by_id["188663"].language == "fr"   # "… en français"
    assert by_id["179894"].language == "en"   # "… en anglais"


def test_untagged_titles_leave_language_to_the_core_heuristic():
    """A title with no "en <langue>" tag must not be forced to French.

    `Product.language` wins over `filters.is_french`, so guessing "fr" here
    would mark "… – ST14 3D2Y – EN" as a French product.
    """
    products = _parse()
    untagged = [p for p in products if p.language is None]
    assert untagged, "fixture no longer covers the untagged case"
    for p in untagged:
        assert not any(
            w in p.name.lower()
            for w in ("français", "francais", "anglais", "coréen", "japonais", "chinois")
        ), p.name
    en_tagged = next(p for p in products if p.name.endswith("– EN"))
    assert en_tagged.language is None
    assert not is_french_product(en_tagged)


# --- skip rules -----------------------------------------------------------

def test_single_cards_are_skipped():
    """`cartes-a-lunite-pokemon` is a child of the queried term, so the API
    returns its 159 singles as soon as any is back in stock."""
    scraper = LeCoinDesBarons(http=None)
    raw = {
        "id": 4242,
        "name": "Pokémon – Dracaufeu ex – 234/197",
        "permalink": "https://lecoindesbarons.com/p/4242/",
        "categories": [
            {"name": "Cartes à l’unité Pokémon", "slug": "cartes-a-lunite-pokemon"},
            {"name": "Pokémon", "slug": "cartes-pokemon"},
        ],
        "prices": {"price": "1000", "currency_minor_unit": 2},
        "is_in_stock": True,
    }
    assert scraper._parse_item(raw, Game.POKEMON, "Pokémon") is None


def test_no_single_cards_in_the_fixture():
    for p in _parse():
        assert "à l’unité" not in p.category


def test_product_without_id_is_skipped():
    scraper = LeCoinDesBarons(http=None)
    assert scraper._parse_item({"name": "No id", "categories": []},
                               Game.POKEMON, "Pokémon") is None


@pytest.mark.parametrize(
    "price_minor,expected",
    [("2299", "22,99 €"), ("0", None), ("", None), (None, None), ("100000", "1000,00 €")],
)
def test_price_is_built_from_minor_units(price_minor, expected):
    scraper = LeCoinDesBarons(http=None)
    p = scraper._parse_item({
        "id": 7,
        "name": "Pokémon – Display – Test",
        "permalink": "https://lecoindesbarons.com/p/7/",
        "categories": [{"name": "Pokémon", "slug": "cartes-pokemon"}],
        "prices": {"price": price_minor, "currency_minor_unit": 2},
        "is_in_stock": True,
    }, Game.POKEMON, "Pokémon")
    assert p.price == expected


# --- fetch / pagination ---------------------------------------------------

class _FakeHttp:
    """Serves canned bodies per URL and records what was asked for."""

    def __init__(self, bodies: dict):
        self.bodies = bodies
        self.urls: list[str] = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies.get(url, "[]")


def _product(pid: int) -> dict:
    return {
        "id": pid,
        "name": f"Pokémon – Display – {pid}",
        "permalink": f"https://lecoindesbarons.com/p/{pid}/",
        "categories": [{"name": "Pokémon", "slug": "cartes-pokemon"}],
        "prices": {"price": "1000", "currency_minor_unit": 2},
        "is_in_stock": True,
    }


def test_fetch_requests_one_listing_per_game():
    from sites.lecoindesbarons import LIST_URL

    def url(slug, page):
        return LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)

    http = _FakeHttp({
        url("cartes-pokemon", 1): json.dumps([_product(1)]),
        url("cartes-onepiece", 1): json.dumps([_product(2)]),
    })
    products = list(LeCoinDesBarons(http=http).fetch())
    assert len(products) == 2
    assert http.urls == [url("cartes-pokemon", 1), url("cartes-onepiece", 1)]
    # The game comes from the listing, never from the product.
    assert [p.game for p in products] == [Game.POKEMON, Game.ONE_PIECE]


def test_fetch_paginates_until_a_short_page():
    """A full page must be followed by another request; a short one ends it."""
    from sites.lecoindesbarons import LIST_URL

    def url(slug, page):
        return LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)

    # Ids start at 1: id 0 is falsy and would be dropped by the missing-id guard.
    full = json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)])
    tail = json.dumps([_product(1000 + i) for i in range(3)])
    http = _FakeHttp({
        url("cartes-pokemon", 1): full,
        url("cartes-pokemon", 2): tail,
        url("cartes-onepiece", 1): json.dumps([_product(2000)]),
    })
    products = list(LeCoinDesBarons(http=http).fetch())
    assert len(products) == PAGE_SIZE + 3 + 1
    assert http.urls == [
        url("cartes-pokemon", 1),
        url("cartes-pokemon", 2),
        url("cartes-onepiece", 1),
    ]


def test_a_later_empty_page_is_ordinary_pagination():
    """An exact multiple of PAGE_SIZE asks for one more page and gets `[]`.

    That is the end of the listing, not a failure — only an empty *first* page
    is a broken query.
    """
    from sites.lecoindesbarons import LIST_URL

    def url(slug, page):
        return LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)

    http = _FakeHttp({
        url("cartes-pokemon", 1): json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)]),
        url("cartes-pokemon", 2): "[]",
        url("cartes-onepiece", 1): json.dumps([_product(2000)]),
    })
    products = list(LeCoinDesBarons(http=http).fetch())
    assert len(products) == PAGE_SIZE + 1


# --- fetch must never yield a partial catalogue ---------------------------
# `absence_means_unavailable` makes a missing product read as sold out, so a
# silently-truncated run would mark the shortfall OUT_OF_STOCK and alert the lot
# as BACK_IN_STOCK next run. Every malformed response must raise instead.

def test_the_scraper_declares_absence_means_unavailable():
    assert LeCoinDesBarons.absence_means_unavailable is True


def test_non_json_response_raises():
    from sites.lecoindesbarons import LIST_URL

    http = _FakeHttp({
        LIST_URL.format(slug="cartes-pokemon", page_size=PAGE_SIZE, page=1):
            "<html>Cloudflare challenge</html>",
    })
    with pytest.raises(ValueError, match="non-JSON"):
        list(LeCoinDesBarons(http=http).fetch())


def test_non_list_json_raises():
    from sites.lecoindesbarons import LIST_URL

    http = _FakeHttp({
        LIST_URL.format(slug="cartes-pokemon", page_size=PAGE_SIZE, page=1):
            '{"code":"rest_invalid_param"}',
    })
    with pytest.raises(ValueError, match="expected a JSON array"):
        list(LeCoinDesBarons(http=http).fetch())


def test_empty_first_page_raises():
    from sites.lecoindesbarons import LIST_URL

    http = _FakeHttp({
        LIST_URL.format(slug="cartes-pokemon", page_size=PAGE_SIZE, page=1): "[]",
    })
    with pytest.raises(ValueError, match="empty catalogue"):
        list(LeCoinDesBarons(http=http).fetch())


def test_a_failing_second_listing_fails_the_whole_fetch():
    """The One Piece listing failing must not let 83 Pokémon products stand
    alone as "the catalogue" — that would bury the other game's 28 as sold out."""
    from sites.lecoindesbarons import LIST_URL

    def url(slug, page):
        return LIST_URL.format(slug=slug, page_size=PAGE_SIZE, page=page)

    http = _FakeHttp({
        url("cartes-pokemon", 1): json.dumps([_product(1)]),
        url("cartes-onepiece", 1): "<html>error</html>",
    })
    with pytest.raises(ValueError):
        list(LeCoinDesBarons(http=http).fetch())


def test_page_cap_raises_rather_than_truncating():
    from scraper.woocommerce import MAX_PAGES
    from sites.lecoindesbarons import LIST_URL

    full = json.dumps([_product(i) for i in range(1, PAGE_SIZE + 1)])
    http = _FakeHttp({
        LIST_URL.format(slug="cartes-pokemon", page_size=PAGE_SIZE, page=p): full
        for p in range(1, MAX_PAGES + 1)
    })
    with pytest.raises(ValueError, match="page cap"):
        list(LeCoinDesBarons(http=http).fetch())

import json
from pathlib import Path

import pytest

import config
from scraper import filters
from scraper.models import Availability, Game
from scraper.woocommerce import MAX_PAGES, PAGE_SIZE
from sites.lemaitredejeux import LISTINGS, LeMaitreDeJeux

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CARD_TREE = FIXTURES / "lemaitredejeux_jeux_de_cartes.json"
SEARCH_POKEMON = FIXTURES / "lemaitredejeux_search_pokemon.json"


def _parse(fixture: Path):
    scraper = LeMaitreDeJeux(http=None)  # _parse_item doesn't touch the network
    items = json.loads(fixture.read_text(encoding="utf-8"))
    return [p for raw in items if (p := scraper._parse_item(raw)) is not None]


class _StubScraper(LeMaitreDeJeux):
    """LeMaitreDeJeux with ``get`` stubbed to return canned page bodies."""

    def __init__(self, bodies):
        super().__init__(http=None)
        self.bodies = bodies
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies[len(self.urls) - 1]


def _live_shaped_stub():
    """A stub replaying exactly what the three live listings return today."""
    return _StubScraper(
        [
            CARD_TREE.read_text(encoding="utf-8"),
            SEARCH_POKEMON.read_text(encoding="utf-8"),
            "[]",  # search=one+piece: this shop sells none
        ]
    )


# --- parsing ---------------------------------------------------------------


def test_fixtures_parse_to_expected_counts():
    assert len(_parse(CARD_TREE)) == 58
    assert len(_parse(SEARCH_POKEMON)) == 11


def test_every_product_has_required_fields():
    for p in _parse(CARD_TREE) + _parse(SEARCH_POKEMON):
        assert p.id and p.name and p.url
        assert p.url.startswith("https://shop.lemaitredejeux.ch/produit/")
        assert p.availability is not Availability.UNKNOWN


def test_names_are_html_unescaped():
    """The Store API escapes names (&#8211;, &rsquo;, &amp;); none may leak."""
    for p in _parse(CARD_TREE) + _parse(SEARCH_POKEMON):
        assert "&#" not in p.name
        assert "&amp;" not in p.name
        assert "&rsquo;" not in p.name


def test_in_stock_product_on_sale_uses_chf_and_the_sale_price():
    """id 24042: prices.price 4990 (regular_price 5990) -> the discounted one."""
    p = next(p for p in _parse(CARD_TREE) if p.id == "24042")
    assert p.name == "Pokémon : Collection Premium Méga‑Amphinobi‑ex FR"
    assert p.url == (
        "https://shop.lemaitredejeux.ch/produit/"
        "pokemon-collection-premium-mega-amphinobi-ex-fr/"
    )
    assert p.price == "49.90 CHF"
    assert p.category == "Pokemon"
    assert p.availability is Availability.IN_STOCK
    assert p.release is None
    assert p.image_url == (
        "https://shop.lemaitredejeux.ch/wp-content/uploads/2026/07/"
        "pokemon-collection-premium-megaamphinobiex-196214141964.png"
    )


def test_price_is_parsed_as_chf_by_deal_detection():
    """The literal 'CHF' is what routes the item to the Swiss thresholds."""
    from scraper.deals import parse_price

    p = next(p for p in _parse(CARD_TREE) if p.id == "24042")
    assert parse_price(p.price) == (49.90, "CHF")


def test_out_of_stock_product():
    """id 23688: 'Bientôt de retour' — sold-out items stay in the catalogue."""
    p = next(p for p in _parse(CARD_TREE) if p.id == "23688")
    assert p.name == "Pokemon EV10 : Rivalités destinées display FR"
    assert p.price == "269.90 CHF"
    assert p.availability is Availability.OUT_OF_STOCK


def test_uncategorized_product_is_only_in_the_search_listing():
    """id 21949 carries "categories": [] — no category query can see it."""
    assert "21949" not in {p.id for p in _parse(CARD_TREE)}
    p = next(p for p in _parse(SEARCH_POKEMON) if p.id == "21949")
    assert p.name == "Pokémon : EV10.5 – Tripack Flamme Blanche FR"
    assert p.category == ""
    assert p.price == "22.90 CHF"
    assert p.availability is Availability.OUT_OF_STOCK
    # The name alone still carries the game, which is why this works at all.
    assert filters.detect_game(p.name, config.GAME_KEYWORDS) is Game.POKEMON


def test_item_without_id_is_skipped():
    scraper = LeMaitreDeJeux(http=None)
    assert scraper._parse_item({"name": "Pokémon – Display"}) is None


def test_missing_price_yields_none():
    scraper = LeMaitreDeJeux(http=None)
    p = scraper._parse_item(
        {
            "id": 44,
            "name": "Carte cadeau",
            "permalink": "https://shop.lemaitredejeux.ch/produit/carte-cadeau/",
            "prices": {"price": "0", "currency_minor_unit": 2, "currency_code": "CHF"},
            "is_in_stock": True,
        }
    )
    assert p is not None
    assert p.price is None


def test_backorder_is_a_preorder():
    """No product uses it today; enabling backorders is how this shop would
    most plausibly open a pre-order, so it must not read as "En stock"."""
    scraper = LeMaitreDeJeux(http=None)
    p = scraper._parse_item(
        {
            "id": 43,
            "name": "Pokémon – Coffret sur commande",
            "permalink": "https://shop.lemaitredejeux.ch/produit/coffret/",
            "prices": {"price": "2500", "currency_minor_unit": 2, "currency_code": "CHF"},
            "is_in_stock": False,
            "is_on_backorder": True,
        }
    )
    assert p is not None
    assert p.availability is Availability.PREORDER


def test_backorder_wins_over_in_stock():
    """A backordered WooCommerce item also reports is_in_stock: True."""
    scraper = LeMaitreDeJeux(http=None)
    p = scraper._parse_item(
        {
            "id": 46,
            "name": "Pokémon – Display en précommande",
            "permalink": "https://shop.lemaitredejeux.ch/produit/display/",
            "prices": {"price": "20000", "currency_minor_unit": 2, "currency_code": "CHF"},
            "is_in_stock": True,
            "is_on_backorder": True,
        }
    )
    assert p is not None
    assert p.availability is Availability.PREORDER


# --- what the engine keeps -------------------------------------------------


def test_engine_keeps_only_pokemon_and_one_piece():
    """The scraper yields the whole card tree; config.KEYWORDS does the filtering."""
    products = list(_live_shaped_stub().fetch())
    tracked = [
        p
        for p in products
        if filters.is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(tracked) == 11  # 10 in the pokemon category + the uncategorized one
    assert all(
        filters.detect_game(f"{p.name} {p.category}", config.GAME_KEYWORDS)
        is Game.POKEMON
        for p in tracked
    )
    # Magic / Yu-Gi-Oh / Flesh & Blood / Lorcana are fetched but not tracked.
    assert len(products) > len(tracked)


def test_import_titles_are_not_read_as_french():
    """The shop tags imports 'EN' in the title — the French-only channels rely on it."""
    p = next(p for p in _parse(CARD_TREE) if p.id == "23690")
    assert p.name.endswith("display EN")
    assert filters.is_french_product(p) is False
    fr = next(p for p in _parse(CARD_TREE) if p.id == "23688")
    assert filters.is_french_product(fr) is True


# --- fetch() ---------------------------------------------------------------


def test_fetch_costs_three_requests_and_dedupes():
    scraper = _live_shaped_stub()
    products = list(scraper.fetch())
    assert len(scraper.urls) == len(LISTINGS) == 3
    # 58 in the card tree + only the uncategorized search hit, counted once.
    assert len(products) == 59
    assert len({p.id for p in products}) == 59
    assert "21949" in {p.id for p in products}


def test_fetch_requests_images_whole_and_pins_the_ordering():
    scraper = _live_shaped_stub()
    list(scraper.fetch())
    for url in scraper.urls:
        # `_fields=images.src` is accepted and silently empties every image.
        assert "images," in url or url.endswith("images")
        assert "images.src" not in url
        assert "orderby=id&order=asc" in url
        assert f"per_page={PAGE_SIZE}" in url
    assert "category=jeux-de-cartes" in scraper.urls[0]
    assert "search=pokemon" in scraper.urls[1]
    assert "search=one+piece" in scraper.urls[2]


def test_fetch_raises_on_non_json_body():
    scraper = _StubScraper(["<html>Just a moment...</html>"])
    with pytest.raises(ValueError, match="non-JSON"):
        list(scraper.fetch())


def test_fetch_raises_on_non_array_body():
    scraper = _StubScraper(['{"code":"rest_invalid_param"}'])
    with pytest.raises(ValueError, match="expected a JSON array"):
        list(scraper.fetch())


def test_fetch_raises_on_empty_card_tree():
    """58 products live: an empty first page is a broken query, not a state."""
    scraper = _StubScraper(["[]"])
    with pytest.raises(ValueError, match="empty catalogue"):
        list(scraper.fetch())


def test_fetch_tolerates_an_empty_one_piece_search():
    """The shop legitimately sells zero One Piece products."""
    scraper = _live_shaped_stub()
    assert len(list(scraper.fetch())) == 59
    assert scraper.bodies[2] == "[]"


def test_fetch_raises_on_an_empty_pokemon_search():
    """That listing is the only path to the shop's uncategorized products, so
    an empty one is a broken search rather than a shop with no Pokémon."""
    scraper = _StubScraper([CARD_TREE.read_text(encoding="utf-8"), "[]"])
    with pytest.raises(ValueError, match="empty catalogue"):
        list(scraper.fetch())


def test_fetch_paginates_until_a_short_page():
    def page(ids):
        return json.dumps(
            [
                {
                    "id": i,
                    "name": "Pokémon – Booster",
                    "permalink": "https://shop.lemaitredejeux.ch/produit/p/",
                    "prices": {"price": "500", "currency_minor_unit": 2},
                    "is_in_stock": True,
                }
                for i in ids
            ]
        )

    # 1-based: id 0 is falsy and _parse_item skips it. The third body is the
    # search=pokemon listing, which may not be empty (see LISTINGS); its one
    # product is a duplicate of the first page's, so it changes no count.
    scraper = _StubScraper(
        [
            page(range(1, PAGE_SIZE + 1)),
            page(range(PAGE_SIZE + 1, PAGE_SIZE + 4)),
            page([1]),
            "[]",
        ]
    )
    assert len(list(scraper.fetch())) == PAGE_SIZE + 3
    assert "page=2" in scraper.urls[1]
    assert "search=pokemon" in scraper.urls[2]  # the next listing starts after


def test_fetch_raises_when_page_cap_is_exhausted():
    """A feed that never shortens is truncation, not a complete catalogue."""
    full_page = json.dumps(
        [
            {
                "id": i,
                "name": "Pokémon – Booster",
                "permalink": "https://shop.lemaitredejeux.ch/produit/p/",
                "prices": {"price": "500", "currency_minor_unit": 2},
                "is_in_stock": True,
            }
            for i in range(1, PAGE_SIZE + 1)
        ]
    )
    scraper = _StubScraper([full_page] * MAX_PAGES)
    with pytest.raises(ValueError, match="page cap"):
        list(scraper.fetch())


def test_site_is_enabled():
    assert "lemaitredejeux" in config.SITES

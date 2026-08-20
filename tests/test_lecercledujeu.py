import json
from collections import Counter
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from scraper.woocommerce import MAX_PAGES, PAGE_SIZE
from sites.lecercledujeu import LeCercleDuJeu

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
COMBINED = FIXTURES / "lecercledujeu_pokemon_one_piece.json"


def _load() -> list[dict]:
    return json.loads(COMBINED.read_text(encoding="utf-8"))


def _parse():
    scraper = LeCercleDuJeu(http=None)  # _parse_item doesn't touch the network
    return [p for raw in _load() if (p := scraper._parse_item(raw)) is not None]


def test_fixture_parses_to_expected_counts():
    products = _parse()
    assert len(products) == 25
    counts = Counter(p.game for p in products)
    assert counts[Game.POKEMON] == 19
    assert counts[Game.ONE_PIECE] == 6


def test_no_duplicate_ids():
    products = _parse()
    ids = {p.id for p in products}
    assert len(ids) == len(products)


def test_every_product_has_required_fields():
    for p in _parse():
        assert p.id and p.name and p.url
        assert p.url.startswith("https://lecercledujeu.fr/")
        assert p.availability is not Availability.UNKNOWN


def test_preorder_product_fields():
    """id 1751509: add_to_cart.text 'Précommandez maintenant' -> PREORDER."""
    p = next(p for p in _parse() if p.id == "1751509")
    assert p.name == (
        "Pokémon – Coffret Illustration – Premiers partenaires – Série 3 "
        "(3 boosters + 1 booster promo – FR)"
    )
    assert p.url == (
        "https://lecercledujeu.fr/"
        "pokemon-coffret-illustration-premiers-partenaires-serie-3-3-boosters/"
    )
    assert p.game == Game.POKEMON
    assert p.category == "Jeux de cartes à collectionner, Pokémon"
    # The *sale* price (regular_price is 28,50 €), which is the one to alert on.
    assert p.price == "27,50 €"
    assert p.availability == Availability.PREORDER
    assert p.release is None
    assert p.image_url == (
        "https://lecercledujeu.fr/wp-content/uploads/2026/07/"
        "coffret-pokemon-serie-3-premiers-partenaires-"
        "rqhnmldxba3xlgtuybs5h90wxdt62b46pvnj0sw77s.jpg"
    )


def test_exactly_two_preorders_in_fixture():
    preorders = {p.id for p in _parse() if p.availability is Availability.PREORDER}
    assert preorders == {"1751509", "1751506"}


def test_in_stock_product_on_sale():
    """id 17231: 'Ajouter au panier' + is_in_stock -> IN_STOCK, discounted price."""
    p = next(p for p in _parse() if p.id == "17231")
    assert p.name == "Pokémon : Pokémon Trading Card Game Classic EN"
    assert p.game == Game.POKEMON
    # prices.price is 35960 (minor units); regular_price is 44950.
    assert p.price == "359,60 €"
    assert p.availability == Availability.IN_STOCK


def test_multi_category_product_keeps_game_signal():
    """id 59244: the game category is last — joining all names must keep it."""
    p = next(p for p in _parse() if p.id == "59244")
    assert p.name == "One Piece Card Game – Official Dice and Dice Case"
    assert p.game == Game.ONE_PIECE
    assert p.category == (
        "Accessoires, Dés, Jeux de cartes à collectionner, One Piece (TCG)"
    )
    assert p.availability == Availability.IN_STOCK


def test_names_are_html_unescaped():
    """The Store API escapes names (&#8211;, &rsquo;); nothing may leak through."""
    for p in _parse():
        assert "&#" not in p.name
        assert "&amp;" not in p.name
        assert "&rsquo;" not in p.name


def test_item_without_target_game_is_skipped():
    scraper = LeCercleDuJeu(http=None)
    assert scraper._parse_item(
        {
            "id": 999,
            "name": "Magic The Gathering – Display",
            "permalink": "https://lecercledujeu.fr/mtg-display/",
            "categories": [{"slug": "magic-the-gathering", "name": "Magic The Gathering"}],
            "prices": {"price": "1000", "currency_minor_unit": 2},
            "is_in_stock": True,
        }
    ) is None


def test_item_without_id_is_skipped():
    scraper = LeCercleDuJeu(http=None)
    assert scraper._parse_item(
        {
            "name": "Pokémon – Display",
            "categories": [{"slug": "pokemon", "name": "Pokémon"}],
        }
    ) is None


def test_out_of_stock_is_mapped_defensively():
    """The store hides sold-out items, but the branch must still be correct."""
    scraper = LeCercleDuJeu(http=None)
    p = scraper._parse_item(
        {
            "id": 42,
            "name": "Pokémon – Display épuisé",
            "permalink": "https://lecercledujeu.fr/display-epuise/",
            "categories": [{"slug": "pokemon", "name": "Pokémon"}],
            "prices": {"price": "9999", "currency_minor_unit": 2},
            "is_in_stock": False,
            "add_to_cart": {"text": "Lire la suite"},
        }
    )
    assert p is not None
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "99,99 €"


def test_backorder_is_orderable():
    """'Disponible sur commande' is buyable now -> IN_STOCK, not PREORDER."""
    scraper = LeCercleDuJeu(http=None)
    p = scraper._parse_item(
        {
            "id": 43,
            "name": "Pokémon – Coffret sur commande",
            "permalink": "https://lecercledujeu.fr/coffret-sur-commande/",
            "categories": [{"slug": "pokemon", "name": "Pokémon"}],
            "prices": {"price": "2500", "currency_minor_unit": 2},
            "is_in_stock": True,
            "is_on_backorder": True,
            "stock_availability": {
                "text": "Disponible sur commande",
                "class": "available-on-backorder",
            },
            "add_to_cart": {"text": "Ajouter au panier"},
        }
    )
    assert p is not None
    assert p.availability == Availability.IN_STOCK


def test_preorder_without_stock_is_coming_soon():
    """A pre-order button on an item with no stock is announced, not orderable."""
    scraper = LeCercleDuJeu(http=None)
    p = scraper._parse_item(
        {
            "id": 45,
            "name": "Pokémon – Display épuisé en précommande",
            "permalink": "https://lecercledujeu.fr/display-preco/",
            "categories": [{"slug": "pokemon", "name": "Pokémon"}],
            "prices": {"price": "10000", "currency_minor_unit": 2},
            "is_in_stock": False,
            "add_to_cart": {"text": "Précommandez maintenant"},
        }
    )
    assert p is not None
    assert p.availability == Availability.COMING_SOON


# --- fetch() must return the whole catalogue or raise ----------------------
# The scraper sets absence_means_unavailable, so a silently-truncated response
# would mark the shortfall OUT_OF_STOCK and alert the lot as BACK_IN_STOCK on
# the next run. Each guard below is what stops that.


class _StubScraper(LeCercleDuJeu):
    """LeCercleDuJeu with ``get`` stubbed to return canned page bodies."""

    def __init__(self, bodies):
        super().__init__(http=None)
        self.bodies = bodies
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies[len(self.urls) - 1]


def test_declares_absence_means_unavailable():
    assert LeCercleDuJeu.absence_means_unavailable is True


def test_fetch_raises_on_non_json_body():
    scraper = _StubScraper(["<html>Just a moment...</html>"])
    with pytest.raises(ValueError, match="non-JSON"):
        list(scraper.fetch())


def test_fetch_raises_on_non_array_body():
    scraper = _StubScraper(['{"code":"rest_invalid_param"}'])
    with pytest.raises(ValueError, match="expected a JSON array"):
        list(scraper.fetch())


def test_fetch_raises_on_empty_first_page():
    scraper = _StubScraper(["[]"])
    with pytest.raises(ValueError, match="empty catalogue"):
        list(scraper.fetch())


def test_fetch_stops_cleanly_on_short_page():
    scraper = _StubScraper([COMBINED.read_text(encoding="utf-8")])
    assert len(list(scraper.fetch())) == 25
    assert len(scraper.urls) == 1  # one request per run


def test_fetch_raises_when_page_cap_is_exhausted():
    """A feed that never shortens is truncation, not a complete catalogue."""
    full_page = json.dumps(
        [
            {
                "id": i,
                "name": "Pokémon – Booster",
                "permalink": "https://lecercledujeu.fr/p/",
                "categories": [{"slug": "pokemon", "name": "Pokémon"}],
                "prices": {"price": "500", "currency_minor_unit": 2},
                "is_in_stock": True,
            }
            for i in range(1, PAGE_SIZE + 1)
        ]
    )
    scraper = _StubScraper([full_page] * MAX_PAGES)
    with pytest.raises(ValueError, match="page cap"):
        list(scraper.fetch())


def test_fetch_paginates_until_a_short_page():
    def page(ids):
        return json.dumps(
            [
                {
                    "id": i,
                    "name": "Pokémon – Booster",
                    "permalink": "https://lecercledujeu.fr/p/",
                    "categories": [{"slug": "pokemon", "name": "Pokémon"}],
                    "prices": {"price": "500", "currency_minor_unit": 2},
                    "is_in_stock": True,
                }
                for i in ids
            ]
        )

    # 1-based: id 0 is falsy and _parse_item skips it (see test_item_without_id).
    scraper = _StubScraper(
        [page(range(1, PAGE_SIZE + 1)), page(range(PAGE_SIZE + 1, PAGE_SIZE + 4))]
    )
    assert len(list(scraper.fetch())) == PAGE_SIZE + 3
    assert len(scraper.urls) == 2
    assert "page=2" in scraper.urls[1]


def test_missing_price_yields_none():
    scraper = LeCercleDuJeu(http=None)
    p = scraper._parse_item(
        {
            "id": 44,
            "name": "Pokémon – Produit sans prix",
            "permalink": "https://lecercledujeu.fr/sans-prix/",
            "categories": [{"slug": "pokemon", "name": "Pokémon"}],
            "prices": {"price": "0", "currency_minor_unit": 2},
            "is_in_stock": True,
        }
    )
    assert p is not None
    assert p.price is None

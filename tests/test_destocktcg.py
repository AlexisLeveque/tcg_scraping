from pathlib import Path

import pytest

from scraper import diff
from scraper.models import Availability
from sites.destocktcg import MAX_PAGES, DestockTCG

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(filename: str, category: str):
    scraper = DestockTCG(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup((FIXTURES / filename).read_text(encoding="utf-8"))
    return [
        p
        for block in soup.select("article.product-item-list")
        if (p := scraper._parse_block(block, category)) is not None
    ]


def _parse_pokemon_page1():
    return _parse_fixture("destocktcg.html", "Pokémon")


def _parse_pokemon_page2():
    return _parse_fixture("destocktcg_pokemon_p2.html", "Pokémon")


def _parse_one_piece():
    return _parse_fixture("destocktcg_one_piece.html", "One Piece")


def test_parses_all_products_on_pokemon_page1():
    assert len(_parse_pokemon_page1()) == 52


def test_parses_all_products_on_pokemon_page2():
    assert len(_parse_pokemon_page2()) == 52


def test_parses_all_products_on_one_piece_page():
    assert len(_parse_one_piece()) == 33


def test_in_stock_product_uses_data_product_id_not_positional_dom_id():
    """Regression: the id must come from data-product-id, not product-item-info_N."""
    p = next(p for p in _parse_pokemon_page1() if p.id == "768")
    assert p.name == "1 Protection Plastique pour Coffret Dresseur d'Elite - Anti-UV, Rayures"
    assert p.url == (
        "https://www.destocktcg.fr/product/"
        "1-protection-etb-pokemon-coffret-dresseur-delite-anti-uv-rayures-768"
    )
    assert p.price == "3,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.image_url == (
        "https://www.destocktcg.fr/assets/uploads/products/"
        "1-protection-etb-pokemon-coffret-dresseur-delite-anti-uv-rayures-67b4e3a7042a6.jpg"
    )


def test_promo_price_uses_discounted_span_not_crossed_out_base():
    p = next(p for p in _parse_pokemon_page1() if p.id == "769")
    assert p.name == "12 Protections Plastiques pour Coffret Dresseur d'Elite - Anti-UV, Rayures"
    assert p.price == "29,90 €"
    assert p.availability == Availability.IN_STOCK


def test_coming_soon_preorder_with_placeholder_zero_price():
    """precommande badge + "0 €" placeholder -> COMING_SOON, not PREORDER.

    The placeholder drives availability but must NOT be emitted as the price:
    diff._has_price("0 €") is True, so passing it on would make the moment the
    pre-order gets a real price a suppressed PRICE_CHANGED (a "rise") instead of
    the PRICE_APPEARED that should alert.
    """
    p = next(p for p in _parse_pokemon_page1() if p.id == "1750")
    assert p.name == "30e Anniversaire - Coffret Dresseur d'Élite ETB - Pokémon - FR"
    assert p.price is None
    assert p.availability == Availability.COMING_SOON
    assert p.category == "Pokémon"


def test_out_of_stock_reassort_badge_on_pokemon_listing():
    p = next(p for p in _parse_pokemon_page1() if p.id == "1658")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon"


def test_out_of_stock_reassort_badge_on_one_piece_listing():
    p = next(p for p in _parse_one_piece() if p.id == "1712")
    assert p.name == "One Piece CG - The Time Of Battle - EN - Display de 24 Boosters - [OP-16]"
    assert p.price == "179,90 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "One Piece"


def test_ids_are_unique_within_a_listing_page():
    products = _parse_pokemon_page1()
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids))


def test_zero_price_placeholder_never_reaches_diff_as_a_price():
    """Every COMING_SOON pre-order must carry price=None, not the "0 €" text."""
    products = _parse_pokemon_page1() + _parse_one_piece()
    coming = [p for p in products if p.availability == Availability.COMING_SOON]
    assert coming, "fixture should contain COMING_SOON pre-orders"
    assert all(p.price is None for p in coming)
    assert all(not diff._has_price(p.price) for p in coming)


class _StubHttp:
    """Serves a fixture per page number and counts requests."""

    def __init__(self, pages: dict[int, str]):
        self.pages = pages
        self.urls: list[str] = []

    def get_text(self, url: str, **kwargs) -> str:
        self.urls.append(url)
        page = int(url.split("page=")[1]) if "page=" in url else 1
        # Mimic the live site: an out-of-range page is CLAMPED, not empty —
        # it answers 200 with page 1's products and still renders the
        # "Page suivante" link (verified against ?page=99).
        return self.pages.get(page, self.pages[1])


def _listing(pages: dict[int, str]) -> tuple[list, _StubHttp]:
    http = _StubHttp(pages)
    scraper = DestockTCG(http=http)
    products = list(scraper._scrape_listing("Pokémon", "https://www.destocktcg.fr/x/"))
    return products, http


def test_pagination_follows_next_link_and_stops_on_the_last_page():
    pages = {
        1: (FIXTURES / "destocktcg.html").read_text(encoding="utf-8"),
        2: (FIXTURES / "destocktcg_pokemon_p2.html").read_text(encoding="utf-8"),
        # One Piece page 1 is the only fixture with no "Page suivante" link.
        3: (FIXTURES / "destocktcg_one_piece.html").read_text(encoding="utf-8"),
    }
    products, http = _listing(pages)
    assert len(products) == 52 + 52 + 33
    assert http.urls == [
        "https://www.destocktcg.fr/x/",
        "https://www.destocktcg.fr/x/?page=2",
        "https://www.destocktcg.fr/x/?page=3",
    ]


def test_pagination_is_bounded_when_the_site_clamps_out_of_range_pages():
    """Regression: ?page=N past the end serves page 1 *with* a next link.

    Without MAX_PAGES neither stop condition can ever fire and the loop spins
    forever, re-fetching page 1 every 5 minutes under cron.
    """
    page1 = (FIXTURES / "destocktcg.html").read_text(encoding="utf-8")
    products, http = _listing({1: page1})  # every page clamps back to page 1
    assert len(http.urls) == MAX_PAGES
    assert len(products) == 52 * MAX_PAGES


def test_empty_first_page_raises_so_the_alarm_fires():
    """A stale listing URL must not silently yield zero products."""
    with pytest.raises(ValueError, match="no products on the first page"):
        _listing({1: "<html><body>nothing here</body></html>"})

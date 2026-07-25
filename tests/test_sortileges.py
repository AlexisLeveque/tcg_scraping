from pathlib import Path

from scraper.models import Availability, Game
from sites.sortileges import Sortileges

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sortileges.html"

EMPTY_GRID_HTML = """
<html><body>
<section id="o_wsale_products_grid" class="o_wsale_products_grid_table">
    <p>Aucun produit défini dans cette catégorie.</p>
</section>
</body></html>
"""

# Odoo puts title="Suivant" on the icon span inside the anchor, and renders the
# control as a disabled anchor with no href once there is no next page.
PAGER_HTML = """
<ul class="pagination">
  <li class="page-item"><a href="/shop/category/cartes-414/page/2" class="page-link">2</a></li>
  <li class="page-item"><a href="/shop/category/cartes-414/page/2" class="page-link">
    <span class="fa fa-chevron-right" title="Suivant"></span></a></li>
</ul>
"""

LAST_PAGE_PAGER_HTML = """
<ul class="pagination">
  <li class="page-item active"><a href="/shop/category/cartes-414/page/7" class="page-link">7</a></li>
  <li class="page-item disabled"><a class="page-link">
    <span class="fa fa-chevron-right" title="Suivant"></span></a></li>
</ul>
"""


def _parse_fixture(game=Game.POKEMON):
    scraper = Sortileges(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("div.oe_product")
        if (p := scraper._parse_block(block, game)) is not None
    ]


class FakeHttp:
    """Serves canned HTML per URL and records the request order."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages
        self.requested: list[str] = []

    def get_text(self, url: str, **kwargs) -> str:
        self.requested.append(url)
        return self.pages[url]


def test_parses_all_pokemon_products():
    products = _parse_fixture()
    assert len(products) == 6


def test_booster_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "79405")
    assert p.name == "Pokémon - Booster ME04 Chaos Ascendant"
    assert p.price == "6,60 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.url == (
        "https://www.sortileges.fr/shop/"
        "boostchaosascendant-pokemon-booster-me04-chaos-ascendant-79405?category=417"
    )
    assert p.image_url.startswith("https://www.sortileges.fr/web/image/product.template/79405/")


def test_product_without_quick_add_link_is_out_of_stock():
    """Products 78495 and 78445 are priced but carry no <a.a-submit> quick-add
    link — Odoo hides it when the item can't be added to the cart, which is this
    store's only per-product stock signal (see the module docstring)."""
    products = {p.id: p for p in _parse_fixture()}
    assert products["78495"].price == "38,90 €"
    assert products["78495"].availability == Availability.OUT_OF_STOCK
    assert products["78445"].availability == Availability.OUT_OF_STOCK


def test_priced_products_with_quick_add_are_in_stock():
    in_stock = [p for p in _parse_fixture() if p.availability == Availability.IN_STOCK]
    assert {p.id for p in in_stock} == {"79405", "79239", "78447", "78446"}
    assert all(p.price is not None for p in in_stock)


def test_one_piece_listing_sets_game_explicitly():
    for p in _parse_fixture(Game.ONE_PIECE):
        assert p.game == Game.ONE_PIECE
        assert p.category == "One Piece"


def test_empty_category_yields_no_products():
    """The One Piece category is empty today — fetch must yield nothing, not error."""
    scraper = Sortileges(http=None)
    scraper.http = FakeHttp({url: EMPTY_GRID_HTML for url, _ in _listing_urls(scraper)})
    assert list(scraper.fetch()) == []


def test_fetch_makes_one_request_per_game():
    scraper = Sortileges(http=None)
    http = FakeHttp({url: FIXTURE.read_bytes().decode("utf-8") for url, _ in _listing_urls(scraper)})
    scraper.http = http
    products = list(scraper.fetch())
    assert len(http.requested) == 2
    assert all("ppg=500" in url for url in http.requested)
    # Both listings serve the Pokémon fixture here, so each game yields its 6.
    assert len(products) == 12


def _listing_urls(scraper):
    return [(scraper.absolute(path), game) for path, game in scraper._listings]


def test_next_page_url_follows_pager_and_keeps_page_size():
    scraper = Sortileges(http=None)
    url = scraper._next_page_url(scraper.soup(PAGER_HTML))
    assert url == "https://www.sortileges.fr/shop/category/cartes-414/page/2?ppg=500"


def test_next_page_url_is_none_on_last_page():
    """The disabled last-page control has no href — must not raise."""
    scraper = Sortileges(http=None)
    assert scraper._next_page_url(scraper.soup(LAST_PAGE_PAGER_HTML)) is None

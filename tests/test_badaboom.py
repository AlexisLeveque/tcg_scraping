from pathlib import Path

from scraper.models import Availability, Game
from sites.badaboom import MAX_PAGES, PAGE_SIZE, Badaboom

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "badaboom.html"


def _parse_fixture():
    scraper = Badaboom(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("div.liste_produits_produits_v16_article")
        if (p := scraper._parse_block(block, Game.POKEMON, "Pokémon")) is not None
    ]


def test_parses_all_products_on_page():
    # The fixture (Pokémon category, nb_per_page=100) carries 15 product blocks.
    products = _parse_fixture()
    assert len(products) == 15


def test_in_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "5571")
    assert p.name == "Pokémon – Coffret Collection Premium Méga-Amphinobi"
    assert p.price == "50.00 €"  # decimal point, not comma
    assert p.availability == Availability.IN_STOCK
    assert p.release is None
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.url == (
        "https://www.badaboom-jeux.fr/"
        "pokemoncoffretcollectionpremiummegaamphinobi-xml-471_445-5571.html"
    )
    assert p.image_url == (
        "https://www.badaboom-jeux.fr/images/imagecache/215x300/webp/"
        "Coffret-Collection-Premium-Mega-Amphinobi-ex-POKPREJUI26.webp"
    )


def test_out_of_stock_product_fields():
    p = next(p for p in _parse_fixture() if p.id == "4863")
    assert p.name == "Pokémon EV09 : Écarlate et Violet – Aventures ensemble - Booster"
    assert p.price == "6.20 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_category_carries_game_for_titles_with_no_game_keyword():
    # "Pokébox Méga-Dracolosse-ex – Méga Forces" has no "pokemon" keyword in the
    # title, so filters.is_target relies on `category` (never `game`) to keep it.
    p = next(p for p in _parse_fixture() if p.id == "5744")
    assert "pokemon" not in p.name.lower()
    assert p.category == "Pokémon"
    assert p.game == Game.POKEMON


class _FakeHttp:
    """Serves a canned page per request and records every URL fetched."""

    def __init__(self, pages):
        self._pages = pages
        self.urls = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        # Default to the last page so an over-long loop keeps getting *something*
        # (that is what lets the runaway test actually run away if the cap breaks).
        return self._pages[min(len(self.urls) - 1, len(self._pages) - 1)]


def _listing_html(n_blocks, total=None, start_id=1):
    """Build a listing page with `n_blocks` product blocks."""
    header = (
        f'<div class="page_liste_produits_nb_articles">Nombre de produits : {total}</div>'
        if total is not None
        else ""
    )
    blocks = "".join(
        f'<div class="liste_produits_produits_v16_article">'
        f'<a class="titreproduitliste" href="/x-xml-471_445-{start_id + i}.html">P{start_id + i}</a>'
        f'<span class="prix">1.00 €</span>'
        f'<div class="boxe_la_stock"><div class="la_stock_yes">En stock</div></div>'
        f"</div>"
        for i in range(n_blocks)
    )
    return f"<html><body>{header}{blocks}</body></html>"


def _fetch_one_listing(http):
    scraper = Badaboom(http=http)
    url, game, category = ("https://example.test/listing.html", Game.POKEMON, "Pokémon")
    return list(scraper._scrape_listing(url, game, category))


def test_short_page_stops_after_one_request():
    # The live case: 15 products, far under PAGE_SIZE, so one request is enough.
    http = _FakeHttp([_listing_html(15, total=15)])
    products = _fetch_one_listing(http)
    assert len(products) == 15
    assert len(http.urls) == 1
    assert "nb_per_page=100" in http.urls[0]
    assert "&page=" not in http.urls[0]


def test_full_page_advances_then_stops_on_short_page():
    http = _FakeHttp(
        [
            _listing_html(PAGE_SIZE, total=PAGE_SIZE + 5, start_id=1),
            _listing_html(5, total=PAGE_SIZE + 5, start_id=PAGE_SIZE + 1),
        ]
    )
    products = _fetch_one_listing(http)
    assert len(products) == PAGE_SIZE + 5
    assert len(http.urls) == 2
    assert http.urls[1].endswith("&page=2")


def test_clamped_page_param_cannot_loop_forever_or_duplicate():
    # The failure the page cap exists for: the platform ignores `page` and
    # re-serves a full page 1 every time. Without the cap + id dedup this
    # yields duplicates forever and hangs the run behind the cron flock.
    http = _FakeHttp([_listing_html(PAGE_SIZE, total=10**6)])
    products = _fetch_one_listing(http)
    assert len(http.urls) == MAX_PAGES
    assert len(products) == PAGE_SIZE
    assert len({p.id for p in products}) == len(products)


def test_total_header_stops_the_loop():
    # A full page whose header says that is the whole catalogue: stop without
    # spending a second request.
    http = _FakeHttp([_listing_html(PAGE_SIZE, total=PAGE_SIZE)])
    products = _fetch_one_listing(http)
    assert len(products) == PAGE_SIZE
    assert len(http.urls) == 1


def test_missing_total_header_still_terminates():
    # No "Nombre de produits" node at all - the short-page rule alone must stop it.
    http = _FakeHttp([_listing_html(3)])
    products = _fetch_one_listing(http)
    assert len(products) == 3
    assert len(http.urls) == 1

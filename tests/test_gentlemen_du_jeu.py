from pathlib import Path

from scraper.models import Availability
from sites.gentlemen_du_jeu import GentlemenDuJeu

FIXTURE_POKEMON = (
    Path(__file__).resolve().parent.parent / "fixtures" / "gentlemen_du_jeu.html"
)
FIXTURE_ONE_PIECE = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "gentlemen_du_jeu_one_piece.html"
)


def _parse_fixture(path: Path, category: str):
    scraper = GentlemenDuJeu(http=None)  # _parse_block doesn't touch the network
    # Server sends plain UTF-8 (unlike UltraJeux's ISO-8859-1); still read
    # bytes and let BeautifulSoup sniff, per repo convention.
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("article.product-miniature")
        if (p := scraper._parse_block(block, category)) is not None
    ]


def _parse_pokemon():
    return _parse_fixture(FIXTURE_POKEMON, "Pokémon")


def _parse_one_piece():
    return _parse_fixture(FIXTURE_ONE_PIECE, "One Piece")


def test_parses_all_products_pokemon():
    products = _parse_pokemon()
    assert len(products) == 35


def test_parses_all_products_one_piece():
    products = _parse_one_piece()
    assert len(products) == 12


def test_in_stock_product_no_badge():
    """No availability badge + a price + form cart maps to IN_STOCK."""
    p = next(p for p in _parse_pokemon() if p.id == "12387")
    assert p.name == "Pokémon ME01 : Kit Avant-Première - Méga Evolution"
    assert p.price == "64,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.url == (
        "https://lesgentlemendujeu.com/pokemon-me01-mega-evolution/"
        "12387-pokemon-me01-kit-avant-premiere-mega-evolution-0196214115002.html"
    )


def test_preorder_product_with_allow_oosp_badge():
    """'Précommande' badge + product-unavailable-allow-oosp class -> PREORDER."""
    p = next(p for p in _parse_pokemon() if p.id == "12351")
    assert p.name == "Pokémon ME05 : Display 36 boosters Nuit Noire"
    assert p.price == "229,90 €"
    assert p.availability == Availability.PREORDER
    assert p.release == (
        "Retraits en magasin et expéditions pour réception à partir de "
        "vendredi 17 Juillet"
    )
    assert p.image_url == (
        "https://lesgentlemendujeu.com/20901-home_default/"
        "pokemon-me05-display-36-boosters-nuit-noire.jpg"
    )


def test_out_of_stock_product():
    """'Rupture de stock' badge (no -allow-oosp) -> OUT_OF_STOCK."""
    p = next(p for p in _parse_pokemon() if p.id == "12350")
    assert p.name == "Pokémon ME05 : Coffret Dresseur d'Elite - ETB Nuit Noire"
    assert p.price == "89,90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_low_stock_badge_still_in_stock():
    """'Derniers articles en stock' badge -> IN_STOCK (still orderable)."""
    p = next(p for p in _parse_one_piece() if p.id == "12216")
    assert p.availability == Availability.IN_STOCK
    assert p.category == "One Piece"


def test_release_only_set_for_open_preorders():
    """The store's blurb starts with 'Précommande : <date>' on in-stock and
    sold-out items too, so release must be gated on availability: only open
    pre-orders carry it, never IN_STOCK / OUT_OF_STOCK products."""
    products = _parse_pokemon() + _parse_one_piece()
    preorders = [p for p in products if p.availability == Availability.PREORDER]
    assert preorders, "fixture should contain at least one open pre-order"
    for p in products:
        if p.availability == Availability.PREORDER:
            assert p.release, f"open pre-order {p.id} should carry a release date"
        else:
            assert p.release is None, (
                f"{p.availability.value} product {p.id} must not carry a release "
                f"(got {p.release!r})"
            )


def test_one_piece_out_of_stock():
    p = next(p for p in _parse_one_piece() if p.id == "12409")
    assert p.name == "One Piece : Display 24 Boosters OP16 - The Time of Battle (EN)"
    assert p.price == "199,90 €"
    assert p.availability == Availability.OUT_OF_STOCK


# --- pagination -----------------------------------------------------------
# The live categories fit on one page at resultsPerPage=100, so these exercise
# the real multi-page markup captured from the un-parameterized category (24
# products/page, 2 pages) on 2026-08-05. Without them nothing pins the
# next-link detection: a theme change would silently truncate a category that
# grows past 100 products rather than fail loudly.

FIXTURE_PAGINATION = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "gentlemen_du_jeu_pagination.html"
)


def _pagination_nav(page_id: str):
    scraper = GentlemenDuJeu(http=None)
    soup = scraper.soup(FIXTURE_PAGINATION.read_bytes())
    return scraper, soup.select_one(f"#{page_id}")


def test_next_link_found_when_a_further_page_exists():
    scraper, nav = _pagination_nav("page1")
    link = scraper._next_link(nav)
    assert link is not None, "page 1 of 2 must expose a next link"
    assert link["href"].endswith("?page=2")


def test_no_next_link_on_the_last_page():
    """The last page must end the loop.

    This theme omits the next anchor entirely on the last page, and puts
    `class="disabled"` on the *current page number* instead — so a selector
    that keyed on `.disabled` alone, or matched any `js-search-link`, would
    keep paging forever.
    """
    scraper, nav = _pagination_nav("page2")
    assert scraper._next_link(nav) is None


def test_next_link_ignores_a_disabled_anchor():
    """Other PrestaShop themes disable the next anchor in place rather than
    dropping it; such an anchor must not be followed."""
    scraper = GentlemenDuJeu(http=None)
    soup = scraper.soup(
        b'<nav class="pagination"><a class="next disabled" rel="next" '
        b'href="/31-pokemon?page=9">next</a></nav>'
    )
    assert scraper._next_link(soup) is None


def test_page_url_always_carries_the_page_size():
    """`resultsPerPage` is re-sent on every page: PrestaShop keeps it as a
    session-scoped preference and the theme's own next link omits it."""
    scraper = GentlemenDuJeu(http=None)
    base = "https://lesgentlemendujeu.com/31-pokemon"
    assert scraper._page_url(base, 1) == f"{base}?resultsPerPage=100"
    assert scraper._page_url(base, 3) == f"{base}?resultsPerPage=100&page=3"
    # The value Cloudflare 403s must never reappear.
    assert "99999" not in scraper._page_url(base, 1)


def _miniature(pid: str) -> str:
    return (
        f'<article class="product-miniature" data-id-product="{pid}">'
        f'<h2 class="product-title"><a href="/p/{pid}.html">Produit {pid}</a></h2>'
        f'<span class="product-price">9,90 €</span></article>'
    )


class _FakeHttp:
    """Serves canned pages and records every URL fetched."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get_text(self, url, **kwargs):
        self.calls.append(url)
        return self.pages(url, len(self.calls))


def test_fetch_stops_when_a_page_repeats_itself():
    """A clamping site must not burn the whole page cap.

    If an out-of-range `?page=N` were answered with the last page's products
    *and* a next link, the loop would page forever. The "no new ids" guard is
    what stops it — and no product may be yielded twice.
    """
    next_link = '<nav class="pagination"><a class="next" rel="next" href="?page=2"></a></nav>'
    body = _miniature("1") + _miniature("2") + next_link
    scraper = GentlemenDuJeu(http=_FakeHttp(lambda url, n: body))
    products = list(scraper.fetch())

    assert [p.id for p in products] == ["1", "2", "1", "2"], (
        "expected exactly one page of products per category, no repeats"
    )
    # 2 categories × (page 1 + the one repeat that reveals the clamp).
    assert len(scraper.http.calls) == 4, scraper.http.calls


def test_fetch_follows_a_genuine_second_page():
    """Coverage must not stop at page 1 when a real next page exists."""

    def pages(url, n):
        if "page=2" in url:
            return _miniature("3")  # last page: no next link
        return (
            _miniature("1")
            + _miniature("2")
            + '<nav class="pagination"><a class="next" rel="next" href="?page=2"></a></nav>'
        )

    scraper = GentlemenDuJeu(http=_FakeHttp(pages))
    products = list(scraper.fetch())

    assert [p.id for p in products] == ["1", "2", "3", "1", "2", "3"]
    assert scraper.http.calls[1].endswith("resultsPerPage=100&page=2")


def test_fetch_stops_on_an_empty_page():
    """An out-of-range page answers 200 with zero products (measured live)."""
    first = _miniature("1") + (
        '<nav class="pagination"><a class="next" rel="next" href="?page=2"></a></nav>'
    )
    scraper = GentlemenDuJeu(
        http=_FakeHttp(lambda url, n: "<div></div>" if "page=2" in url else first)
    )
    assert [p.id for p in scraper.fetch()] == ["1", "1"]
    assert len(scraper.http.calls) == 4

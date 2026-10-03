from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites import kyzuna as kyzuna_module
from sites.kyzuna import Kyzuna, is_excluded

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "kyzuna.html"


def _parse_fixture():
    scraper = Kyzuna(http=None)  # _parse_block doesn't touch the network
    # The page is UTF-8.  Read as bytes and let BeautifulSoup sniff the declared
    # charset — consistent with the project-wide encoding convention.
    soup = scraper.soup(FIXTURE.read_bytes())
    grid = soup.select_one("div.grid-cols-2")
    return [
        p
        for block in grid.select(":scope > div")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The fixture is the ?preorder=1 page with exactly 15 product cards.
    assert len(products) == 15


def test_first_product_fields():
    """First card: a standard PREORDER with a CHF price."""
    products = _parse_fixture()
    p = products[0]
    assert p.id == "manga-one-piece-gakuen-vol-10-promo-law"
    assert p.name == "Manga One Piece Gakuen Vol. 10 + Promo Law"
    assert p.url == "https://kyzuna.store/produit/manga-one-piece-gakuen-vol-10-promo-law"
    assert p.price == "30.00 CHF"
    assert p.availability == Availability.PREORDER
    assert p.release is None


def test_out_of_stock_preorder_etb():
    """14th product: 'Précommande' + 'Rupture' badges → OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture() if p.id == "etb-me05-nuit-noire")
    assert p.name == "ETB - ME05 Nuit Noire"
    assert p.price == "70.00 CHF"
    assert p.availability == Availability.OUT_OF_STOCK


def test_out_of_stock_preorder_display():
    """15th product: 'Précommande' + 'Rupture' badges → OUT_OF_STOCK."""
    p = next(
        p for p in _parse_fixture()
        if p.id == "display-pokemon-rivalites-destinees-fr"
    )
    assert p.name == "Display - Pokémon - Rivalités Destinées FR"
    assert p.url == "https://kyzuna.store/produit/display-pokemon-rivalites-destinees-fr"
    assert p.price == "216.00 CHF"
    assert p.availability == Availability.OUT_OF_STOCK


def test_image_url_extracted():
    products = _parse_fixture()
    p = products[0]
    assert p.image_url is not None
    assert "/img/products/" in p.image_url


# --- per-listing game, excluded classes (audit 2026-10-03) -------------------

POKEMON_FIXTURE = FIXTURE.parent / "kyzuna_pokemon.html"  # live 2026-10-03
ONE_PIECE_FIXTURE = FIXTURE.parent / "kyzuna_one_piece.html"  # live 2026-10-03


class _RoutingHttp:
    def __init__(self, routes):
        self.routes = routes
        self.urls = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        fixture = self.routes.get(url)
        return fixture.read_bytes().decode("utf-8") if fixture else "<html></html>"


def _fetch_all():
    url_of = {label: url for label, url in Kyzuna._list_urls}
    http = _RoutingHttp(
        {
            url_of[""]: FIXTURE,
            url_of["Pokémon"]: POKEMON_FIXTURE,
            url_of["One Piece"]: ONE_PIECE_FIXTURE,
        }
    )
    return list(Kyzuna(http=http).fetch())


def _tracked(products):
    # The runner keeps the last occurrence of an id.
    last = {p.id: p for p in products}
    return {
        pid: p
        for pid, p in last.items()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    }


def test_titles_without_the_game_are_tracked_through_their_listing():
    """The shop renamed its products without the game (~2026-10-01): 14
    sealed products were fetched and then dropped by is_target."""
    tracked = _tracked(_fetch_all())
    for slug in (
        "etb-chaos-ascendant-fr",
        "me05-nuit-noire-bundle",
        "coffret-premiers-partenaires-serie-2",
        "mini-tin-illumis",
        "deck-mon-premier-combat",
        "booster-gempack-vol-5",
        "etb-me05-nuit-noire",
        "coffret-me2-5-heros-transcendants-ex",
        "bundle-30-ans",
        "booster-a-lunite-sv10-glory-of-team-rocket",
        "display-op-17",
    ):
        assert slug in tracked, slug
    assert tracked["etb-chaos-ascendant-fr"].category == "Pokémon"
    assert tracked["display-op-17"].category == "One Piece"
    assert tracked["display-op-17"].availability == Availability.OUT_OF_STOCK


def test_preorder_listing_keeps_an_empty_category():
    """It mixes games (Lorcana pre-orders): the title alone decides there."""
    lorcana = [p for p in _fetch_all() if "Lorcana" in p.name]
    assert lorcana and all(p.category == "" for p in lorcana)
    assert not _tracked(lorcana)


def test_accessories_magazines_promos_and_lottery_are_dropped():
    ids = {p.id for p in _fetch_all()}
    for slug in (
        "sleeves-team-rocket",
        "sleeves-one-piece-jolly-roger-personnage",
        "magazine-one-piece-fan-letter-avec-carte-promo",
        "one-piece-p-159-promo-29e-anniversaire-de-monkey-d-luffy-version-standard",
        "ichiban-kuji-vol-1-30th-anniversaire",
        "don-elbaph",
    ):
        assert slug not in ids


def test_is_excluded_matches_tokens():
    assert is_excluded("Sleeves - Team Rocket")
    assert is_excluded('[OP13-040] Winner Prize (Promotional Card "Standard Battle")')
    assert not is_excluded("ETB - Chaos Ascendant FR")
    assert not is_excluded("Display - OP-17")
    # "P-" + three digits is a promo number; "OP-17" and "ME05" are not.
    assert not is_excluded("One Piece - Japanese - OP17 - Booster Box")


def test_pagination_is_bounded(caplog):
    """A "Suiv." link that never goes away still stops at MAX_PAGES."""
    page = (
        '<html><div class="grid-cols-2"></div>'
        '<a href="/boutique/pokemon?page=2">Suiv. »</a></html>'
    )

    class _EndlessHttp:
        def __init__(self):
            self.urls = []

        def get_text(self, url, **kwargs):
            self.urls.append(url)
            return page

    http = _EndlessHttp()
    scraper = Kyzuna(http=http)
    assert list(scraper._scrape_listing("https://kyzuna.store/boutique/pokemon")) == []
    assert len(http.urls) == kyzuna_module.MAX_PAGES
    assert "page cap" in caplog.text


def test_a_preorder_don_card_is_excluded_but_a_set_naming_don_is_kept():
    """The shop prefixes pre-order titles with a bracketed tag; a DON!! card
    behind it is still a single. A sealed set naming DON!! further on is not."""
    assert is_excluded("[Précommande] DON!! Card Monkey D. Luffy")
    assert is_excluded("[PRECOMMANDE] DON!! Card")
    assert not is_excluded("One Piece Premium Card Collection - DON!! Card Set")

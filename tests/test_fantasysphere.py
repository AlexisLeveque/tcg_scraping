from pathlib import Path

from scraper.models import Availability
from sites.fantasysphere import FantasySphere

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_FIXTURE = FIXTURES / "fantasysphere.html"
ONE_PIECE_FIXTURE = FIXTURES / "fantasysphere_one_piece.html"
PREORDER_FIXTURE = FIXTURES / "fantasysphere_preorder.html"


def _blocks(fixture: Path):
    """Drive the scraper's real ``_extract`` over a fixture (no HTTP needed)."""
    scraper = FantasySphere(http=None)  # parsing is offline, no network needed
    soup = scraper.soup(fixture.read_text(encoding="utf-8"))
    out = [
        extracted
        for block in soup.select("article.product-item-list")
        if (extracted := scraper._extract(block)) is not None
    ]
    return out, scraper


def _parse_fixture(fixture: Path, category_label, preorder_slugs=frozenset()):
    blocks, scraper = _blocks(fixture)
    return [
        scraper._parse_block(block, a, slug, badge, preorder_slugs, category_label)
        for block, a, slug, badge in blocks
    ]


def test_parses_all_pokemon_products():
    products = _parse_fixture(POKEMON_FIXTURE, "Pokémon")
    assert len(products) == 52


def test_parses_all_one_piece_products():
    products = _parse_fixture(ONE_PIECE_FIXTURE, "One Piece")
    assert len(products) == 52


def test_parses_all_preorder_products():
    products = _parse_fixture(PREORDER_FIXTURE, None)
    assert len(products) == 25


def test_plain_in_stock_product():
    """No badge -> IN_STOCK; title attribute (untruncated) is used for name."""
    products = _parse_fixture(POKEMON_FIXTURE, "Pokémon")
    p = next(p for p in products if p.id == "pro-binder-premium-pikachu-ultra-pro-pokemon-12-cases-480-10045762")
    assert p.name == "Pro Binder Premium - Pikachu - Ultra Pro - Pokémon - 12 Cases (480)"
    assert p.url == (
        "https://www.fantasysphere.net/product/"
        "pro-binder-premium-pikachu-ultra-pro-pokemon-12-cases-480-10045762"
    )
    assert p.price == "45,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.image_url == (
        "https://www.fantasysphere.net/assets/uploads/products/"
        "pro-binder-premium-pikachu-ultra-pro-pokemon-12-cases-480-6a6898fa6e446.jpg"
    )


def test_promo_product_reads_discounted_price():
    """Discounted item: .product-item-price.promo is read, not .base."""
    products = _parse_fixture(POKEMON_FIXTURE, "Pokémon")
    p = next(p for p in products if p.id == "bundle-6-boosters-mega-evolution-nuit-noire-me05-pbl-pokemon-fr-10045235")
    assert p.name == "Bundle 6 Boosters - Mega-Evolution : Nuit Noire [ME05][PBL] - Pokémon - FR"
    assert p.price == "39,90 €"
    assert p.availability == Availability.IN_STOCK


def test_non_numeric_slug_is_kept_as_id():
    """Some One Piece slugs have no trailing numeric id; the full slug is the id."""
    products = _parse_fixture(ONE_PIECE_FIXTURE, "One Piece")
    p = next(
        p
        for p in products
        if p.id == "one-piece-playmat-offline-regional-finalist-sabo-ace-luffy"
    )
    assert p.name == 'One Piece - Playmat - Offline Regional Finalist "Sabo, Ace & Luffy"'
    assert p.price == "220,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "One Piece"


def test_outofstock_not_in_preorder_set_is_out_of_stock():
    """outofstock badge for a slug NOT seen on /preorder -> plain OUT_OF_STOCK."""
    slug = "bgs-9-5-gem-mint-carte-gradee-shanks-p-083-cs-25-26-event-pack-2025-one-piece-anglais-10045756"
    products = _parse_fixture(ONE_PIECE_FIXTURE, "One Piece", preorder_slugs=frozenset())
    p = next(p for p in products if p.id == slug)
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "180,00 €"


def test_outofstock_in_preorder_set_is_coming_soon():
    """The site's central gotcha: the same outofstock badge, but the slug IS
    present in the /preorder crawl -> COMING_SOON, not OUT_OF_STOCK."""
    slug = "bgs-9-5-gem-mint-carte-gradee-shanks-p-083-cs-25-26-event-pack-2025-one-piece-anglais-10045756"
    products = _parse_fixture(ONE_PIECE_FIXTURE, "One Piece", preorder_slugs={slug})
    p = next(p for p in products if p.id == slug)
    assert p.availability == Availability.COMING_SOON


def test_preorder_listing_open_preorder_product():
    """preorder ("précommande") badge -> PREORDER, regardless of listing."""
    products = _parse_fixture(PREORDER_FIXTURE, None)
    p = next(
        p
        for p in products
        if p.id == "boite-de-24-boosters-au-dela-du-courage-yu-gi-oh-betb-fr-10045704"
    )
    assert p.name == "Boite de 24 Boosters - Au-Delà du Courage - Yu-Gi-Oh! - BETB - FR"
    assert p.price == "74,90 €"
    assert p.availability == Availability.PREORDER
    assert p.category == ""


def test_preorder_listing_outofstock_product_is_coming_soon():
    """A /preorder block carrying the outofstock badge is itself in the
    preorder-slug set by construction, so it maps to COMING_SOON."""
    blocks, scraper = _blocks(PREORDER_FIXTURE)
    preorder_slugs = {slug for _, _, slug, _ in blocks}
    products = [
        scraper._parse_block(block, a, slug, badge, preorder_slugs, None)
        for block, a, slug, badge in blocks
    ]
    p = next(
        p
        for p in products
        if p.id == "boite-de-12-boosters-mastery-pack-warrior-flesh-blood-fab-en-10045664"
    )
    assert p.availability == Availability.COMING_SOON


# --- Japanese tree, excluded classes, page cap (2026-10-03 audit) -----------

import logging  # noqa: E402

from scraper.filters import is_target  # noqa: E402
from sites import fantasysphere as fs_module  # noqa: E402
from sites.fantasysphere import is_excluded  # noqa: E402

JP_POKEMON_FIXTURE = FIXTURES / "fantasysphere_jp_pokemon_boxes.html"
JP_ONE_PIECE_FIXTURE = FIXTURES / "fantasysphere_jp_one_piece_boxes.html"
_EMPTY_PAGE = "<html><head></head><body></body></html>"


class _RoutingHttp:
    """Serves a fixture per URL (an empty page otherwise) and records URLs."""

    def __init__(self, routes):
        self.routes = routes
        self.urls = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        fixture = self.routes.get(url)
        return fixture.read_text(encoding="utf-8") if fixture else _EMPTY_PAGE


def _fetch_with_jp_fixtures():
    routes = {
        FantasySphere._PREORDER_URL: PREORDER_FIXTURE,
        FantasySphere._JAPANESE_URLS[0][1]: JP_POKEMON_FIXTURE,
        FantasySphere._JAPANESE_URLS[4][1]: JP_ONE_PIECE_FIXTURE,
    }
    http = _RoutingHttp(routes)
    return list(FantasySphere(http=http).fetch()), http


def test_fetch_reads_the_japanese_tree():
    """The JP boxes live outside both per-game listings; before 2026-10-03 not
    one of these 36 was fetched (M4, M3, M1L and OP16 were orderable)."""
    products, http = _fetch_with_jp_fixtures()
    for _, url in FantasySphere._JAPANESE_URLS:
        assert url in http.urls
    ids = {p.id for p in products}
    assert "boite-de-30-boosters-mega-evolution-ninja-spinner-m4-pokemon-jp-10042485" in ids
    assert "boite-de-24-boosters-op16-the-time-of-battle-one-piece-cg-japonais-10042474" in ids
    jp = [p for p in products if p.language == "jp"]
    assert len(jp) == 25 + 11


def test_japanese_products_carry_language_and_game():
    products, _ = _fetch_with_jp_fixtures()
    by_id = {p.id: p for p in products}
    m4 = by_id["boite-de-30-boosters-mega-evolution-ninja-spinner-m4-pokemon-jp-10042485"]
    assert m4.language == "jp"
    assert m4.category == "Pokémon"
    assert m4.availability == Availability.IN_STOCK
    op16 = by_id["boite-de-24-boosters-op16-the-time-of-battle-one-piece-cg-japonais-10042474"]
    assert op16.language == "jp"
    assert op16.category == "One Piece"
    assert op16.availability == Availability.IN_STOCK
    # Every one of them passes the core's tracking gate.
    import config

    assert all(
        is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
        for p in products
        if p.language == "jp"
    )


def test_french_listings_carry_no_language():
    """The per-game listings stay untagged: the title decides, as before."""
    for p in _parse_fixture(POKEMON_FIXTURE, "Pokémon"):
        assert p.language is None


def test_graded_cards_and_accessories_are_dropped():
    routes = {
        FantasySphere._POKEMON_URL: POKEMON_FIXTURE,
        FantasySphere._ONE_PIECE_URL: ONE_PIECE_FIXTURE,
    }
    products = list(FantasySphere(http=_RoutingHttp(routes)).fetch())
    names = {p.name for p in products}
    assert "Pro Binder Premium - Pikachu - Ultra Pro - Pokémon - 12 Cases (480)" not in names
    assert not any("Carte Gradée" in n for n in names)
    # …while sealed product from the same listing survives.
    assert (
        "Bundle 6 Boosters - Mega-Evolution : Nuit Noire [ME05][PBL] - Pokémon - FR"
        in names
    )


def test_is_excluded_matches_tokens():
    assert is_excluded("[BGS 9.5 - Gem Mint] - Carte Gradée - Sabo OP04-083 - One Piece")
    assert is_excluded("65 Protèges Cartes - Standard - Pokeball - Pokemon - Ultra Pro")
    assert is_excluded("Portfolio 180 Emplacements - Mega Dracaufeu - Ultra Pro - Pokémon")
    assert is_excluded("Deck Box - Pokemon - Carapuce")
    assert is_excluded("Tapis de Jeu - Pikachu et Mimiqui - Ultra Pro - Pokémon - Scellé")
    assert is_excluded("Sound Loader Case Volume 2 : Enel - One Piece CG")
    # Sealed product, including the ones that name an accessory in passing.
    assert not is_excluded("Pokémon - Stade Strategies et Combats - Ecarlate et Violet - FR")
    assert not is_excluded("Coffret Collection Classeur - Évolutions Prismatiques - Pokémon")
    assert not is_excluded("Deck de Combat Deluxe - Pokémon - FR")
    assert not is_excluded("One Piece Card Game - Premium Card Collection - Best Selection Vol. 2")
    # Whole tokens: "binderless" is not "binder".
    assert not is_excluded("Pokémon - Coffret Dresseur d'Elite - Binderless - ETB")


def test_pagination_is_bounded_by_max_pages(caplog):
    """A listing whose every page advertises rel=next still stops at the cap."""

    class _EndlessHttp:
        def __init__(self):
            self.urls = []

        def get_text(self, url, **kwargs):
            self.urls.append(url)
            return '<html><head><link rel="next" href="?page=2"></head></html>'

    http = _EndlessHttp()
    scraper = FantasySphere(http=http)
    with caplog.at_level(logging.WARNING):
        assert list(scraper._paginate_blocks(FantasySphere._POKEMON_URL)) == []
    assert len(http.urls) == fs_module.MAX_PAGES
    assert "page cap" in caplog.text

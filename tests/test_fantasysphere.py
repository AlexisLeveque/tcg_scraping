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

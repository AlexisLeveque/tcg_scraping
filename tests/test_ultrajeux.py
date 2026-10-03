from pathlib import Path

from scraper.models import Availability
from sites import ultrajeux
from sites.ultrajeux import UltraJeux

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ultrajeux.html"


def _parse_fixture():
    scraper = UltraJeux(http=None)  # _parse_block doesn't touch the network
    # The page is served as ISO-8859-1. Read it as BYTES and let BeautifulSoup
    # sniff the declared charset; opening with UTF-8 would blow up on the
    # accented French text (é, è, ô…) with a UnicodeDecodeError.
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("div.block_produit")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The fixture page carries 20 product blocks, all with a valid produit-<id>.
    assert len(products) == 20


def test_coming_soon_product_fields():
    """Product with no price yet maps to COMING_SOON."""
    p = next(p for p in _parse_fixture() if p.id == "32728")
    assert p.name == "Old King's Crown"
    assert p.price == "Prix Bientôt Disponible"
    assert p.availability == Availability.COMING_SOON
    assert p.release == "Sortie le 01/02/2027"
    assert p.url == (
        "https://www.ultrajeux.com/"
        "produit-32728-old-king-s-crown-3760372236410.html"
    )


def test_preorder_product_with_plain_price():
    """Product with a numeric price and a future release date maps to PREORDER."""
    p = next(p for p in _parse_fixture() if p.id == "29572")
    assert p.name == "Microgame - Baiser Mortel"
    assert p.price == "7,90 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "Sortie le 31/12/2026"


def test_preorder_product_with_discounted_price():
    """Discounted product: span.prix (after-discount) is read, not span.titre_pourcent."""
    p = next(p for p in _parse_fixture() if p.id == "12981")
    assert p.name == "CLANK ! - Dans l'Espace !"
    assert p.price == "52,60 €"
    assert p.availability == Availability.PREORDER
    assert p.release == "Disponible le 31/12/2026"


def test_image_url_extracted_when_present():
    # Product 32728 has a produit_scan img — absolute URL is resolved correctly.
    p = next(p for p in _parse_fixture() if p.id == "32728")
    assert p.image_url == "https://www.ultrajeux.com/images/produits/normal/32728.jpg"


CATALOGUE = Path(__file__).resolve().parent.parent / "fixtures" / "ultrajeux_pokemon_catalogue.html"


def _parse_catalogue():
    scraper = UltraJeux(http=None)
    soup = scraper.soup(CATALOGUE.read_bytes())
    return [
        p
        for block in soup.select("div.block_produit")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_disponible_en_magasin_is_not_orderable():
    """In-store stock only: the tile offers "Alertez-moi !" and no cart.

    It used to fall through to PREORDER, so the 30e Anniversaire mini-tins
    alerted (and reached the deal channels) as buyable online.
    """
    products = {p.id: p for p in _parse_catalogue()}
    bundle = products["33282"]
    assert bundle.release == "Disponible en Magasin"
    assert bundle.availability == Availability.OUT_OF_STOCK
    assert products["33274"].availability == Availability.OUT_OF_STOCK
    assert (
        UltraJeux._availability("69,90 €", "Disponible en Magasin")
        == Availability.OUT_OF_STOCK
    )


def test_dated_tile_without_cart_is_coming_soon():
    # 33055: "Sortie le 04/10/2026", a price, and only "Alertez-moi !".
    p = next(p for p in _parse_catalogue() if p.id == "33055")
    assert p.availability == Availability.COMING_SOON
    # Same text with a cart is an open pre-order.
    p = next(p for p in _parse_catalogue() if p.id == "33267")
    assert p.availability == Availability.PREORDER


def test_tile_without_any_control_is_not_read_as_unorderable():
    # Only the positive "Alertez-moi" signal downgrades; no controls at all
    # (a markup change) must not silence an in-stock product.
    scraper = UltraJeux(http=None)
    block = scraper.soup(
        '<div class="block_produit"><p class="selecteur"></p></div>'
    ).select_one("div.block_produit")
    assert UltraJeux._alert_only(block) is False
    assert UltraJeux._availability("9,90 €", "Disponible", False) == Availability.IN_STOCK


def test_accessory_types_are_excluded_by_whole_label():
    products = {p.id: p for p in _parse_catalogue()}
    accessory = {
        pid
        for pid, p in products.items()
        if UltraJeux._is_accessory(p.category, "Pokémon")
    }
    # Four portfolios and a deck box on the page; mini-tins, the bundle and
    # the events are not accessories.
    assert accessory == {"33262", "33264", "33265", "33266", "33267"}
    assert not UltraJeux._is_accessory("Mini-Tin Pokémon", "Pokémon")
    assert not UltraJeux._is_accessory("Bundle de 6 Boosters Pokémon", "Pokémon")
    assert UltraJeux._is_accessory("Tapis de Jeu One Piece Card Game", "One Piece Card Game")
    # Whole label, not substring: "Tapis de Jeu" inside another label is not one.
    assert not UltraJeux._is_accessory("Coffret Tapis de Jeu Pokémon", "Pokémon")


def test_fetch_reads_three_listings_per_game_and_dedups():
    """Per game: preco + nouveaute to the end, then a capped catalogue window."""
    catalogue = CATALOGUE.read_bytes()
    requested: list[str] = []

    scraper = UltraJeux(http=None)

    def fake_get(url: str):
        requested.append(url)
        # Every page claims a next page, so only the caps stop the loop.
        return catalogue

    scraper.get = fake_get
    products = list(scraper.fetch())

    for jeu in (4, 1031):
        base = f"https://www.ultrajeux.com/cat.php?cat=0&jeu={jeu}"
        assert sum(u.startswith(f"{base}&preco=1&") for u in requested) == ultrajeux.MAX_PAGES
        assert sum(u.startswith(f"{base}&nouveaute=1&") for u in requested) == ultrajeux.MAX_PAGES
        window = [u for u in requested if u.startswith(f"{base}&page=")]
        assert len(window) == ultrajeux.CATALOGUE_PAGES
    assert not any("jeu=0" in u for u in requested)

    # The same page served everywhere still yields each product once, and no
    # accessory.
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 15
    assert "33264" not in ids


def test_image_url_none_when_absent():
    # Product 32639 is a brand-new listing with no produit_scan uploaded yet.
    p = next(p for p in _parse_fixture() if p.id == "32639")
    assert p.image_url is None

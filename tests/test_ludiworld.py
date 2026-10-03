"""Offline tests for the Ludiworld scraper.

The fixture ``fixtures/ludiworld.html`` was captured from:
  https://www.ludiworld.com/nouveaux-produits?n=120

It is page 1 of the new-products listing and contains 48 ``li.ajax_block_product``
blocks (no ``display-title`` dividers on this page).  The mix includes:

- 46 IN_STOCK products (``label-success``)
- 1  PREORDER product (``label-warning``)
- 1  OUT_OF_STOCK product (``label-danger``)

All tests call ``_parse_block()`` directly — no network access is required.
"""

from pathlib import Path

from scraper.models import Availability
from sites.ludiworld import Ludiworld

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ludiworld.html"


def _parse_fixture() -> list:
    """Parse every product block in the fixture through the scraper."""
    scraper = Ludiworld(http=None)
    # Read as bytes; BeautifulSoup sniffs the declared charset (UTF-8 here).
    soup = scraper.soup(FIXTURE.read_bytes())
    return [
        p
        for block in soup.select("li.ajax_block_product")
        if "display-title" not in block.get("class", [])
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page():
    """All 48 product blocks in the fixture are parsed successfully."""
    products = _parse_fixture()
    assert len(products) == 48


def test_full_name_from_title_attribute():
    """Name is taken from the ``title`` attribute, not the truncated link text."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69889")
    # The title attr gives the full name; get_text() would be truncated with "…"
    assert p.name == "[VF] Coffret Premium Méga-Amphinobi ex - Pokémon TCG"


def test_id_extracted_via_url_regex():
    """Product id is extracted from the URL, not data-id-product (absent on OOS)."""
    products = _parse_fixture()
    # Verify the numeric segment before the slug is extracted correctly.
    p = next(p for p in products if p.id == "69889")
    assert p.id == "69889"
    # OOS product also gets a valid id (data-id-product is absent on its block).
    p_oos = next(p for p in products if p.id == "69834")
    assert p_oos.id == "69834"


def test_in_stock_product_fields():
    """A label-success block maps to IN_STOCK with correct url and price."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69889")
    assert p.availability == Availability.IN_STOCK
    assert p.price == "44,50 €"
    assert p.url == (
        "https://www.ludiworld.com/coffrets-collectors-packs-de-boosters/"
        "69889-vf-coffret-premium-mega-amphinobi-ex-pokemon-tcg-0196214141964.html"
    )
    # Release field stores the full availability text (may embed a date).
    assert p.release == "En stock. Expéditions et retraits boutiques pour le 03 juillet."


def test_preorder_product_fields():
    """A label-warning block maps to PREORDER."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69858")
    assert p.name == "Coffret Premium Card Set - Ensemble Summer Edition Vol.1 - Shadowverse Evolve"
    assert p.availability == Availability.PREORDER
    assert p.price == "69,99 €"
    assert p.release == "Précommande"


def test_out_of_stock_product_fields():
    """A label-danger block maps to OUT_OF_STOCK."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69834")
    assert p.name == "[ANG] Extension The Crimson Veil - G.I. JOE Deckbuilding Game"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "25,90 €"
    assert p.release == "Rupture de stock"


def test_image_url_is_absolute():
    """Image URLs are resolved to absolute form via self.absolute()."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69889")
    assert p.image_url == (
        "https://www.ludiworld.com/119329-home_default/"
        "vf-coffret-premium-mega-amphinobi-ex-pokemon-tcg.webp"
    )


def test_second_pokemon_product_parses():
    """A second Pokémon product in the fixture also parses correctly."""
    products = _parse_fixture()
    p = next(p for p in products if p.id == "69888")
    assert p.name == "Collection des 5 Mini tin Pokémon Juin 2026 - Pokémon TCG"
    assert p.availability == Availability.IN_STOCK
    assert p.price == "59,99 €"
    assert p.url == (
        "https://www.ludiworld.com/pokebox/"
        "69888-collection-des-5-mini-tin-pokemon-juin-2026-pokemon-tcg.html"
    )


OP_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ludiworld_one_piece.html"


def test_series_discovery_includes_hyphenated_slug():
    """/1092-serie-op-13 has a hyphen the first pattern (`serie-op\\d+`) missed."""
    scraper = Ludiworld(http=None)
    scraper.get = lambda url: OP_FIXTURE.read_bytes()
    urls = scraper._discover_one_piece_series()
    assert "https://www.ludiworld.com/1092-serie-op-13" in urls
    assert "https://www.ludiworld.com/1069-serie-op012" in urls
    assert "https://www.ludiworld.com/1226-serie-op19" in urls
    assert len(urls) == len(set(urls)) == 11
    # Not series pages: old series (single-card lots), starters, accessories.
    assert not any("anciennes-series" in u or "starters" in u for u in urls)


def test_series_slug_is_matched_as_a_whole_segment():
    assert Ludiworld._is_series_url("https://www.ludiworld.com/874-serie-op01-romance-dawn")
    assert Ludiworld._is_series_url("/1092-serie-op-13")
    assert not Ludiworld._is_series_url("/1157-anciennes-series-one-piece")
    assert not Ludiworld._is_series_url("/1014-serie-2-shadows-of-the-galaxy-star-wars-unlimited")
    assert not Ludiworld._is_series_url("/x-1092-serie-op-13-extra/12-foo.html")


def test_non_sealed_default_categories_are_excluded():
    """Accessories, gashapon figurines, league events, single lots, board games."""
    base = "https://www.ludiworld.com"
    for path in (
        "/accessoires-pokemon/70891-playmat-tapis-de-jeu-illustre.html",
        "/gachapon-mystery-minis-etc/70762-1-figurine-dracaufeu-final-shodown.html",
        "/tournois/70643-14h15-10-10-defi-de-ligue-octobre-pokemon-tcg.html",
        "/cartes-a-l-unite-one-piece-tcg/62131-collection-45-communes-op09.html",
        "/accessoires-one-piece-tcg/51111-tapis-de-jeu-et-boite-de-rangement.html",
        "/tous-nos-jeux-en-stock/70855-traitres-a-bord-one-piece.html",
        "/tout-nos-jeux-en-stock/1-jeu-de-societe.html",
        "/ultra-pro/70885-deck-box-illustree-alcove-flip.html",
    ):
        assert Ludiworld._is_excluded(base + path), path
    for path in (
        "/pokebox/69888-collection-des-5-mini-tin-pokemon-juin-2026.html",
        "/serie-op18/69195-ang-booster-de12-cartes-op-18.html",
        "/starters-one-piece-tcg/70412-lot-boite-de-24-boosters-op-17.html",
        # Whole segment only: a slug merely containing an excluded one passes.
        "/coffrets-ultra-pro-edition/1-foo.html",
    ):
        assert not Ludiworld._is_excluded(base + path), path


def test_fetch_drops_excluded_products():
    scraper = Ludiworld(http=None)
    page = FIXTURE.read_bytes()

    def fake_get(url):
        if url.endswith("873-one-piece-card-game"):
            return OP_FIXTURE.read_bytes()
        # Serve the fixture once (the new-products listing); every other
        # listing is empty, which keeps the test fast.
        return page if url == "https://www.ludiworld.com/nouveaux-produits?n=120" else "<html></html>"

    scraper.get = fake_get
    products = list(scraper.fetch())
    assert products
    assert not any("/gachapon-mystery-minis-etc/" in p.url for p in products)
    assert any(p.id == "69888" for p in products)

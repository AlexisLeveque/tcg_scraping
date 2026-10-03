from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.hasardludique import HasardLudique

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(filename: str, game: Game, category: str):
    scraper = HasardLudique(http=None)  # _parse_block doesn't touch the network
    # UTF-8 encoding (confirmed in recon) — read_text() is fine here, unlike
    # UltraJeux's ISO-8859-1 fixture.
    soup = scraper.soup((FIXTURES / filename).read_text(encoding="utf-8"))
    return [
        p
        for block in soup.select("li.product")
        if (p := scraper._parse_block(block, game, category)) is not None
    ]


def test_pokemon_listing_parses_all_products():
    products = _parse_fixture("hasardludique_pokemon.html", Game.POKEMON, "Pokémon")
    assert len(products) == 2

    p = next(p for p in products if "ZYGARDE" in p.name)
    # Both Pokémon fixture products are orderable, no preorder sticker.
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"
    assert p.price is not None
    assert p.url.startswith("https://hasardludique.com/fr/produit/")
    assert p.image_url == (
        f"https://hasardludique.com/ShowImage.mdwr?s_id={p.id}"
        "&imgfield=s_image1&imgwidth=300&imgheight=300"
    )


def test_one_piece_page1_parses_all_products():
    products = _parse_fixture(
        "hasardludique_one_piece.html", Game.ONE_PIECE, "One Piece Card Game"
    )
    assert len(products) == 12


def test_one_piece_in_stock_product_fields():
    products = _parse_fixture(
        "hasardludique_one_piece.html", Game.ONE_PIECE, "One Piece Card Game"
    )
    p = next(p for p in products if p.id == "100037121")
    assert p.name == "ONE PIECE - STARTER DECK 30 LUFFY & ACE"
    assert p.price == "€  20,50"
    assert p.availability == Availability.IN_STOCK
    assert p.url == (
        "https://hasardludique.com/fr/produit/"
        "one-piece-starter-deck-30-luffy-ace/100037121"
    )
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece Card Game"


def test_one_piece_coming_soon_product():
    products = _parse_fixture(
        "hasardludique_one_piece.html", Game.ONE_PIECE, "One Piece Card Game"
    )
    p = next(p for p in products if "ST-23" in p.name)
    assert p.availability == Availability.COMING_SOON


def test_one_piece_page3_is_last_page_no_next_link():
    scraper = HasardLudique(http=None)
    soup = scraper.soup(
        (FIXTURES / "hasardludique_one_piece_p3.html").read_text(encoding="utf-8")
    )
    # Pagination stop condition: no a.next on the last page.
    assert soup.select_one("a.next") is None

    blocks = soup.select("li.product")
    assert len(blocks) == 3

    products = [
        p
        for block in blocks
        if (p := scraper._parse_block(block, Game.ONE_PIECE, "One Piece Card Game")) is not None
    ]
    assert len(products) == 3
    # OP05/OP08 boosters are old, already-released sets that happen to be
    # restocking — still correctly COMING_SOON per the spec's button-text rule.
    op09 = next(p for p in products if "OP09" in p.name)
    assert op09.availability == Availability.IN_STOCK
    op08 = next(p for p in products if "OP08" in p.name)
    assert op08.availability == Availability.COMING_SOON
    op05 = next(p for p in products if "OP05" in p.name)
    assert op05.availability == Availability.COMING_SOON


def test_one_piece_page1_has_a_next_link():
    scraper = HasardLudique(http=None)
    soup = scraper.soup(
        (FIXTURES / "hasardludique_one_piece.html").read_text(encoding="utf-8")
    )
    assert soup.select_one("a.next") is not None


def test_unknown_button_text_is_not_guessed_as_orderable():
    """An unrecognised wording must not read as IN_STOCK.

    The site currently ships only three button texts, so a new one is far more
    likely to be a sold-out state than a new "add to cart" — guessing IN_STOCK
    would fire a false RELEASED/BACK_IN_STOCK and push an unbuyable item into
    the curated deal channels.
    """
    assert HasardLudique._availability("Rupture de stock", False) == Availability.UNKNOWN
    assert HasardLudique._availability("Épuisé", True) == Availability.UNKNOWN


def test_missing_or_empty_button_is_out_of_stock():
    # No <a class="btn"> at all, or one that renders no text.
    assert HasardLudique._availability(None, False) == Availability.OUT_OF_STOCK
    assert HasardLudique._availability("", False) == Availability.OUT_OF_STOCK
    assert HasardLudique._availability("   ", True) == Availability.OUT_OF_STOCK


def test_known_button_texts_map_as_specified():
    for text in ("Ajouter au Panier", "Choisir les caractéristiques"):
        assert HasardLudique._availability(text, False) == Availability.IN_STOCK
        assert HasardLudique._availability(text, True) == Availability.PREORDER
    assert (
        HasardLudique._availability("Prochainement disponible", True)
        == Availability.COMING_SOON
    )


def test_fetch_paginates_both_listings_and_stops_without_next():
    """Drive the real fetch() loop, not just _parse_block.

    Covers the page-URL construction, the two-listing iteration and the
    stop condition — none of which the per-block tests exercise.
    """
    pages = {
        1: (FIXTURES / "hasardludique_pokemon.html").read_text(encoding="utf-8"),
        2: (FIXTURES / "hasardludique_one_piece.html").read_text(encoding="utf-8"),
        3: (FIXTURES / "hasardludique_one_piece_p3.html").read_text(encoding="utf-8"),
    }
    requested: list[str] = []

    scraper = HasardLudique(http=None)

    def fake_get(url: str) -> str:
        requested.append(url)
        # Pokémon listing is a single page; One Piece serves page 1 then the
        # last page (fixtures for the middle page aren't saved).
        if "famille=pokemon" in url:
            return pages[1]
        return pages[2] if url.endswith("&page=1") else pages[3]

    scraper.get = fake_get
    products = list(scraper.fetch())

    # Every request carries an explicit &page=N, and pagination stopped rather
    # than looping: 1 Pokémon page + 2 One Piece pages.
    assert all("&page=" in u for u in requested)
    assert sum("famille=pokemon" in u for u in requested) == 1
    assert sum("famille=one-piece-card-game" in u for u in requested) == 2

    # Game/category are assigned per listing, not swapped between them.
    assert {p.game for p in products} == {Game.POKEMON, Game.ONE_PIECE}
    assert all(p.category == "Pokémon" for p in products if p.game == Game.POKEMON)
    assert all(
        p.category == "One Piece Card Game"
        for p in products
        if p.game == Game.ONE_PIECE
    )
    assert len(products) == 2 + 12 + 3


def test_fetch_raises_when_first_page_is_empty():
    """A stale `id=` token yields HTTP 200 + an empty shell, not an error.

    Returning quietly would drop the retailer from coverage with no exception,
    so no alarm and a still-green status line.
    """
    scraper = HasardLudique(http=None)
    scraper.get = lambda url: "<html><body><ul></ul></body></html>"

    with pytest.raises(ValueError, match="stale"):
        list(scraper.fetch())


def test_preorder_sticker_maps_to_preorder():
    """selection=precommande fixture: every product carries sticker-preorder."""
    products = _parse_fixture(
        "hasardludique_precommande.html", Game.OTHER, "Precommande"
    )
    assert len(products) == 12
    assert all(p.availability == Availability.PREORDER for p in products)

    # Spot-check one with each button-text variant, per the spec's evidence table.
    variant_picker = next(p for p in products if "OGOR MAWTRIBES" in p.name)
    assert variant_picker.availability == Availability.PREORDER

    add_to_cart = next(p for p in products if "SEIGNEURS DU SANG" in p.name)
    assert add_to_cart.availability == Availability.PREORDER


def test_non_disponible_button_is_out_of_stock():
    """2026-10-03 live page: "Non disponible" is the shop's sold-out wording.

    It used to fall through to UNKNOWN (17 of 29 tracked products), which
    alerts as if orderable and turns a restock into UNKNOWN → IN_STOCK, which
    fires no BACK_IN_STOCK.
    """
    assert (
        HasardLudique._availability("Non disponible", False)
        == Availability.OUT_OF_STOCK
    )
    products = _parse_fixture(
        "hasardludique_one_piece_2026-10-03.html",
        Game.ONE_PIECE,
        "One Piece Card Game",
    )
    assert len(products) == 12
    # Every tile on the live page maps to a known state — none is UNKNOWN.
    assert all(p.availability != Availability.UNKNOWN for p in products)
    assert sum(p.availability == Availability.OUT_OF_STOCK for p in products) == 11

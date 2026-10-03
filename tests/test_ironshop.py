from pathlib import Path

from scraper.models import Availability, Game
from sites.ironshop import GRID_SELECTOR, IronShop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ONE_PIECE_FIXTURE = FIXTURES / "ironshop_one_piece.html"
POKEMON_FIXTURE = FIXTURES / "ironshop_pokemon.html"
PREVENTE_FIXTURE = FIXTURES / "ironshop_prevente.html"
# A real *paginated* listing (the whole One Piece collection, 2 834 products):
# the only page shape that carries the theme's <link rel="next">.
PAGINATED_FIXTURE = FIXTURES / "ironshop_paginated_p1.html"


def _parse_fixture(fixture: Path, game: Game, is_preorder: bool = False):
    scraper = IronShop(http=None)  # _parse_card doesn't touch the network
    soup = scraper.soup(fixture.read_text(encoding="utf-8"))
    return [
        p
        for card in soup.select(f"{GRID_SELECTOR} li.product-card")
        if (p := scraper._parse_card(card, game, is_preorder)) is not None
    ]


def test_parses_all_one_piece_products():
    assert len(_parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)) == 19


def test_parses_all_pokemon_products():
    assert len(_parse_fixture(POKEMON_FIXTURE, Game.POKEMON)) == 5


def test_every_product_has_required_fields():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE) + _parse_fixture(
        POKEMON_FIXTURE, Game.POKEMON
    )
    for p in products:
        assert p.id and p.name and p.url
        assert p.url.startswith("https://ironshop.fr/products/")
        assert p.price and p.price.startswith("€")
        assert p.image_url and p.image_url.startswith("https://ironshop.fr/cdn/")
        assert p.availability is not Availability.UNKNOWN


def test_no_duplicate_ids():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    assert len({p.id for p in products}) == len(products)


def test_ids_are_the_numeric_shopify_product_ids():
    """Not the handle — the fallback only applies when the theme drops it."""
    for p in _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE):
        assert p.id.isdigit()


def test_id_falls_back_to_the_handle_without_the_wishlist_button():
    scraper = IronShop(http=None)
    soup = scraper.soup(ONE_PIECE_FIXTURE.read_text(encoding="utf-8"))
    card = soup.select_one(f"{GRID_SELECTOR} li.product-card")
    card.select_one("button[data-product-id]").decompose()
    product = scraper._parse_card(card, Game.ONE_PIECE, False)
    assert product.id == "display-op17-fr"


def test_in_stock_product_fields():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "15419389608313")
    assert p.name == "One Piece ST-22 - Deck de Démarrage Ace et Newgate - FR"
    assert p.url == (
        "https://ironshop.fr/products/one-piece-st22-deck-demarrage-ace-et-newgate-fr"
    )
    assert p.game == Game.ONE_PIECE
    # The game label leads, then the merchant's own vendor/type line.
    assert p.category == "One Piece / Bandai / One Piece TCG"
    assert p.price == "€19,99"
    assert p.availability == Availability.IN_STOCK


def test_sold_out_product_is_out_of_stock():
    """The OP-17 FR display: `unavailable` class, "Rupture de stock"."""
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "15667744047481")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "€250,00"
    # "Sortie officielle : 28 août 2026" in the embedded description.
    assert p.release == "28 août 2026"


def test_release_date_is_read_from_the_embedded_description():
    products = _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE)
    p = next(p for p in products if p.id == "15682820833657")  # IB-08
    assert p.release == "31 juillet 2026"
    # The three products whose descriptions carry no labelled date.
    assert sum(p.release is None for p in products) == 3


def test_prose_use_of_sortie_is_not_read_as_a_release_date():
    """The descriptions say "en sortie mondiale" / "sortie anticipée" too."""
    for p in _parse_fixture(ONE_PIECE_FIXTURE, Game.ONE_PIECE):
        if p.release is not None:
            assert any(c.isdigit() for c in p.release)


def test_pokemon_products_get_the_game_label_as_category():
    """Pokémon cards carry no vendor line, so the label is all they have —
    and it is what makes them match the `pokemon` tracking keyword."""
    for p in _parse_fixture(POKEMON_FIXTURE, Game.POKEMON):
        assert p.category == "Pokémon"
        assert p.game == Game.POKEMON


def test_pokemon_display_fields():
    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "15674443202937")
    assert p.name == "Display Pokémon Méga-Évolution Nuit Noire (ME05) - 36 boosters - FR"
    assert p.price == "€220,00"
    assert p.availability == Availability.IN_STOCK
    assert p.release == "17 juillet 2026"


def test_thousands_separator_price_is_kept_raw_and_parses():
    from scraper.deals import parse_price

    products = _parse_fixture(POKEMON_FIXTURE, Game.POKEMON)
    p = next(p for p in products if p.id == "15690457547129")
    assert p.price == "€1.000,00"
    assert parse_price(p.price) == (1000.0, "EUR")


def test_prevente_listing_maps_a_sold_out_card_to_coming_soon():
    """A pre-sale that is not orderable is announced, not sold out."""
    products = _parse_fixture(PREVENTE_FIXTURE, Game.ONE_PIECE, is_preorder=True)
    assert len(products) == 1
    p = products[0]
    assert p.id == "15521054589305"
    assert p.name == "One Piece OP-16 - Booster Double Pack FR - PRÉVENTE"
    assert p.availability == Availability.COMING_SOON


def test_prevente_in_the_name_is_read_even_off_the_prevente_listing():
    """The merchant titles pre-sales "… - PRÉVENTE"; honour it on any listing."""
    products = _parse_fixture(PREVENTE_FIXTURE, Game.ONE_PIECE, is_preorder=False)
    assert products[0].availability == Availability.COMING_SOON


def test_orderable_preorder_is_preorder():
    """Same card with the sold-out class removed: an open pre-order."""
    scraper = IronShop(http=None)
    soup = scraper.soup(PREVENTE_FIXTURE.read_text(encoding="utf-8"))
    card = soup.select_one(f"{GRID_SELECTOR} li.product-card")
    card["class"] = [c for c in card["class"] if c != "unavailable"]
    product = scraper._parse_card(card, Game.ONE_PIECE, True)
    assert product.availability == Availability.PREORDER


def test_struck_through_price_is_ignored():
    """Unobserved live, but a concatenated old+new price would corrupt alerts."""
    scraper = IronShop(http=None)
    card = scraper.soup(
        '<li class="product-card">'
        '<h3><a href="/products/x">X</a></h3>'
        '<p class="price"><s>€250,00</s> €199,00</p>'
        "</li>"
    ).select_one("li.product-card")
    assert scraper._parse_card(card, Game.ONE_PIECE, False).price == "€199,00"


def test_cards_are_read_only_from_the_collection_grid():
    """The game is a property of the listing, so a card rendered outside the
    grid (carousel, empty-page suggestions) must not be picked up."""
    scraper = IronShop(http=None)
    soup = scraper.soup(POKEMON_FIXTURE.read_text(encoding="utf-8"))
    grid = soup.select_one(GRID_SELECTOR)
    assert grid is not None
    assert len(soup.select(f"{GRID_SELECTOR} li.product-card")) == 5
    # A stray card outside the grid is ignored...
    stray = scraper.soup(
        '<div class="carousel"><li class="product-card">'
        '<h3><a href="/products/stray">Stray</a></h3></li></div>'
    )
    soup.append(stray)
    assert len(soup.select(f"{GRID_SELECTOR} li.product-card")) == 5
    # ...and would have been picked up by an unscoped selector.
    assert len(soup.select("li.product-card")) == 6


def test_pagination_follows_the_themes_next_link():
    """Drives `_scrape_listing` over two *real* pages: a paginated listing that
    carries <link rel="next">, then one that does not."""
    pages = [
        PAGINATED_FIXTURE.read_text(encoding="utf-8"),
        PREVENTE_FIXTURE.read_text(encoding="utf-8"),
    ]
    fetched: list[str] = []

    class _StubHttp:
        def get_text(self, url, **kwargs):
            fetched.append(url)
            return pages[len(fetched) - 1]

    scraper = IronShop(http=_StubHttp())
    products = list(
        scraper._scrape_listing("/collections/one_piece", Game.ONE_PIECE, False)
    )

    # Stopped on the second page (no next link there), having followed the
    # first page's real href.
    assert fetched == [
        "https://ironshop.fr/collections/one_piece",
        "https://ironshop.fr/collections/one_piece?page=2",
    ]
    # Products from both pages, and page 1 is a full grid of 24.
    assert len(products) == 24 + 1
    assert products[-1].id == "15521054589305"


def test_the_tag_listings_are_single_page():
    """So a run costs exactly one request per listing."""
    scraper = IronShop(http=None)
    for fixture in (ONE_PIECE_FIXTURE, POKEMON_FIXTURE, PREVENTE_FIXTURE):
        page = scraper.soup(fixture.read_text(encoding="utf-8"))
        assert page.select_one('link[rel="next"]') is None
    # And the selector does match the real theme markup when a page has one.
    paginated = scraper.soup(PAGINATED_FIXTURE.read_text(encoding="utf-8"))
    assert paginated.select_one('link[rel="next"]') is not None


def test_prevente_listings_are_scraped_before_the_sealed_ones():
    """`fetch` keeps the first copy of a product carrying both tags, and the
    pre-order reading is the one worth keeping."""
    order = [(path, is_preorder) for path, _, is_preorder in IronShop._listings]
    for game_pair in (order[:2], order[2:]):
        assert game_pair[0][1] is True, "the prévente listing must come first"
        assert game_pair[1][1] is False


def test_handle_fallback_strips_query_and_fragment():
    scraper = IronShop(http=None)
    card = scraper.soup(
        '<li class="product-card">'
        '<h3><a href="/products/display-op17-fr?variant=64056485183865">X</a></h3>'
        "</li>"
    ).select_one("li.product-card")
    assert scraper._parse_card(card, Game.ONE_PIECE, False).id == "display-op17-fr"


def test_every_listing_is_percent_encoded_and_game_bound():
    """The shop 404s the unaccented tag paths, so an un-encoded URL is a silent
    zero-product listing rather than an error."""
    paths = [path for path, _, _ in IronShop._listings]
    assert all(path.startswith("/collections/") for path in paths)
    assert all(ch.isascii() for path in paths for ch in path)
    games = {game for _, game, _ in IronShop._listings}
    # Game.OTHER: the cross-game product-type listing, read off the title.
    assert games == {Game.POKEMON, Game.ONE_PIECE, Game.OTHER}
    assert [game for _, game, _ in IronShop._listings][-1] is Game.OTHER


# --- 2026-10-03 coverage audit -------------------------------------------------

# Shopify's `/collections/types?q=TCG - Scellé` page, live: the shop's vintage
# and Play! boosters carry that product type and no tag at all, so none of the
# four tag listings ever showed them.
TYPE_FIXTURE = FIXTURES / "ironshop_type_scelle.html"


def test_untagged_vintage_boosters_are_read_from_the_type_listing():
    import config
    from scraper.filters import detect_game, is_target

    products = {p.name: p for p in _parse_fixture(TYPE_FIXTURE, Game.OTHER)}
    tracked = {
        name for name, p in products.items()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    }
    for name in (
        "Booster de Play! Pokémon Packs Récompense Première Série",
        "Booster de Play! Pokémon Packs Récompense Sixième Série",
        "Booster de Play! Pokémon Packs Récompense Septième Série",
        "Booster Pokemon Expension Pack 1996",
    ):
        assert name in tracked, name
        assert products[name].availability is Availability.IN_STOCK
        # Not bound to a game: the runner reads it off the title.
        assert products[name].game is Game.OTHER
        assert detect_game(name, config.GAME_KEYWORDS) is Game.POKEMON
    # The listing spans games; the others fall to the keyword gate.
    assert "Lorebook Lorcana Stitch" in products
    assert "Lorebook Lorcana Stitch" not in tracked
    assert len(tracked) == 8


def test_event_ticket_typed_as_sealed_is_dropped():
    names = {p.name for p in _parse_fixture(TYPE_FIXTURE, Game.OTHER)}
    assert not any("Avant-premeir" in n for n in names)
    assert len(names) == 12


def test_a_sealed_avant_premiere_kit_on_a_tag_listing_is_kept():
    # "Avant-première" also names sealed pre-release kits; only the event
    # ticket on the cross-game product-type listing is dropped.
    scraper = IronShop(http=None)
    soup = scraper.soup(POKEMON_FIXTURE.read_text(encoding="utf-8"))
    card = soup.select_one(f"{GRID_SELECTOR} li.product-card")
    card.select_one("h3 a[href]").string = "Kit Avant-Première Pokémon ME05 - FR"
    product = scraper._parse_card(card, Game.POKEMON, False)
    assert product is not None
    assert product.name == "Kit Avant-Première Pokémon ME05 - FR"
    assert scraper._parse_card(card, Game.OTHER, False) is None

from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.philibert import Philibert

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(filename: str, game: Game, category: str):
    scraper = Philibert(http=None)  # _parse_block doesn't touch the network
    # Philibert serves UTF-8 (unlike UltraJeux's ISO-8859-1) — read_text() is fine.
    html = (FIXTURES / filename).read_text(encoding="utf-8")
    soup = scraper.soup(html)
    return [
        p
        for block in soup.select("div.product-card")
        if (p := scraper._parse_block(block, game, category)) is not None
    ]


def test_pokemon_page1_parses_all_products():
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    assert len(products) == 48


def test_pokemon_page2_parses_all_products():
    products = _parse_fixture("philibert_pokemon_p2.html", Game.POKEMON, "Pokémon")
    assert len(products) == 48


def test_pokemon_page3_parses_all_products():
    products = _parse_fixture("philibert_pokemon_p3.html", Game.POKEMON, "Pokémon")
    assert len(products) == 4


def test_one_piece_page1_parses_all_products():
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    assert len(products) == 17


def test_coming_soon_product_has_no_price():
    """'À venir' badge (bg-badge-comingsoon), no price shown -> COMING_SOON."""
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177323")
    assert p.name == "Pokémon ME05 Nuit Noire - Coffret Dresseur d'Élite"
    assert p.url == (
        "https://www.philibertnet.com/fr/pokemon/177323-pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.html"
    )
    assert p.price is None
    assert p.release == "DISPO : Juillet"
    assert p.availability == Availability.COMING_SOON
    assert p.game == Game.POKEMON
    assert p.category == "Pokémon"


def test_preorder_product_has_price():
    """'Précommande' badge (bg-badge-preorder), has a real price -> PREORDER (orderable)."""
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177321")
    assert p.name == "Pokémon ME05 Nuit Noire - Boîte de 36 Boosters"
    assert p.price == "219,95€"
    assert p.release == "DISPO : mi Juillet"
    assert p.availability == Availability.PREORDER


def test_in_stock_product():
    products = _parse_fixture("philibert_pokemon_p2.html", Game.POKEMON, "Pokémon")
    # All 48 products on p2 are plain in-stock items per recon.
    assert all(p.availability == Availability.IN_STOCK for p in products)
    p = products[0]
    assert p.price is not None
    assert p.release is None


def test_one_piece_out_of_stock_product():
    """.stock-label.out-of-stock ('Indisponible') -> OUT_OF_STOCK."""
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    p = next(p for p in products if p.id == "168537")
    assert p.name == "One Piece Le Jeu de Cartes - Deck de Démarrage 29 - Egg Head"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.game == Game.ONE_PIECE
    assert p.category == "One Piece"


def test_one_piece_unknown_edge_case():
    """No price, no badge, no out-of-stock label -> UNKNOWN, not guessed IN_STOCK."""
    products = _parse_fixture("philibert_one_piece.html", Game.ONE_PIECE, "One Piece")
    p = next(p for p in products if p.id == "163430")
    assert p.name == "One Piece Le Jeu de Cartes - Devil Fruit Collection 3"
    assert p.price is None
    assert p.availability == Availability.UNKNOWN


def test_image_url_absolute():
    products = _parse_fixture("philibert.html", Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "177323")
    assert p.image_url == (
        "https://cdn1.philibertnet.com/864892-large_default/pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.jpg"
    )


# --- complete-or-raise fetch, required by absence_means_unavailable ---------

PAGES = {
    "/fr/212-pokemon?p=1": "philibert.html",
    "/fr/212-pokemon?p=2": "philibert_pokemon_p2.html",
    "/fr/212-pokemon?p=3": "philibert_pokemon_p3.html",
    "/fr/15860-one-piece-le-jeu-de-cartes?p=1": "philibert_one_piece.html",
}


def _scraper_serving(overrides: dict[str, str] | None = None) -> Philibert:
    scraper = Philibert(http=None)
    served = {k: (FIXTURES / v).read_text(encoding="utf-8") for k, v in PAGES.items()}
    served.update(overrides or {})

    def fake_get(url: str) -> str:
        return served[url.removeprefix(scraper.base_url)]

    scraper.get = fake_get
    return scraper


def test_hides_sold_out_so_absence_means_unavailable():
    # Live 2026-10-03: 0 of 172 listed products out of stock, and the
    # carried "in stock" ghosts' pages redirect to their category.
    assert Philibert.absence_means_unavailable is True


def test_fetch_reads_every_page_to_the_disabled_next_link():
    products = list(_scraper_serving().fetch())
    assert len(products) == 48 + 48 + 4 + 17


def _disabled_next_as_span(filename: str) -> str:
    """A last page with the post-2026-11-30 markup: the disabled "next" is a <span>."""
    soup = Philibert(http=None).soup(
        (FIXTURES / filename).read_text(encoding="utf-8")
    )
    link = soup.select_one("a.paginator-item__next")
    assert link.get("aria-disabled") == "true"
    link.name = "span"
    del link["href"]
    return str(soup)


def test_fetch_reads_a_disabled_next_rendered_as_a_span():
    """Live 2026-11-30: the last page's disabled "next" became a <span>.

    The a-only selector read that as a missing paginator and failed the
    site every run from 10:20 on.
    """
    scraper = _scraper_serving({
        "/fr/212-pokemon?p=3": _disabled_next_as_span("philibert_pokemon_p3.html"),
        "/fr/15860-one-piece-le-jeu-de-cartes?p=1": _disabled_next_as_span(
            "philibert_one_piece.html"
        ),
    })
    products = list(scraper.fetch())
    assert len(products) == 48 + 48 + 4 + 17


def test_fetch_raises_on_a_page_without_product_cards():
    """A 200 interstitial on page 2 must not end the listing at page 1.

    Under absence_means_unavailable that partial read would mark every
    product of pages 2-3 sold out.
    """
    scraper = _scraper_serving({"/fr/212-pokemon?p=2": "<html><body>Access</body></html>"})
    with pytest.raises(ValueError, match="no product cards"):
        list(scraper.fetch())


def _emptied_category(filename: str, counter: str) -> str:
    """A real category page with every product card removed (all sold out)."""
    soup = Philibert(http=None).soup(
        (FIXTURES / filename).read_text(encoding="utf-8")
    )
    for card in soup.select("div.product-card"):
        card.decompose()
    soup.select_one("#cat-filter-total-products").string = counter
    return str(soup)


def test_a_fully_sold_out_category_is_an_empty_listing_not_a_failure():
    """Sold-out items are hidden, so an all-sold-out category renders empty.

    Raising there would fail the site every run (Pokémon alerts lost) and the
    One Piece products would never be recorded as sold out.
    """
    empty_op = _emptied_category("philibert_one_piece.html", "0")
    scraper = _scraper_serving({"/fr/15860-one-piece-le-jeu-de-cartes?p=1": empty_op})
    products = list(scraper.fetch())
    assert len(products) == 48 + 48 + 4
    assert all(p.game == Game.POKEMON for p in products)


def test_category_template_claiming_products_without_cards_still_raises():
    broken = _emptied_category("philibert_one_piece.html", "17")
    scraper = _scraper_serving({"/fr/15860-one-piece-le-jeu-de-cartes?p=1": broken})
    with pytest.raises(ValueError, match="no product cards"):
        list(scraper.fetch())


def test_an_interstitial_on_page_one_still_raises():
    scraper = _scraper_serving(
        {"/fr/15860-one-piece-le-jeu-de-cartes?p=1": "<html><body>Access Denied</body></html>"}
    )
    with pytest.raises(ValueError, match="no product cards"):
        list(scraper.fetch())


def test_an_empty_later_page_still_raises_even_with_the_template():
    empty_p2 = _emptied_category("philibert_pokemon_p2.html", "0")
    scraper = _scraper_serving({"/fr/212-pokemon?p=2": empty_p2})
    with pytest.raises(ValueError, match="no product cards"):
        list(scraper.fetch())


def test_fetch_raises_when_the_paginator_is_missing():
    page1 = (FIXTURES / "philibert.html").read_text(encoding="utf-8")
    stripped = page1.replace("paginator-item__next", "paginator-item__gone")
    scraper = _scraper_serving({"/fr/212-pokemon?p=1": stripped})
    with pytest.raises(ValueError, match="no paginator"):
        list(scraper.fetch())


def test_fetch_raises_at_the_page_cap(monkeypatch):
    import sites.philibert as philibert

    monkeypatch.setattr(philibert, "MAX_PAGES", 2)
    with pytest.raises(ValueError, match="page cap"):
        list(_scraper_serving().fetch())

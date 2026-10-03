from pathlib import Path

from scraper.models import Availability
from sites import pokuji as pokuji_module
from sites.pokuji import Pokuji

FIXTURE_PAGE1 = Path(__file__).resolve().parent.parent / "fixtures" / "pokuji.html"
FIXTURE_PAGE2 = Path(__file__).resolve().parent.parent / "fixtures" / "pokuji_page2.html"


def _parse_fixture(path: Path):
    scraper = Pokuji(http=None)  # _parse_block doesn't touch the network
    # Read bytes and let BeautifulSoup sniff the charset (repo convention).
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("div.e-loop-item.product")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_page1():
    # Page 1 of the fixture carries 20 product blocks, all with a post-<id>;
    # 2 are loose promo cards ("Carte promo One Piece …"), dropped as singles.
    assert len(_parse_fixture(FIXTURE_PAGE1)) == 18


def test_parses_all_products_on_page2():
    # Page 2 carries the remaining 15 (35 total in the précommandes category).
    assert len(_parse_fixture(FIXTURE_PAGE2)) == 15


def test_preorder_open_with_addable_button():
    """instock + 'Précommander !' button -> PREORDER (open, orderable now)."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48476")
    assert p.name == "Display Pokémon m6 Storm Emeralda – 30 boosters – Japonais"
    assert p.url == (
        "https://pokuji.fr/boutique/cartes-a-collectionner-tcg/pokemon/"
        "display-pokemon-m6-storm-emeralda-30-boosters-japonais/"
    )
    assert p.price == "209,99 €"
    assert p.availability == Availability.PREORDER
    assert "pokemon" in p.category
    assert "pokemon-japonais" in p.category
    # No cartes-a-collectionner-tcg / precommandes boilerplate noise.
    assert "precommandes" not in p.category
    assert "cartes-a-collectionner-tcg" not in p.category


def test_coming_soon_announced_not_orderable():
    """outofstock + preorder-soon class -> COMING_SOON, even with a real price.

    A price alone (44,99 €) does not make this orderable: it has no
    add-to-cart button at all. This must NOT collapse into PREORDER, or the
    later COMING_SOON -> PREORDER transition (and its PREORDER_OPEN alert)
    would never fire for it.
    """
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "47167")
    assert p.name == "Bundle Pokémon ME04 Chaos Ascendant – 6 boosters"
    assert p.price == "44,99 €"
    assert p.availability == Availability.COMING_SOON


def test_out_of_stock_preorder_closed():
    """outofstock + stock text contains 'terminée' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "48271")
    assert p.name == "ETB Pokémon ME05 Nuit Noire – Coffret Dresseur d’Elite"
    assert p.availability == Availability.OUT_OF_STOCK


def test_out_of_stock_plain_rupture():
    """outofstock + stock text contains 'Rupture' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "46868")
    assert p.availability == Availability.OUT_OF_STOCK


def test_in_stock_fully_released():
    """instock + 'Ajouter au panier' button -> IN_STOCK (ordinary add-to-cart)."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "44722")
    assert p.availability == Availability.IN_STOCK


def test_instock_variant_pick_still_preorder():
    """instock + 'Voir le produit' (variant pick required) -> still PREORDER."""
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48281")
    assert p.availability == Availability.PREORDER


def test_image_url_prefers_lazy_src():
    # post-47167 has a data-lazy-src (WP Rocket lazy-load placeholder in src).
    p = next(p for p in _parse_fixture(FIXTURE_PAGE2) if p.id == "47167")
    assert p.image_url == "https://pokuji.fr/wp-content/uploads/2026/05/2-2-800x800.jpg"


def test_image_url_falls_back_to_plain_src():
    # post-48476 ships a plain eager src with no lazy attrs at all.
    p = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48476")
    assert p.image_url == "https://pokuji.fr/wp-content/uploads/2026/06/Pokemon-Jap-19.jpg"


# --- the Pokémon / One Piece archives (page 1 of each, captured 2026-10-03) --

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_ARCHIVE_P1 = FIXTURES / "pokuji_pokemon_p1.html"
ONE_PIECE_ARCHIVE_P1 = FIXTURES / "pokuji_one_piece_p1.html"


def _parse_archive(path: Path):
    scraper = Pokuji(http=None)
    soup = scraper.soup(path.read_bytes())
    return {
        p.id: p
        for block in soup.select("div.e-loop-item.product")
        if (p := scraper._parse_block(block, preorder_shelf=False)) is not None
    }


def test_archive_in_stock_displays_are_tracked_as_stock_not_preorder():
    """Before 2026-10-03 only the pre-order shelf was read: the in-stock
    catalogue (JP displays at "Voir le produit", a language pick) was never
    seen. On an archive, "Voir le produit" is plain stock."""
    products = _parse_archive(POKEMON_ARCHIVE_P1)
    p = products["44184"]
    assert p.name == "Display Pokémon m4 Ninja Spinner – 30 boosters – Japonais"
    assert p.availability == Availability.IN_STOCK
    assert p.language == "jp"
    assert p.price is not None
    op = _parse_archive(ONE_PIECE_ARCHIVE_P1)
    assert op["43087"].availability == Availability.IN_STOCK  # OP13 JP display


def test_shipped_preorder_reads_in_stock_on_the_archive():
    """48270 (Bundle ME05) was a pre-order in the 2026-08 shelf fixture; it
    left the shelf when it shipped, and the archive is where IN_STOCK — the
    RELEASED transition — is now observed."""
    shelf = next(p for p in _parse_fixture(FIXTURE_PAGE1) if p.id == "48270")
    assert shelf.availability == Availability.PREORDER
    assert _parse_archive(POKEMON_ARCHIVE_P1)["48270"].availability == Availability.IN_STOCK


def test_archive_product_still_on_the_preorder_shelf_stays_a_preorder():
    # 50530: OP17 JP display, "Voir le produit", still carries `precommandes`.
    p = _parse_archive(ONE_PIECE_ARCHIVE_P1)["50530"]
    assert p.availability == Availability.PREORDER


def test_single_promo_cards_are_dropped_but_promo_packs_kept():
    products = _parse_archive(ONE_PIECE_ARCHIVE_P1)
    for pid in ("50464", "48922", "48683", "46450", "46445", "46401", "48694"):
        assert pid not in products  # "Carte promo One Piece …"
    assert "49868" in products  # "Cartes Promos … Cardset Base Shop Limited"
    assert "50889" in products  # "Booster Promo Round 1 … – Carte promo …"
    assert "49638" in products  # "Display One Piece OP17 FR + Carte promo …"


def _block(pid: int, stock: str = "instock", cats=("pokemon",)) -> str:
    cat_classes = " ".join(f"product_cat-{c}" for c in cats)
    stock_p = "in-stock" if stock == "instock" else "out-of-stock"
    return (
        f'<div class="e-loop-item product post-{pid} {stock} {cat_classes}">'
        f'<h3 class="product_title"><a href="https://pokuji.fr/boutique/p{pid}/">'
        f"Display Pokémon {pid}</a></h3>"
        f'<p class="stock {stock_p}"></p>'
        f'<a class="add_to_cart_button">Voir le produit</a></div>'
    )


def _html(blocks: list[str]) -> str:
    return "<html><body>" + "".join(blocks) + "</body></html>"


# What the site serves past the end of a listing (see fixtures/pokuji_past_end.html).
END = '<html><body><div class="e-loop-nothing-found-message">Aucun produit</div></body></html>'
PAST_END = FIXTURES / "pokuji_past_end.html"


def _fake_site(pages: dict[tuple[str, int], str], calls: list[str]):
    def fake_get(url, **kwargs):
        calls.append(url)
        page = 1
        if "/page/" in url:
            page = int(url.rstrip("/").rsplit("/", 1)[1])
        listing = next(k for k in ("precommandes", "pokemon", "one-piece") if f"/{k}/" in url)
        return pages.get((listing, page), END)

    return fake_get


def test_fetch_stops_each_archive_at_its_first_sold_out_page(monkeypatch):
    """Pre-order shelf (2 pages, real fixtures) + Pokémon archive (page 1 all
    in stock, page 2 turns sold out) + One Piece archive (page 1 already turns)
    = 6 requests (page 2 of the shelf is short, so page 3 must prove the end),
    where reading both archives to their end would cost ~18 pages of ~1 MB."""
    scraper = Pokuji(http=None)
    calls: list[str] = []
    pages = {
        ("precommandes", 1): FIXTURE_PAGE1.read_text(encoding="utf-8"),
        ("precommandes", 2): FIXTURE_PAGE2.read_text(encoding="utf-8"),
        ("pokemon", 1): POKEMON_ARCHIVE_P1.read_text(encoding="utf-8"),
        ("pokemon", 2): _html([_block(i) for i in range(1, 11)] + [_block(i, "outofstock") for i in range(11, 21)]),
        ("pokemon", 3): _html([_block(i, "outofstock") for i in range(21, 41)]),
        ("one-piece", 1): ONE_PIECE_ARCHIVE_P1.read_text(encoding="utf-8"),
    }
    monkeypatch.setattr(scraper, "get", _fake_site(pages, calls))

    products = list(scraper.fetch())

    assert len(calls) == 6
    assert any("/precommandes/page/3/" in u for u in calls)
    assert not any("/pokemon/page/3/" in u for u in calls)
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids))
    by_id = {p.id: p for p in products}
    # on both the shelf and the archive: the shelf's reading wins
    assert by_id["48476"].availability == Availability.PREORDER
    assert by_id["44184"].availability == Availability.IN_STOCK
    assert by_id["20"].availability == Availability.OUT_OF_STOCK


def test_archive_is_read_to_its_end_when_the_stock_first_order_breaks(monkeypatch):
    scraper = Pokuji(http=None)
    calls: list[str] = []
    pages = {
        ("pokemon", 1): _html([_block(1), _block(2, "outofstock"), _block(3)]),  # broken order
        ("pokemon", 2): _html([_block(4, "outofstock"), _block(5), _block(6)]),
        ("pokemon", 3): _html([_block(7)]),  # short page, then the proven end
        ("one-piece", 1): _html([_block(100), _block(101, "outofstock")]),
    }
    monkeypatch.setattr(scraper, "get", _fake_site(pages, calls))

    ids = {p.id for p in scraper.fetch()}

    assert {"1", "3", "5", "6", "7"} <= ids
    assert sum("/pokemon/" in u for u in calls) == 4


def test_empty_archive_page_before_any_sold_out_product_raises(monkeypatch):
    """absence_means_unavailable: a WAF page or broken listing must fail the
    run, never pass for the end of the catalogue (which would mark the rest
    sold out and alert it all back in stock next run)."""
    import pytest

    assert Pokuji.absence_means_unavailable
    scraper = Pokuji(http=None)
    pages = {("pokemon", 1): _html([_block(i) for i in range(1, 21)])}
    monkeypatch.setattr(scraper, "get", _fake_site(pages, []))
    with pytest.raises(ValueError, match="before any sold-out"):
        list(scraper.fetch())


def test_archive_pagination_is_bounded(monkeypatch):
    import pytest
    from sites import pokuji

    scraper = Pokuji(http=None)
    calls: list[str] = []
    full = _html([_block(i) for i in range(1, 21)])

    def fake_get(url, **kwargs):
        calls.append(url)
        return full if "/pokemon/" in url else END

    monkeypatch.setattr(scraper, "get", fake_get)
    with pytest.raises(ValueError, match="page cap"):
        list(scraper.fetch())
    assert sum("/pokemon/" in u for u in calls) == pokuji.MAX_PAGES


# --- proving the end of a listing (absence_means_unavailable: complete or raise)


def _http_error(status: int):
    import requests

    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status}", response=response)


def test_the_real_past_end_page_is_recognised_as_the_end():
    scraper = Pokuji(http=None)
    soup = scraper.soup(PAST_END.read_bytes())
    assert not soup.select("div.e-loop-item.product")
    assert soup.select_one(pokuji_module._END_MARKER)


def test_a_404_past_a_full_last_page_ends_the_listing(monkeypatch):
    """A listing of exactly 20·n products makes the loop ask for page n+1;
    WordPress may answer 404 there, which must end the listing, not fail the
    site on every run."""
    scraper = Pokuji(http=None)
    shelf_p1 = FIXTURE_PAGE1.read_text(encoding="utf-8")  # 20 blocks

    def fake_get(url, **kwargs):
        if url == pokuji_module.PREORDER_LIST:
            return shelf_p1
        if "/precommandes/page/2/" in url:
            raise _http_error(404)
        raise AssertionError("archives not under test")

    monkeypatch.setattr(scraper, "get", fake_get)
    assert len(list(scraper._preorder_blocks())) == 20


def test_a_404_on_the_first_page_still_fails(monkeypatch):
    import pytest
    import requests

    scraper = Pokuji(http=None)

    def fake_get(url, **kwargs):
        raise _http_error(404)

    monkeypatch.setattr(scraper, "get", fake_get)
    with pytest.raises(requests.HTTPError):
        list(scraper._preorder_blocks())


def test_a_blank_preorder_page_raises_instead_of_truncating_the_shelf(monkeypatch):
    """A WAF/challenge page has no products and no end marker. Read as the
    end, it would drop every pre-order after it and the absence flag would
    rewrite them OUT_OF_STOCK — then alert them all back next run."""
    import pytest

    scraper = Pokuji(http=None)
    pages = {
        ("precommandes", 1): FIXTURE_PAGE1.read_text(encoding="utf-8"),
        ("precommandes", 2): "<html><body>Just a moment...</body></html>",
    }
    monkeypatch.setattr(scraper, "get", _fake_site(pages, []))
    with pytest.raises(ValueError, match="neither products nor the end"):
        list(scraper._preorder_blocks())


def test_an_empty_shelf_is_fine_only_with_the_end_marker(monkeypatch):
    import pytest

    scraper = Pokuji(http=None)
    monkeypatch.setattr(scraper, "get", lambda url, **kw: END)
    assert list(scraper._preorder_blocks()) == []
    monkeypatch.setattr(scraper, "get", lambda url, **kw: _html([]))
    with pytest.raises(ValueError):
        list(scraper._preorder_blocks())


def test_a_short_page_followed_by_more_products_raises(monkeypatch):
    """A short page is legitimate only as the last one: products after it mean
    it was truncated."""
    import pytest

    scraper = Pokuji(http=None)
    pages = {
        ("pokemon", 1): _html([_block(i) for i in range(1, 21)]),
        ("pokemon", 2): _html([_block(i) for i in range(21, 26)]),  # short...
        ("pokemon", 3): _html([_block(i, "outofstock") for i in range(26, 46)]),  # ...but not last
    }
    monkeypatch.setattr(scraper, "get", _fake_site(pages, []))
    with pytest.raises(ValueError, match="short page"):
        list(scraper._archive_blocks(pokuji_module.ARCHIVES[0]))


def test_a_short_archive_page_before_any_sold_out_one_raises(monkeypatch):
    """Even when it is the last page: an archive that ends while still in
    stock never reached its sold-out tail, so it is not the whole catalogue."""
    import pytest

    scraper = Pokuji(http=None)
    pages = {
        ("pokemon", 1): _html([_block(i) for i in range(1, 21)]),
        ("pokemon", 2): _html([_block(i) for i in range(21, 26)]),
    }
    monkeypatch.setattr(scraper, "get", _fake_site(pages, []))
    with pytest.raises(ValueError, match="before any sold-out"):
        list(scraper._archive_blocks(pokuji_module.ARCHIVES[0]))

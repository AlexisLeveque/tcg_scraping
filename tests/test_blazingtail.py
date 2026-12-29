from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from bs4 import BeautifulSoup

from scraper.filters import is_french_product
from scraper.models import Availability
from sites.blazingtail import BlazingTail

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "blazingtail.html"


def _parse_fixture():
    scraper = BlazingTail(http=None)  # _parse_block doesn't touch the network
    # UTF-8 throughout on this site — no ISO-8859-1 gotcha like UltraJeux.
    soup = scraper.soup(FIXTURE.read_text(encoding="utf-8"))
    full_names = scraper._full_names(soup)
    return [
        p
        for block in soup.select("article.product-miniature")
        if (p := scraper._parse_block(block, full_names)) is not None
    ]


def test_parses_all_products_on_page():
    products = _parse_fixture()
    # The fixture's "Nouveautés et Précommandes" listing carries 16 products.
    assert len(products) == 16


def test_preorder_product_one_piece_promo_card():
    """'Précommande' badge, price present -> PREORDER (confirmed orderable)."""
    p = next(p for p in _parse_fixture() if p.id == "80366")
    assert p.price == "49,90\xa0€"
    assert p.availability == Availability.PREORDER
    assert p.url == (
        "https://www.blazingtail.fr/80366-100529-monkey-d-luffy-st29-001-"
        "one-piece-magazine-vol21-promo-card-en-japonais.html#/6-etat-neuf"
    )


def test_long_name_is_not_truncated_by_the_grid_title():
    """The grid title is cut at ~64 chars; the JSON-LD name must win.

    Losing the tail drops the language tag, which would make this Japanese
    import read as French and reach the French-only deal channels.
    """
    p = next(p for p in _parse_fixture() if p.id == "80366")
    assert p.name == (
        "Monkey D. Luffy ST29-001 – One Piece Magazine Vol.21 Promo Card - en Japonais"
    )
    assert not p.name.endswith("...")
    assert not is_french_product(p)


def test_all_truncated_grid_titles_are_recovered():
    """No product keeps the theme's ellipsis once JSON-LD names are applied."""
    products = _parse_fixture()
    assert [p.id for p in products if p.name.endswith("...")] == []
    # Two long ETB names are truncated in the grid markup itself.
    etb = next(p for p in products if p.id == "80475")
    assert etb.name.endswith("Coffret Dresseur d’Elite en français")


def test_falls_back_to_grid_title_without_json_ld():
    """A missing/renamed ItemList must degrade, not crash."""
    scraper = BlazingTail(http=None)
    soup = scraper.soup(FIXTURE.read_text(encoding="utf-8"))
    block = next(
        b
        for b in soup.select("article.product-miniature")
        if b.get("data-id-product") == "80366"
    )
    p = scraper._parse_block(block, {})  # no JSON-LD names available
    assert p is not None
    assert p.name.startswith("Monkey D. Luffy ST29-001")


def test_preorder_product_one_piece_display():
    """Second 'Précommande'-badged item -> also PREORDER."""
    p = next(p for p in _parse_fixture() if p.id == "80613")
    assert p.name == "One Piece - The World’s Strongest Warriors - OP17 - en japonais"
    assert p.availability == Availability.PREORDER


def test_category_is_a_short_type_label_from_the_name():
    """The grid has no category text; the type is derived instead.

    Kept short because both notifiers render `category` as the product's
    visible type field.
    """
    by_id = {p.id: p for p in _parse_fixture()}
    assert by_id["80476"].category == "Display"
    assert by_id["80475"].category == "ETB"
    assert by_id["80478"].category == "Blister"
    assert by_id["80607"].category == "Pack"


def test_category_falls_back_to_the_image_alt():
    """The OP17 display's name names no type; only the image alt does."""
    p = next(p for p in _parse_fixture() if p.id == "80613")
    assert "display" not in p.name.lower()
    assert p.category == "Display"


def test_category_prefers_the_name_over_the_alt():
    """Alt copy mentioning another type must not override the real one.

    The alt for a coffret often says "… 8 boosters", which would mislabel it.
    """
    assert BlazingTail._category(
        "Pokémon – Coffret Collection Premium Méga-Amphinobi EX",
        "Coffret avec 8 boosters – Blazing Tail",
    ) == "Coffret"
    assert BlazingTail._category("Produit sans type connu", "") == ""


def test_in_stock_product_no_badge():
    """No product-flags badge, price present -> IN_STOCK."""
    p = next(p for p in _parse_fixture() if p.id == "80476")
    assert p.name == "Pokémon – Display – Nuit Noire – ME05 – en français"
    assert p.availability == Availability.IN_STOCK


def test_pack_badge_is_not_treated_as_availability():
    """'badge pack' is a bundle label, unrelated to stock -> falls through to IN_STOCK."""
    p = next(p for p in _parse_fixture() if p.id == "80607")
    assert p.price == "324,99\xa0€"
    assert p.availability == Availability.IN_STOCK


def test_image_url_extracted():
    p = next(p for p in _parse_fixture() if p.id == "77321")
    assert p.image_url is not None
    assert p.image_url.startswith("https://www.blazingtail.fr/")
    assert p.image_url.endswith(".jpg")


def test_id_uses_data_id_product_not_attribute():
    """Must key off data-id-product (base id), not the pre-selected combination id."""
    p = next(p for p in _parse_fixture() if p.id == "77321")
    assert p.id == "77321"
    assert "77321-62534" in p.url  # url still embeds the combination id, that's fine


def _make_block(*, badge_html: str, price_html: str) -> BeautifulSoup:
    html = f"""
    <article class="product-miniature" data-id-product="99999" data-id-product-attribute="1">
      <a href="/99999-test.html" class="product-miniature__link">
        <ul class="product-flags js-product-flags">{badge_html}</ul>
        <img class="product-miniature__image" src="/img/99999.jpg">
      </a>
      <a href="/99999-test.html"><p class="product-miniature__title">Test Product</p></a>
      <div class="product-miniature__prices">
        <span class="product-miniature__price" aria-label="Prix">{price_html}</span>
      </div>
    </article>
    """
    return BeautifulSoup(html, "html.parser")


def test_out_of_stock_badge_maps_to_out_of_stock():
    """No live out_of_stock example in the fixture (spec gotcha) — exercised via
    an inline snippet mirroring the real markup (badge class 'out_of_stock',
    text 'Indisponible', price still present per spec)."""
    scraper = BlazingTail(http=None)
    soup = _make_block(
        badge_html='<li class="badge out_of_stock">Indisponible</li>',
        price_html="19,99 €",
    )
    block = soup.select_one("article.product-miniature")
    product = scraper._parse_block(block)
    assert product is not None
    assert product.availability == Availability.OUT_OF_STOCK


def test_new_badge_without_the_precommande_label_is_not_a_preorder():
    """`new` is PrestaShop's built-in *new product* flag, relabelled here.

    If the shop ever shows the stock "Nouveau" label, an in-stock item must not
    be read as an open pre-order (which would fire a false PREORDER_OPEN and a
    spurious RELEASED once it flipped back).
    """
    scraper = BlazingTail(http=None)
    soup = _make_block(
        badge_html='<li class="badge new">Nouveau</li>', price_html="19,99 €"
    )
    product = scraper._parse_block(soup.select_one("article.product-miniature"))
    assert product is not None
    assert product.availability == Availability.IN_STOCK


def test_new_badge_with_precommande_label_is_a_preorder():
    """The label this shop actually uses still maps to PREORDER."""
    scraper = BlazingTail(http=None)
    soup = _make_block(
        badge_html='<li class="badge new">Précommande</li>', price_html="19,99 €"
    )
    product = scraper._parse_block(soup.select_one("article.product-miniature"))
    assert product is not None
    assert product.availability == Availability.PREORDER


def test_stock_badge_wins_over_a_preceding_pack_badge():
    """Several flags can coexist; a 'pack' label must not mask the stock badge."""
    scraper = BlazingTail(http=None)
    soup = _make_block(
        badge_html=(
            '<li class="badge pack">Pack</li>'
            '<li class="badge out_of_stock">Indisponible</li>'
        ),
        price_html="19,99 €",
    )
    block = soup.select_one("article.product-miniature")
    product = scraper._parse_block(block)
    assert product is not None
    assert product.availability == Availability.OUT_OF_STOCK


def _listing(ids) -> str:
    """A listing page holding one minimal product block per id."""
    return "".join(
        f"""
        <article class="product-miniature" data-id-product="{i}">
          <a href="/{i}-test.html" class="product-miniature__link"></a>
          <p class="product-miniature__title">Pokémon Display {i}</p>
          <span class="product-miniature__price">19,99 €</span>
        </article>
        """
        for i in ids
    )


def _fetch_with(body):
    """Run fetch() over the Nouveautés listing alone, answered with ``body``;
    return (products, urls)."""
    scraper = BlazingTail(http=None)
    scraper._listings = BlazingTail._listings[:1]
    urls: list[str] = []

    def fake_get(url):
        urls.append(url)
        return body

    scraper.get = fake_get
    return list(scraper.fetch()), urls


def test_a_listing_costs_one_request(caplog):
    products, urls = _fetch_with(FIXTURE.read_text(encoding="utf-8"))
    assert urls == ["https://www.blazingtail.fr/2060-nouveautes?resultsPerPage=96"]
    # 16 on the page, less two single cards and two portfolios.
    assert len(products) == 12
    assert "listing may be truncated" not in caplog.text


def test_a_full_page_warns_that_the_listing_may_be_truncated(caplog):
    """There is no page 2 to ask for, so outgrowing the page must be loud."""
    size = BlazingTail._page_size
    products, urls = _fetch_with(_listing(range(1, size + 1)))
    assert len(urls) == 1
    assert len(products) == size
    assert "listing may be truncated" in caplog.text


def test_a_page_size_the_shop_ignores_warns(caplog):
    """32 tiles of an announced 47: short of 96, yet not the whole listing."""
    products, _ = _fetch_with(DISPLAY_POKEMON.read_text(encoding="utf-8"))
    assert len(products) == 32
    assert "shows 32 of 47 products - listing may be truncated" in caplog.text


def test_no_price_maps_to_coming_soon():
    """Defensive fallback (spec: not observed live) — no price span at all."""
    scraper = BlazingTail(http=None)
    html = """
    <article class="product-miniature" data-id-product="88888" data-id-product-attribute="1">
      <a href="/88888-test.html" class="product-miniature__link">
        <ul class="product-flags js-product-flags"><li class="badge new">Précommande</li></ul>
      </a>
      <a href="/88888-test.html"><p class="product-miniature__title">No Price Product</p></a>
      <div class="product-miniature__prices"></div>
    </article>
    """
    soup = BeautifulSoup(html, "html.parser")
    block = soup.select_one("article.product-miniature")
    product = scraper._parse_block(block)
    assert product is not None
    assert product.price is None
    assert product.availability == Availability.COMING_SOON


# --- per-type categories (audit 2026-10-03) ----------------------------------

DISPLAY_POKEMON = FIXTURE.parent / "blazingtail_display_pokemon.html"  # live, page 1 of 2
DISPLAY_ONE_PIECE = FIXTURE.parent / "blazingtail_display_one_piece.html"  # live


def _fetch_catalogue():
    """fetch() over every listing: Nouveautés, the two display fixtures, and an
    empty page for every other category."""
    routes = {
        "2060-nouveautes": FIXTURE,
        "1321-display-pokemon": DISPLAY_POKEMON,
        "2059-display-one-piece": DISPLAY_ONE_PIECE,
    }
    scraper = BlazingTail(http=None)
    urls: list[str] = []

    def fake_get(url):
        urls.append(url)
        slug = url.split("/")[3].split("?")[0]
        if slug in routes:
            return routes[slug].read_text(encoding="utf-8")
        return ""

    scraper.get = fake_get
    return list(scraper.fetch()), urls


def test_fetch_reads_every_sealed_category():
    """Before 2026-10-03 only Nouveautés was read, so a product that left it
    froze in its last state and older displays were never tracked."""
    _, urls = _fetch_catalogue()
    assert [u.split("?")[0] for u in urls] == [l[1] for l in BlazingTail._listings]


def test_no_request_carries_a_page_parameter_or_a_refused_size():
    """Cloudflare challenges any ``page=`` (2026-12-26) and the shop refuses
    ``resultsPerPage=100`` and up: either one 403s the whole site."""
    _, urls = _fetch_catalogue()
    for url in urls:
        query = parse_qs(urlsplit(url).query)
        assert set(query) == {"resultsPerPage"}
        assert int(query["resultsPerPage"][0]) <= 96


def test_displays_outside_nouveautes_are_fetched():
    products, _ = _fetch_catalogue()
    by_id = {p.id: p for p in products}
    ev02 = by_id["68244"]  # Display Évolutions à Paldea EV02
    assert ev02.availability == Availability.IN_STOCK
    assert ev02.category == "Display Pokémon"
    assert "73823" in by_id  # Display Équilibre Parfait ME03
    assert "73791" in by_id  # OP08 JP, One Piece displays category


def test_each_id_is_yielded_once_with_the_category_label():
    """OP17 is both new and a One Piece display: one product, game-labelled."""
    products, _ = _fetch_catalogue()
    assert len({p.id for p in products}) == len(products)
    op17 = next(p for p in products if p.id == "80613")
    assert op17.category == "Display One Piece"
    # The later listing's copy wins (the live display page shows it in stock).
    assert op17.availability == Availability.IN_STOCK


def test_a_title_without_the_game_is_tracked_through_its_category():
    """A title that does not name the game still gets it from its category."""
    import config
    from scraper.filters import is_target

    scraper = BlazingTail(http=None)
    soup = scraper.soup(_listing(["69739"]).replace("Pokémon Display 69739", "Display CSV1C en chinois"))
    product = scraper._parse_block(soup.select_one("article.product-miniature"))
    assert not is_target(product, config.KEYWORDS, config.EXCLUDE_KEYWORDS)

    scraper._listings = (
        ("Pokémon", "https://www.blazingtail.fr/1326-cartes-pokemon-chinoises", 96),
    )
    scraper.get = lambda url: str(soup)
    (product,) = list(scraper.fetch())
    assert product.category == "Display Pokémon"
    assert is_target(product, config.KEYWORDS, config.EXCLUDE_KEYWORDS)


def test_json_ld_names_are_unescaped():
    products, _ = _fetch_catalogue()
    op14 = next(p for p in products if p.id == "73743")
    assert "D'Azur" in op14.name and "&#039;" not in op14.name


@pytest.mark.parametrize(
    "slug, size",
    [("1325-cartes-pokemon-japonaises", 32), ("1326-cartes-pokemon-chinoises", 96)],
)
@pytest.mark.parametrize("last_in_stock", [False, True])
def test_singles_heavy_categories_read_their_first_items_only(
    slug, size, last_in_stock, caplog
):
    """1325 and 1326 hold 10,000+ products, nearly all single cards: in-stock
    sealed items lead page 1, so being cut off there is by design — unless
    the cut falls among in-stock items, which would then go unseen."""
    scraper = BlazingTail(http=None)
    scraper._listings = tuple(l for l in BlazingTail._listings if slug in l[1])
    urls: list[str] = []
    full = _listing(range(1, size + 1))
    if not last_in_stock:
        head, tail = full.rsplit("</article>", 1)
        badge = '<ul class="product-flags"><li class="out_of_stock">Rupture</li></ul>'
        full = f"{head}{badge}</article>{tail}"

    def fake_get(url):
        urls.append(url)
        return full

    scraper.get = fake_get
    list(scraper.fetch())
    assert urls == [f"https://www.blazingtail.fr/{slug}?resultsPerPage={size}"]
    assert ("listing may be truncated" in caplog.text) is last_in_stock


def test_single_cards_and_portfolios_are_dropped():
    from sites.blazingtail import is_excluded

    assert is_excluded("Carte Pokémon Japonaise Mew 1/18 Southern Islands")
    assert is_excluded("Carte One Piece Luffy Pastèque - Natsucomi 2026 - Japonais")
    assert is_excluded("Monkey D. Luffy ST29-001 – One Piece Magazine Vol.21 Promo Card - en Japonais")
    assert is_excluded("Pokémon - Portfolio 9 cases - Nuit Noire - ME05")
    assert not is_excluded("Pokémon - Display Pokémon - Stellar Miracle - SV7 - en japonais")
    assert not is_excluded("Pokémon - Coffret Premium - avec carte promo - en français")

    products, _ = _fetch_catalogue()
    assert "80366" not in {p.id for p in products}  # the ST29-001 promo card

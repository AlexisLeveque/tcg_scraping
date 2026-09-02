from pathlib import Path

from scraper.models import Availability
from sites.nippontcg import NipponTCG

FIXTURE_COFFRETS = Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg.html"
FIXTURE_DISPLAYS = (
    Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg_displays.html"
)


def _parse_fixture(path: Path):
    scraper = NipponTCG(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(path.read_text(encoding="utf-8"))
    return [
        p
        for block in soup.select("article.js-product-miniature")
        if (p := scraper._parse_block(block)) is not None
    ]


def test_parses_all_products_on_coffrets_listing():
    products = _parse_fixture(FIXTURE_COFFRETS)
    assert len(products) == 115


def test_parses_all_products_on_displays_listing():
    products = _parse_fixture(FIXTURE_DISPLAYS)
    assert len(products) == 91


def test_availability_breakdown_matches_spec():
    """206 products across both fixtures split 83/111/8/3/1 per the spec's table."""
    products = _parse_fixture(FIXTURE_COFFRETS) + _parse_fixture(FIXTURE_DISPLAYS)
    assert len(products) == 206

    in_stock = [p for p in products if p.availability == Availability.IN_STOCK]
    preorder = [p for p in products if p.availability == Availability.PREORDER]
    out_of_stock = [p for p in products if p.availability == Availability.OUT_OF_STOCK]

    assert len(in_stock) == 83
    assert len(preorder) == 8
    # 111 "Bientôt de retour" + 3 "Précommandes épuisées" + 1 disabled "Pré
    # commander" (id 283) == 115 total OUT_OF_STOCK.
    assert len(out_of_stock) == 115


def test_in_stock_product_fields():
    """Enabled button, text 'Ajouter au panier' -> IN_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_DISPLAYS) if p.id == "301")
    assert p.name == "Beyond The Brave - Display Yu-Gi-Oh Japonais Scellé (Booster Box Officielle)"
    assert p.price == "49,95\xa0€"
    assert p.category == "Displays Japonais"
    assert p.availability == Availability.IN_STOCK
    assert p.release is None
    assert p.url == (
        "https://www.nippontcg.fr/displays-japonais/"
        "beyond-the-brave-display-yu-gi-oh-japonais-scelle-booster-box-officielle"
    )
    assert p.image_url == (
        "https://www.nippontcg.fr/1694-home_default/"
        "beyond-the-brave-display-yu-gi-oh-japonais-scelle-booster-box-officielle.jpg"
    )


def test_out_of_stock_bientot_de_retour_product():
    """Disabled button, text 'Bientôt de retour' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_COFFRETS) if p.id == "288")
    assert p.name == "Shanks Starter Deck ST-23 (Édition Japonaise)"
    assert p.price == "9,95\xa0€"
    assert p.category == "Coffrets & Éditions Spéciales"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.release is None


def test_preorder_open_product():
    """Enabled button, text 'Pré commander', a date badge -> PREORDER (orderable now)."""
    p = next(p for p in _parse_fixture(FIXTURE_COFFRETS) if p.id == "247")
    assert p.name == (
        "ONE PIECE Promo Card Luffy ST29-001 (Weekly Shonen Jump) – Édition Japonaise"
    )
    assert p.price == "49,95\xa0€"
    assert p.category == "Précommandes"
    assert p.release == "Disponible le 15/09/2026"
    assert p.availability == Availability.PREORDER


def test_out_of_stock_precommandes_epuisees_product():
    """Disabled button, text 'Précommandes épuisées' -> OUT_OF_STOCK."""
    p = next(p for p in _parse_fixture(FIXTURE_DISPLAYS) if p.id == "300")
    assert p.name == "Dawn of Palpagos (BP01) - Display Palworld Japonais Scellé (Booster Box Officielle)"
    assert p.price == "69,95\xa0€"
    assert p.category == "Précommandes"
    assert p.availability == Availability.OUT_OF_STOCK


def test_disabled_preorder_button_is_out_of_stock_not_preorder():
    """Id 283: disabled button that still reads 'Pré commander' -> OUT_OF_STOCK.

    The button text alone is not a reliable signal — only `disabled` is. This
    withdrawn listing (badge "Ce produit n'est plus disponible à la vente.")
    still has a date badge and "Pré commander" text, which is exactly what
    would wrongly map to PREORDER if the mapping checked text before the
    `disabled` attribute.
    """
    p = next(p for p in _parse_fixture(FIXTURE_COFFRETS) if p.id == "283")
    assert p.name == (
        "Terastal Gathering Binder Set Évoli - Coffret Pokémon Chinois Scellé (CSV9.5C)"
    )
    assert p.price == "149,95\xa0€"
    assert p.category == "Précommandes"
    assert p.release == "Disponible le 29/06/2026"
    assert p.availability == Availability.OUT_OF_STOCK


class _RecordingHttp:
    """Serves the two fixtures in order and records every URL requested."""

    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.urls = []

    def get_text(self, url, **kwargs):
        self.urls.append(url)
        return self.bodies.pop(0) if self.bodies else ""


def test_fetch_covers_both_listings_in_two_requests():
    """The whole catalogue is 2 requests — the run happens 288x/day."""
    http = _RecordingHttp(
        [
            FIXTURE_COFFRETS.read_text(encoding="utf-8"),
            FIXTURE_DISPLAYS.read_text(encoding="utf-8"),
        ]
    )
    products = list(NipponTCG(http=http).fetch())

    assert len(http.urls) == 2
    assert len(products) == 206
    assert len({p.id for p in products}) == 206


def test_every_request_carries_the_mandatory_q_param():
    """`q=1` is not optional on this site.

    A request carrying `page=` or `resultsPerPage=` without any `q=` companion
    returns a real HTTP 404 (PrestaShop's own "page not found"), so dropping it
    would take the whole site to zero products rather than failing loudly on
    one listing. This guards the single most non-obvious finding in the spec.
    """
    http = _RecordingHttp(
        [
            FIXTURE_COFFRETS.read_text(encoding="utf-8"),
            FIXTURE_DISPLAYS.read_text(encoding="utf-8"),
        ]
    )
    list(NipponTCG(http=http).fetch())

    assert http.urls, "no requests were made"
    for url in http.urls:
        assert "q=1" in url, f"missing the mandatory q= param: {url}"
        assert "resultsPerPage=300" in url, f"missing the page size: {url}"


def test_pagination_fallback_carries_page_size_and_is_bounded():
    """The growth fallback must keep `resultsPerPage`, and must terminate.

    Without the page size the site falls back to ~12 per page, so covering a
    grown catalogue would cost ~34 requests a run instead of one or two. The
    empty page ends the walk; MAX_PAGES bounds it if the endpoint ever stopped
    honouring `page=`.
    """
    # A listing whose own counter claims more products than the page returned,
    # which is what arms the fallback.
    first = FIXTURE_COFFRETS.read_text(encoding="utf-8").replace(
        "de 115 article", "de 400 article"
    )
    http = _RecordingHttp([first, FIXTURE_DISPLAYS.read_text(encoding="utf-8"), ""])
    scraper = NipponTCG(http=http)
    scraper._list_urls = [scraper._list_urls[0]]

    products = list(scraper.fetch())

    # page 1, then one fallback page that still had products, then an empty one.
    assert len(http.urls) == 3
    assert "page=2" in http.urls[1] and "resultsPerPage=300" in http.urls[1]
    assert "page=3" in http.urls[2]
    # The fallback page re-served ids already seen, so nothing is duplicated.
    assert len({p.id for p in products}) == len(products)

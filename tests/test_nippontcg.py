import re
from pathlib import Path

import config
from scraper.classify import extract_language
from scraper.filters import is_french_product, is_target
from scraper.models import Availability
from sites.nippontcg import MAX_PAGES, NipponTCG, is_excluded

FIXTURE_COFFRETS = Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg.html"
FIXTURE_DISPLAYS = (
    Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg_displays.html"
)
# Live 2026-10-03: the /nos-displays parent (JP + the new CN category) and the
# One Piece coffrets child read for game attribution.
FIXTURE_NOS_DISPLAYS = (
    Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg_nos_displays.html"
)
FIXTURE_ONE_PIECE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "nippontcg_one_piece.html"
)


def _parse_fixture(path: Path):
    """Parse a fixture the way ``fetch`` does — JSON-LD names included.

    The grid titles are truncated, so parsing without ``_full_names`` exercises
    only the fallback path and would let a regression in the JSON-LD recovery
    through unnoticed.
    """
    scraper = NipponTCG(http=None)  # _parse_block doesn't touch the network
    soup = scraper.soup(path.read_text(encoding="utf-8"))
    full_names = scraper._full_names(soup)
    return [
        p
        for block in soup.select("article.js-product-miniature")
        if (p := scraper._parse_block(block, full_names)) is not None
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


def _three_listings():
    """Game child, coffrets parent, displays parent — the order fetch asks."""
    return [
        FIXTURE_ONE_PIECE.read_text(encoding="utf-8"),
        FIXTURE_COFFRETS.read_text(encoding="utf-8"),
        FIXTURE_NOS_DISPLAYS.read_text(encoding="utf-8"),
    ]


def test_fetch_covers_the_catalogue_in_three_requests():
    """2 parents + 1 game child — the run happens 288x/day."""
    http = _RecordingHttp(_three_listings())
    products = list(NipponTCG(http=http).fetch())

    assert len(http.urls) == 3
    assert "/one-piece?" in http.urls[0]
    assert "/nos-displays?" in http.urls[2]
    assert products
    assert all(not is_excluded(p.name) for p in products)


def test_chinese_displays_are_covered():
    """/displays-chinois appeared after recon; /nos-displays is its parent.

    The 2026-10-03 audit found these 10 never seen, two of them pre-orders.
    """
    http = _RecordingHttp(_three_listings())
    by_id = {p.id: p for p in NipponTCG(http=http).fetch()}
    chinese = {"255", "275", "296", "297", "298", "313", "314", "279", "284", "319"}
    assert chinese <= set(by_id)
    for pid in chinese:
        p = by_id[pid]
        assert extract_language(p.name) == "cn"
        assert not is_french_product(p)
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    assert by_id["284"].availability == Availability.PREORDER  # CSV9.5C
    assert by_id["319"].availability == Availability.PREORDER  # 30th C


def test_one_piece_titles_without_the_game_get_it_from_the_listing():
    """"Premium Card Collection …" / "Shanks Starter Deck ST-23" never say "One
    Piece"; they were fetched and dropped by is_target until 2026-10-03."""
    http = _RecordingHttp(_three_listings())
    by_id = {p.id: p for p in NipponTCG(http=http).fetch()}
    for pid in ("340", "339", "288", "245", "244", "223", "202", "154", "152", "150", "149"):
        p = by_id[pid]
        assert "One Piece" in p.category
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name
    # The type half of category survives for pack-count typing and display.
    assert by_id["288"].category == "Coffrets & Éditions Spéciales (One Piece)"
    assert by_id["340"].category == "Précommandes (One Piece)"
    # A product the child does not list keeps its plain category.
    assert "One Piece" not in by_id["269"].category  # ETB Chaos Ascendant


def test_singles_figurines_and_magazines_are_dropped():
    http = _RecordingHttp(_three_listings())
    ids = {p.id for p in NipponTCG(http=http).fetch()}
    for pid in ("173", "229", "238", "142", "246", "235", "266", "332", "295"):
        assert pid not in ids
    # Multi-card promo packs and sealed coffrets stay.
    for pid in ("192", "305", "312", "139"):
        assert pid in ids


def test_is_excluded_matches_tokens():
    assert is_excluded("One Piece – Tournament Promo Pack Vol.1 Franky (Édition JP) – 1 Carte")
    assert is_excluded("Zapétrel de Mashynn 232/SV-P - Carte Promo Pokémon Japonaise Scellée")
    assert is_excluded("ONE PIECE Magazine Hors-Série Vol.20 (Weekly Shonen Jump)")
    assert is_excluded("Pokémon 151 Dream Painting Vol.1 - Blind Box Figurine Chinoise")
    assert is_excluded("Pokémon 30th Celebration (M6a) : Lot Complet 30 Cartes Pikachu")
    # "11 cartes" is not "1 carte"; a figurine inside a coffret is sealed.
    assert not is_excluded("Starter Deck EX ST-30 - 11 Cartes - One Piece")
    assert not is_excluded("Coffret Collector Dracaufeu (Charizard) - Figurine 30th Celebration")
    assert not is_excluded("One Piece – Promotion Pack Vol.1 : Edward Newgate (Édition JP) – 3 Cartes")


def test_every_request_carries_the_mandatory_q_param():
    """`q=1` is not optional on this site.

    A request carrying `page=` or `resultsPerPage=` without any `q=` companion
    returns a real HTTP 404 (PrestaShop's own "page not found"), so dropping it
    would take the whole site to zero products rather than failing loudly on
    one listing. This guards the single most non-obvious finding in the spec.
    """
    http = _RecordingHttp(_three_listings())
    list(NipponTCG(http=http).fetch())

    assert http.urls, "no requests were made"
    for url in http.urls:
        assert "q=1" in url, f"missing the mandatory q= param: {url}"
        assert "resultsPerPage=300" in url, f"missing the page size: {url}"


def _armed_first_page() -> str:
    """The coffrets listing, with its own counter claiming more than it served.

    That mismatch is what arms the growth fallback.
    """
    return FIXTURE_COFFRETS.read_text(encoding="utf-8").replace(
        "de 115 article", "de 400 article"
    )


def _single_listing(http) -> NipponTCG:
    scraper = NipponTCG(http=http)
    scraper._list_urls = [scraper._list_urls[0]]
    scraper._game_urls = []
    return scraper


def test_pagination_fallback_carries_page_size():
    """The growth fallback must keep `resultsPerPage` on every page.

    Without it the site falls back to ~12 per page, so covering a grown
    catalogue would cost ~34 requests a run instead of one or two — at 288
    runs/day that is what this parameter is worth.
    """
    http = _RecordingHttp(
        [_armed_first_page(), FIXTURE_DISPLAYS.read_text(encoding="utf-8"), ""]
    )
    products = list(_single_listing(http).fetch())

    assert len(http.urls) == 3  # page 1, a fallback page with products, an empty one
    assert "page=2" in http.urls[1] and "resultsPerPage=300" in http.urls[1]
    assert "page=3" in http.urls[2]
    assert len({p.id for p in products}) == len(products)


def test_pagination_stops_when_a_page_contributes_no_new_ids():
    """A listing that re-serves rows we already have ends the walk.

    The empty-page check alone does not bound this: an endpoint that stopped
    honouring `page=` and re-served page 1 forever answers 200-with-products
    every time, which would spend the full MAX_PAGES on each of the ~288 daily
    runs. This feeds exactly that — the *same* body for every page.
    """
    body = _armed_first_page()
    http = _RecordingHttp([body, body, body, body])
    products = list(_single_listing(http).fetch())

    # Page 1, then one fallback page whose ids were all already seen. The stub
    # still has bodies left, so stopping here is the dedup check, not exhaustion.
    assert len(http.urls) == 2
    assert http.bodies, "the walk stopped because the stub ran out, not on its own"
    kept = sum(not is_excluded(p.name) for p in _parse_fixture(FIXTURE_COFFRETS))
    assert len(products) == kept
    assert len({p.id for p in products}) == kept


def test_pagination_is_bounded_by_max_pages():
    """An endpoint serving fresh ids forever still stops at MAX_PAGES."""

    class _EndlessHttp:
        """Serves the armed listing with page-unique product ids, forever."""

        def __init__(self):
            self.urls = []
            self._body = _armed_first_page()

        def get_text(self, url, **kwargs):
            self.urls.append(url)
            n = len(self.urls)
            return re.sub(
                r'data-id-product="(\d+)"',
                lambda m: f'data-id-product="{n}_{m.group(1)}"',
                self._body,
            )

    http = _EndlessHttp()
    products = list(_single_listing(http).fetch())

    # Page 1 plus pages 2..MAX_PAGES — never unbounded.
    assert len(http.urls) == MAX_PAGES
    kept = sum(not is_excluded(p.name) for p in _parse_fixture(FIXTURE_COFFRETS))
    assert len(products) == kept * MAX_PAGES
    assert len({p.id for p in products}) == len(products)


def test_titles_are_never_truncated():
    """No product name may reach the core with the theme's ellipsis on it.

    The grid truncates at ~80-90 chars, which drops the trailing language tag
    that `filters.is_french_product` reads — a Japanese import would then reach
    the French-only curated deal channel.
    """
    products = _parse_fixture(FIXTURE_COFFRETS) + _parse_fixture(FIXTURE_DISPLAYS)
    assert len(products) == 206

    truncated = [p.name for p in products if p.name.rstrip().endswith(("...", "…"))]
    assert not truncated, f"{len(truncated)} truncated names: {truncated[:3]}"


def test_json_ld_restores_the_dropped_language_tag():
    """Id 232's grid title loses "Japonais"; the JSON-LD name keeps it.

    Also the one place the entity unescaping shows: the JSON-LD spells the
    apostrophe `&#039;`, which must not reach a Discord card verbatim.
    """
    p = next(p for p in _parse_fixture(FIXTURE_DISPLAYS) if p.id == "232")
    assert p.name == (
        "Adventure On the Island of the Gods (Kami's Island) (OP-15) – "
        "Display One Piece Japonais Scellé (Booster Box Officielle)"
    )
    assert "&#039;" not in p.name


def test_grid_title_is_used_when_the_json_ld_is_missing():
    """A page without an ItemList still yields products, just truncated ones."""
    scraper = NipponTCG(http=None)
    soup = scraper.soup(FIXTURE_DISPLAYS.read_text(encoding="utf-8"))
    for script in soup.select('script[type="application/ld+json"]'):
        script.decompose()

    assert scraper._full_names(soup) == {}
    products = [
        p
        for block in soup.select("article.js-product-miniature")
        if (p := scraper._parse_block(block, {})) is not None
    ]
    assert len(products) == 91

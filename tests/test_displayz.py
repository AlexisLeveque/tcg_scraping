from pathlib import Path

import config
from scraper.deal_alert import is_deal_alert
from scraper.deals import deal_info
from scraper.filters import is_french_product, is_target
from scraper.models import Availability, Game
from sites.displayz import Displayz

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
FIXTURE = FIXTURES / "displayz.html"
FIXTURE_CAT6 = FIXTURES / "displayz_cat6.html"
FIXTURE_CAT13 = FIXTURES / "displayz_cat13.html"

# The real labels the scraper ships, by listing. Tests use these rather than
# ad-hoc strings so a label change has to be made here too — see
# test_japanese_display_names_pass_the_keyword_gate for why that matters.
CAT_DISPLAY, CAT_COFFRET, CAT_JP = (c for _, c in Displayz._listings)


def _parse_fixture(path, category=CAT_COFFRET):
    scraper = Displayz(http=None)  # _parse_block doesn't touch the network
    # Read bytes and let BeautifulSoup sniff the charset (project convention).
    soup = scraper.soup(path.read_bytes())
    return [
        p
        for block in soup.select("article.elementor-section-wrap[data-id-product]")
        if (p := scraper._parse_block(block, category)) is not None
    ]


def test_parses_all_products_on_page():
    # The fixture's own "Il y a 13 produits." total matches the block count.
    products = _parse_fixture(FIXTURE)
    assert len(products) == 13


def test_preorder_open_orderable_now():
    """Préco tag + no out-of-stock badge -> PREORDER."""
    p = next(p for p in _parse_fixture(FIXTURE) if p.id == "294")
    assert p.name == "[Préco]ETB POKÉMON 30 ANS CELEBRATIONS Neuf scellé vérifié"
    assert p.url == (
        "https://displayz.com/294--préco-etb-pokémon-30-ans-"
        "celebrations-neuf-scellé-vérifié.html"
    )
    assert p.price == "149,90\xa0€"
    assert p.availability == Availability.PREORDER
    assert p.category == CAT_COFFRET
    assert p.release is None


def test_preorder_announced_not_yet_orderable():
    """Préco tag + ce-product-badge-out present -> COMING_SOON, not PREORDER."""
    p = next(p for p in _parse_fixture(FIXTURE) if p.id == "296")
    assert "[Préco]" in p.name
    assert p.price == "349,90\xa0€"
    assert p.availability == Availability.COMING_SOON


def test_graduated_preco_slug_is_out_of_stock_not_preorder():
    """Product 259's URL slug still says 'préco' but its current NAME does not
    and the out-of-stock badge is present -> OUT_OF_STOCK. Proves the préco
    check uses the name, never the historical URL slug."""
    p = next(p for p in _parse_fixture(FIXTURE) if p.id == "259")
    assert p.name == "ETB POKÉMON ME2 FLAMMES FANTASMAGORIQUES"
    assert p.url == "https://displayz.com/259--préco-etb-pokémon-me2-flammes-fantasmagoriques.html"
    assert p.availability == Availability.OUT_OF_STOCK


def test_in_stock_no_preco_no_badge():
    p = next(p for p in _parse_fixture(FIXTURE) if p.id == "245")
    assert p.name == "ETB Pokémon M1 MÉGA-ÉVOLUTION LUCARIO Coffret dresseur d'élite"
    assert p.price == "97,90\xa0€"
    assert p.availability == Availability.IN_STOCK


def test_image_url_extracted():
    p = next(p for p in _parse_fixture(FIXTURE) if p.id == "294")
    assert p.image_url == (
        "https://displayz.com/794-product_main_2x/-préco-etb-pokémon-"
        "30-ans-celebrations-neuf-scellé-vérifié.jpg"
    )


def test_shop_brand_is_stripped_from_the_name():
    """"Displayz" (the shop's own brand) must not survive into the name: it
    *contains* "display", so it would type the product as a sealed display."""
    products = _parse_fixture(FIXTURE_CAT6, category=CAT_DISPLAY)
    assert len(products) == 11
    p = next(p for p in products if p.id == "77")
    assert p.name == "Mystery box 2026"
    assert p.price == "29,90\xa0€"
    assert p.availability == Availability.IN_STOCK
    assert p.category == CAT_DISPLAY


def test_mystery_box_is_not_typed_as_a_display():
    """Regression: a 29,90 € mystery box must not reach the curated deal
    channel, nor get a per-booster price off the 36-booster display default.

    It used to do both — via the brand token in its name AND via a
    "Display Pokémon" category label, each of which independently put
    "display" into the text deal_alert and deals match against.
    """
    p = next(p for p in _parse_fixture(FIXTURE_CAT6, category=CAT_DISPLAY) if p.id == "77")
    p.game = Game.POKEMON  # the runner applies game_hint before these run
    assert is_deal_alert(p, config.DEAL_ALERT_RULES) is False
    assert (
        deal_info(
            p,
            config.GREAT_DEAL_THRESHOLD,
            config.DEAL_PACK_DEFAULTS,
            config.GREAT_DEAL_MIN,
        )
        is None
    )


def test_real_displays_are_still_typed_as_displays():
    """The counterpart to the test above: stripping the brand and dropping the
    type word from the label must not stop an actual display from qualifying."""
    # 209,00 €, in stock — a real display under the 210 € display cap.
    p = next(p for p in _parse_fixture(FIXTURE_CAT6, category=CAT_DISPLAY) if p.id == "274")
    p.game = Game.POKEMON
    assert p.name.startswith("Display Pokémon ME3 Équilibre parfait")
    assert is_deal_alert(p, config.DEAL_ALERT_RULES) is True


def test_japanese_display_names_pass_the_keyword_gate():
    """The JP displays are named by set code only — "Display Japonais sv8a
    Terastal Fest ex", no "Pokémon" anywhere — so the category label is the
    only thing carrying the game. Without it the runner's gate drops all 6
    and the site silently stops tracking a third of its catalogue.
    """
    products = _parse_fixture(FIXTURE_CAT13, category=CAT_JP)
    assert len(products) == 6
    assert all("pokemon" not in p.name.lower() for p in products)
    for p in products:
        assert is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS), p.name


def test_japanese_displays_are_not_french():
    """The label also carries the language, which keeps JP imports out of the
    French-only curated deal channels."""
    products = _parse_fixture(FIXTURE_CAT13, category=CAT_JP)
    assert all(not is_french_product(p) for p in products)


def test_japanese_fixture_availability():
    products = _parse_fixture(FIXTURE_CAT13, category=CAT_JP)
    p = next(p for p in products if p.id == "229")
    assert p.name == "Display Japonais s6a Eevee Heroes Neuf et scellé"
    assert p.price == "999,90\xa0€"
    assert p.availability == Availability.IN_STOCK
    assert next(p for p in products if p.id == "234").availability == Availability.OUT_OF_STOCK

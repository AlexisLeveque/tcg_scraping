"""Offline tests for the Le Repaire du Collectionneur scraper.

Fixtures were captured live from the Shopify ``products.json`` API, one per
collection (see specs/lerepaireducollectionneur.md):
  - fixtures/lerepaireducollectionneur_pokemon_francais.json (41, full collection)
  - fixtures/lerepaireducollectionneur_pokemon_japonais.json (26, curated of 195)
  - fixtures/lerepaireducollectionneur_pokemon_chinois.json (22, full)
  - fixtures/lerepaireducollectionneur_pokemon_coreen.json (19, full)
  - fixtures/lerepaireducollectionneur_one_piece.json (23, curated of 61)

All tests call ``_parse_product()`` directly — no network access is required.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scraper.models import Availability
from sites.lerepaireducollectionneur import _COLLECTIONS, Lerepaireducollectionneur

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

FR = FIXTURES / "lerepaireducollectionneur_pokemon_francais.json"
JP = FIXTURES / "lerepaireducollectionneur_pokemon_japonais.json"
CN = FIXTURES / "lerepaireducollectionneur_pokemon_chinois.json"
KR = FIXTURES / "lerepaireducollectionneur_pokemon_coreen.json"
OP = FIXTURES / "lerepaireducollectionneur_one_piece.json"


def _load(fixture_path: Path, handle: str) -> list:
    scraper = Lerepaireducollectionneur(http=None)  # parsing is offline
    category, language = _COLLECTIONS[handle]
    data = json.loads(fixture_path.read_text())
    results = []
    for p in data.get("products", []):
        parsed = scraper._parse_product(p, category, language)
        if parsed is not None:
            results.append(parsed)
    return results


def test_parses_pokemon_francais():
    """41 products in this fixture, none of them single cards (verified
    against the fraction/grading exclusion) -- all 41 parse through."""
    products = _load(FR, "pokemon-francais")
    assert len(products) == 41
    for p in products:
        assert p.category == "Pokémon Français"
        assert p.language == "fr"


def test_multi_variant_uses_cheapest_orderable_price_not_variants_zero():
    """BOOSTER XY ORIGINES ANTIQUES lists Groudon (unavailable) first at
    139.90€; the only orderable variants (Tyranocif/Hoopa) are also 139.90€,
    but availability must be derived from `any(available)`, not variants[0]."""
    products = _load(FR, "pokemon-francais")
    p = next(p for p in products if p.id == "15071716737372")
    assert p.name == "BOOSTER XY ORIGINES ANTIQUES"
    assert p.price == "139.90 €"
    assert p.availability == Availability.IN_STOCK


def test_multi_variant_all_unavailable_falls_back_to_cheapest_listed_price():
    """DISPLAY POKÉMON TERASTAL FESTIVAL EX (SV8A): both variants are
    unavailable, so cheapest_orderable_price falls back to the cheapest
    listed price and availability is OUT_OF_STOCK."""
    products = _load(JP, "pokemon-japonais")
    p = next(p for p in products if p.id == "14757804540252")
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "113.00 €"


def test_release_regex_matches_and_no_preorder_wording_stays_in_stock():
    """DISPLAY POKÉMON MEGA BRAVE (M1L): a "Date de sortie" line is present
    but body_html carries no pre-order wording, and the second variant
    (Sans blister) is orderable -> IN_STOCK with a parsed release string."""
    products = _load(JP, "pokemon-japonais")
    p = next(p for p in products if p.id == "15118167769436")
    assert p.price == "89.00 €"
    assert p.release == "Date de sortie : 1 er aout"
    assert p.availability == Availability.IN_STOCK


def test_available_true_plus_preorder_wording_is_preorder():
    """Booster de 3 Cartes Promo One Piece Saikyo Jump: available:true and
    body_html reads "Précommande..." -> PREORDER (open, orderable now)."""
    products = _load(OP, "one-piece")
    p = next(p for p in products if p.id == "15542163931484")
    assert p.availability == Availability.PREORDER
    assert p.price == "39.99 €"
    assert "Expédition et retrait" in p.release
    assert p.language is None  # one-piece collection: genuinely mixed language


def test_available_false_plus_preorder_wording_is_coming_soon():
    """Coffret Pokémon Chinois Nouvel An Lunaire 2026: available:false and a
    (boilerplate, per spec) pre-order sentence in body_html -> COMING_SOON,
    never collapsed into PREORDER."""
    products = _load(CN, "pokemon-chinois")
    p = next(p for p in products if p.id == "15396258251100")
    assert p.availability == Availability.COMING_SOON


def test_single_card_excluded_when_no_container_keyword():
    """A graded single card (numeric fraction, no sealed-product keyword in
    title/category) is dropped."""
    scraper = Lerepaireducollectionneur(http=None)
    single = {
        "id": 1,
        "title": "Aquali Gold Star FR Ex Gardiens Du Pouvoir 102/108",
        "handle": "aquali-gold-star",
        "body_html": "",
        "variants": [{"price": "50.00", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(single, "Pokémon Français", "fr") is None


def test_grading_token_excluded():
    scraper = Lerepaireducollectionneur(http=None)
    graded = {
        "id": 2,
        "title": "Carte gradée Monkey D. Luffy SP OP05-119 SEC CCC10 Gold Label",
        "handle": "carte-gradee-luffy",
        "body_html": "",
        "variants": [{"price": "200.00", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(graded, "One Piece", None) is None


def test_single_like_title_rescued_by_container_keyword():
    """A title with no fraction/grading token at all is never excluded by this
    filter — e.g. a genuinely sealed set product naming no container word is
    kept (the exclusion only fires when FRACTION_RE/GRADING_RE first match)."""
    scraper = Lerepaireducollectionneur(http=None)
    sealed = {
        "id": 3,
        "title": "Set Cartes One Piece Card Game — Exclusivité V Jump",
        "handle": "set-cartes-one-piece-v-jump",
        "body_html": "",
        "variants": [{"price": "40.00", "available": True}],
        "images": [],
    }
    p = scraper._parse_product(sealed, "One Piece", None)
    assert p is not None
    assert p.name == "Set Cartes One Piece Card Game — Exclusivité V Jump"


def test_single_like_title_rescued_when_container_keyword_present():
    """A title matching FRACTION_RE/GRADING_RE but also naming a sealed-
    product container word is kept, not dropped."""
    scraper = Lerepaireducollectionneur(http=None)
    rescued = {
        "id": 4,
        "title": "Coffret Booster 25/50 Edition Speciale",
        "handle": "coffret-booster-25-50",
        "body_html": "",
        "variants": [{"price": "40.00", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(rescued, "Pokémon Français", "fr") is not None


def test_product_with_no_id_returns_none():
    scraper = Lerepaireducollectionneur(http=None)
    bad = {
        "id": "",
        "title": "Ghost Display Pokemon",
        "handle": "ghost",
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad, "Pokémon Français", "fr") is None


def test_product_with_no_variants_returns_none():
    scraper = Lerepaireducollectionneur(http=None)
    bad = {
        "id": 12345,
        "title": "Variantless Display Pokemon",
        "handle": "variantless",
        "variants": [],
        "images": [],
    }
    assert scraper._parse_product(bad, "Pokémon Français", "fr") is None


def test_product_with_no_handle_returns_none():
    scraper = Lerepaireducollectionneur(http=None)
    bad = {
        "id": 12345,
        "title": "Handleless Display Pokemon",
        "handle": "",
        "variants": [{"price": "9.99", "available": True}],
        "images": [],
    }
    assert scraper._parse_product(bad, "Pokémon Français", "fr") is None


def test_image_url_extracted():
    products = _load(FR, "pokemon-francais")
    p = next(p for p in products if p.id == "14890708074844")
    assert p.image_url == (
        "https://cdn.shopify.com/s/files/1/0821/1044/7964/files/"
        "1-mini-tins-fable-nebuleuse-ev65-561489.png?v=1750065770"
    )


def test_url_built_from_base_and_handle():
    products = _load(FR, "pokemon-francais")
    p = next(p for p in products if p.id == "14890708074844")
    assert p.url == (
        "https://www.lerepaireducollectionneur.fr/products/"
        "1-mini-tins-fable-nebuleuse-ev6-5"
    )


@pytest.mark.parametrize(
    "fixture_path,handle",
    [
        (CN, "pokemon-chinois"),
        (KR, "pokemon-coreen"),
    ],
)
def test_other_collections_parse(fixture_path, handle):
    products = _load(fixture_path, handle)
    assert len(products) > 0
    category, language = _COLLECTIONS[handle]
    for p in products:
        assert p.category == category
        assert p.language == language


def test_pokemon_japonais_drops_single_cards():
    """26 curated products in this fixture, several of them single cards
    (fraction/grading titles) that the exclusion drops -- 14 sealed products
    survive."""
    products = _load(JP, "pokemon-japonais")
    assert len(products) == 14
    for p in products:
        assert p.category == "Pokémon Japonais"
        assert p.language == "jp"


def test_one_piece_drops_single_cards():
    """23 curated products in this fixture; 3 single cards are dropped by the
    fraction/grading exclusion and 6 more lead with "Carte" or "Figurine"
    (2026-10-03 audit) — 14 sealed/other products survive."""
    products = _load(OP, "one-piece")
    assert len(products) == 14
    names = {p.name for p in products}
    assert not any(n.startswith(("Carte ", "Figurine ")) for n in names)
    # Booklets are the Premium Card Collection product line: kept.
    assert any(n.startswith("Livret") for n in names)
    for p in products:
        assert p.category == "One Piece"
        assert p.language is None


def test_preorder_wording_in_an_html_comment_does_not_fire():
    """Regression: the shop's description template carries an invisible
    ``<!-- Encart de livraison / Précommande (Vert) -->`` marker. Matching
    PREORDER_RE on the raw body_html read that comment as pre-order wording
    and announced a plainly buyable display as a pre-order — and would then
    read its sell-out as COMING_SOON, so the restock fired PREORDER_OPEN
    instead of BACK_IN_STOCK. Both regexes run on the visible copy."""
    products = _load(OP, "one-piece")
    p = next(p for p in products if p.id == "15769244827996")
    assert "OP-17" in p.name
    assert p.availability == Availability.IN_STOCK


def test_release_is_trimmed_to_a_whole_word():
    """Regression: RELEASE_RE runs over the tag-stripped body, where every tag
    is already a space, so its character class could only stop on a newline —
    a single-line description took a flat 60 chars and cut mid-word
    ("... la première vague de p"), which is what the embed prints."""
    products = _load(OP, "one-piece")
    p = next(p for p in products if p.id == "15542163931484")
    assert p.release == "Expédition et retrait magasin à partir du 26 août 2026 pour"
    assert not p.release.endswith(" p")


def test_release_keeps_french_spacing_and_drops_the_stray_period_space():
    """Tag-stripping leaves a space before a period, so one sentence rendered
    two ways. Only ``.`` and ``,`` are closed up — French puts a space before
    ``:``, which this shop writes."""
    products = _load(OP, "one-piece")
    releases = [p.release for p in products if p.release]
    assert "Disponibilité & expédition estimées : Décembre 2026." in releases
    assert not any(r.endswith(" .") for r in releases)


def test_missing_image_src_does_not_raise():
    """A Shopify image object with no ``src`` would otherwise raise out of
    fetch() and fail all five collections for the run."""
    scraper = Lerepaireducollectionneur(http=None)
    product = scraper._parse_product(
        {
            "id": 1,
            "handle": "h",
            "title": "Display Pokémon Test",
            "variants": [{"available": True, "price": "10.00"}],
            "images": [{}],
        },
        "Pokémon Français",
        "fr",
    )
    assert product is not None
    assert product.image_url is None


# --- 2026-10-03 coverage audit -------------------------------------------------

COFFRETS = FIXTURES / "lerepaireducollectionneur_coffrets_premium.json"
THIRTIETH = {
    "15809523286364",  # Kanto - Bulbizarre, Salamèche, Carapuce (Japonais)
    "15810300346716",  # Johto - Germignon, Héricendre, Kaiminus (Japonais)
    "15810294645084",  # Hoen - Arcko, Gobou, Poussifeu (Japonais)
}


def test_premium_coffrets_carry_the_30th_celebration_boxes():
    import config
    from scraper.filters import is_target

    assert _COLLECTIONS["coffrets-premium"][0] == "Pokémon"
    # Read after the language collections, whose copy of a shared product wins.
    assert list(_COLLECTIONS)[-1] == "coffrets-premium"
    products = {p.id: p for p in _load(COFFRETS, "coffrets-premium")}
    for pid in THIRTIETH:
        assert is_target(products[pid], config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    # None of the five language collections lists them.
    for path, handle in ((FR, "pokemon-francais"), (JP, "pokemon-japonais"),
                         (CN, "pokemon-chinois"), (KR, "pokemon-coreen"),
                         (OP, "one-piece")):
        assert not THIRTIETH & {p.id for p in _load(path, handle)}


def test_premium_coffrets_read_their_language_off_the_product():
    # A box read only from this mixed shelf must not default to French: None
    # reads as French downstream (deal channels, history.db groups).
    products = {p.id: p for p in _load(COFFRETS, "coffrets-premium")}
    for pid in THIRTIETH:  # "Langue : Japonais (JPN)" + "(Japonais)" in title
        assert products[pid].language == "jp"
    # Title word only, no "Langue :" line.
    classic = next(p for p in products.values() if "CLASSIC BOX" in p.name)
    assert classic.language == "jp"
    # Nothing on the product says: left unknown rather than guessed.
    amphinobi = next(p for p in products.values() if p.name == "COFFRET AMPHINOBI V-UNION")
    assert amphinobi.language is None


def test_a_bare_japon_is_not_a_language():
    from sites.lerepaireducollectionneur import _product_language

    assert _product_language("Coffret X", "Date de sortie au Japon : 2024") is None
    assert _product_language("Coffret X", "Langue : Chinois simplifié") == "cn"


class _StubHttp:
    """Serves each collection's products.json from a dict, offline."""

    def __init__(self, pages: dict[str, dict]):
        self.pages = pages

    def get_text(self, url, **kwargs):
        handle = url.split("/collections/", 1)[1].split("/", 1)[0]
        return json.dumps(self.pages.get(handle, {"products": []}))


def test_a_product_in_two_collections_keeps_its_language_collection_copy():
    shared = json.loads(COFFRETS.read_text())["products"][0]
    scraper = Lerepaireducollectionneur(
        http=_StubHttp({
            "pokemon-japonais": {"products": [shared]},
            "coffrets-premium": {"products": [shared]},
        })
    )
    products = list(scraper.fetch())
    assert len(products) == 1
    assert products[0].language == "jp"
    assert products[0].category == "Pokémon Japonais"

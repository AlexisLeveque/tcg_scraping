import json
from collections import Counter
from pathlib import Path

from scraper.models import Availability
from sites.tcgspeed import TcgSpeed

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PAGE1 = FIXTURES / "tcgspeed_all_p1.json"
PAGE2 = FIXTURES / "tcgspeed_all_p2.json"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text())["products"]


def _parse(products: list[dict]):
    scraper = TcgSpeed(http=None)  # _parse_product doesn't touch the network
    return [p for raw in products if (p := scraper._parse_product(raw)) is not None]


def _all_products():
    return _parse(_load(PAGE1) + _load(PAGE2))


def test_both_fixture_pages_parse_all_products():
    # Page 1 has 250 products (the Shopify page-size cap), page 2 has 135
    # (< 250, last page) = 385 total across the whole "all" collection. 108 of
    # them are accessories, which the plugin drops (2026-10-03 audit).
    assert len(_load(PAGE1)) == 250
    assert len(_load(PAGE2)) == 135
    assert len(_all_products()) == 277


def test_in_stock_pokemon_product_fields():
    p = next(p for p in _all_products() if p.id == "10059379409239")
    assert p.name == "Booster Pokémon EB12 Tempête Argentée Français – Ultra Rare"
    assert p.url == (
        "https://tcgspeed.com/products/"
        "booster-sous-blister-pokemon-eb12-tempete-argentee-version-francaise"
    )
    assert p.price == "14.50 €"
    assert p.availability == Availability.IN_STOCK
    # deliberately unset — see spec gotcha #1: not derived from tags even
    # though this title clearly says "Pokémon".
    assert p.category == ""


def test_out_of_stock_pokemon_product_fields():
    p = next(p for p in _all_products() if p.id == "10059097178455")
    assert p.name == (
        "Booster sous blister Pokémon EB09 Stars Etincelantes Version française"
    )
    assert p.price == "11.97 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == ""


def test_one_piece_out_of_stock_product_fields():
    p = next(p for p in _all_products() if p.id == "10950997967191")
    assert p.name == (
        "Display One Piece Card Game OP-16 L'Heure de la Bataille Décisive "
        "– 24 Boosters sous Sleeves (FR)"
    )
    assert p.price == "168.00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == ""


def test_one_piece_in_stock_product_fields():
    p = next(p for p in _all_products() if p.id == "10945184104791")
    assert p.name == "Display One Piece OP-15 Aventure sur l'Île de Dieu FR | 24 Boosters Officiels"
    assert p.availability == Availability.IN_STOCK
    assert p.category == ""


def test_target_game_products_and_availability_counts():
    # Runs the *real* keyword gate the runner uses, not a title-match stand-in:
    # the coverage argument rests on config.KEYWORDS matching the title or the
    # game label the plugin writes into `category` for titles that imply their
    # game without naming it. Asserting against a local copy of that rule would
    # keep passing if the real gate drifted. (Before the 2026-10-03 fix: 174.)
    import config
    from scraper.filters import is_target

    targets = [
        p for p in _all_products()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(targets) == 249
    counts = Counter(p.availability for p in targets)
    assert counts[Availability.IN_STOCK] == 158
    assert counts[Availability.OUT_OF_STOCK] == 91
    # No pre-order signal exists on this site — see spec's Availability
    # mapping. COMING_SOON/PREORDER must never appear.
    assert counts[Availability.COMING_SOON] == 0
    assert counts[Availability.PREORDER] == 0


def test_release_date_best_effort_parse():
    p = next(p for p in _all_products() if p.id == "10837237530967")
    assert p.release == "02/05/2026"


def test_products_without_release_date_have_none():
    p = next(p for p in _all_products() if p.id == "10059379409239")
    assert p.release is None


def test_product_without_variants_is_skipped():
    scraper = TcgSpeed(http=None)
    raw = {"id": 99, "title": "No variants", "handle": "no-variants", "variants": []}
    assert scraper._parse_product(raw) is None


def test_product_without_id_is_skipped():
    scraper = TcgSpeed(http=None)
    raw = {
        "title": "No id",
        "handle": "no-id",
        "variants": [{"price": "5.00", "available": True}],
    }
    assert scraper._parse_product(raw) is None


def test_product_without_image_src_is_still_parsed():
    scraper = TcgSpeed(http=None)
    raw = {
        "id": 5,
        "title": "Pokémon Booster",
        "handle": "pk-booster",
        "images": [{}],
        "variants": [{"price": "5.00", "available": True}],
    }
    p = scraper._parse_product(raw)
    assert p.image_url is None


# --- 2026-10-03 coverage audit -------------------------------------------------

# A slice of the live `all` collection: sealed products whose title names no
# game, accessories (some naming Pokémon, some not), two products that must
# survive the accessory rule, and other TCGs the shop sells.
COVERAGE = FIXTURES / "tcgspeed_coverage.json"


def _coverage():
    return {p.name: p for p in _parse(_load(COVERAGE))}


def _tracked(products):
    import config
    from scraper.filters import is_target

    return {
        p.name for p in products
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    }


def test_sealed_products_that_never_name_their_game_are_tracked():
    products = _coverage()
    tracked = _tracked(products.values())
    # In stock on the day of the audit, and dropped by the keyword gate until
    # then because nothing on them says "Pokémon"/"One Piece".
    for name in (
        "Display de 36 Boosters EV 01 Ecarlate et Violet Version française",
        "Display Scellé de 36 Boosters EV03 Flammes Obsidiennes Version française",
        "Display scellé 8 Decks EB02 Clash des Rebelles Version française",
        "Elite Trainer Box EV08 Etincelles Déferlantes",
        "Coffret Collection Ultra Premium Amphinobi-ex Version française",
        "Coffret Ultra Premium Dracaufeu X-ex Version française",
    ):
        assert name in tracked, name
        # The bare game name — no type word for pack-count typing to read.
        assert products[name].category == "Pokémon"
    op = products["Pack de 20 Boosters OP-02 Premium – Sous Sleeves Scellés"]
    assert op.category == "One Piece"
    assert op.name in tracked


def test_titles_naming_their_game_or_another_tcg_are_not_labelled():
    products = _coverage()
    assert products["Coffret Pokémon Collection Classeur EV10.5 Flamme Blanche VF"].category == ""
    assert products["Lorcana Chapitre 04 Le retour d'Ursula Trove Box Version française"].category == ""
    magic = "Magic The Gathering Les Secrets de Strixhaven Display scellé de 30 Boosters VF"
    assert products[magic].category == ""
    assert magic not in _tracked(products.values())


def test_accessories_and_wall_prints_are_dropped():
    names = set(_coverage())
    for name in (
        "Portfolio A5 EV07 Couronne Stellaire",
        "Pokémon Portfolio A4 Ultra Pro ME01 Méga Evolution",
        "Tirage encadré Pokemon Ronflex",
        "Poster Pokemon Pikachu Néon",
        # Names what it protects, not what it contains.
        "Protection Acrylique Phoenix Shield pour Bundle 10 Boosters Pokémon",
        "Deck Box Pokemon Pikachu",
        "Phoenix Shield – Boîte de 50 Toploaders Standard",
    ):
        assert name not in names, name
    # A binder sold with a sealed booster inside, and the 30th-anniversary
    # "Collection Poster" coffret: sealed product, kept.
    assert "Portfolio Pokémon ME05 Nuit Noire – 180 Cartes + 1 Booster Officiel Français" in names
    assert "Pokémon 30e Anniversaire – Collection Poster – Artikodin, Électhor & Sulfura" in names
    assert "Coffret Pokémon Collection Classeur EV10.5 Flamme Blanche VF" in names


def test_known_gap_a_title_with_no_code_and_no_product_line_word():
    # Documented residue: nothing in this title is Pokémon-only vocabulary.
    p = _coverage()["Coffret Electrode V de Huisi Version française"]
    assert p.category == ""


def test_accessory_rule_is_the_plugins_own_not_classify():
    # `classify` describes products and never selects them (CLAUDE.md,
    # "Product classification"): the exclusion is local token rules.
    import inspect

    import sites.tcgspeed as module
    from sites.tcgspeed import _is_accessory

    assert "from scraper.classify import" not in inspect.getsource(module)
    # Accessory word before the sealed product's name, or with none at all.
    assert _is_accessory("Protection Acrylique pour Elite Trainer Box")
    assert _is_accessory("Ultimate Guard Boulder 100+ Quandrix – Secrets of Strixhaven")
    assert _is_accessory("Deck Box Gardevoir")
    # Sealed product named first, or a booster sold with it.
    assert not _is_accessory("Coffret Pokémon Collection Classeur EV10.5 Flamme Blanche VF")
    assert not _is_accessory("Portfolio A4 180 cartes EB12 Tempête Argentée + Booster EB12")
    assert not _is_accessory("Deck de Combat Deoxys Version française")
    assert not _is_accessory("Pokémon 30e Anniversaire – Collection Poster – Artikodin")

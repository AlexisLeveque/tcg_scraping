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
    # (< 250, last page) = 385 total across the whole "all" collection.
    assert len(_load(PAGE1)) == 250
    assert len(_load(PAGE2)) == 135
    assert len(_all_products()) == 385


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
    # this site leaves `category` empty on purpose (spec gotcha #1), so the
    # whole coverage argument rests on config.KEYWORDS matching the title
    # alone. Asserting against a local copy of that rule would keep passing
    # if the real gate drifted.
    import config
    from scraper.filters import is_target

    targets = [
        p for p in _all_products()
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert len(targets) == 174
    counts = Counter(p.availability for p in targets)
    assert counts[Availability.IN_STOCK] == 119
    assert counts[Availability.OUT_OF_STOCK] == 55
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

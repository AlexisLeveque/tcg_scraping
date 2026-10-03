import json
from collections import Counter
from pathlib import Path

from scraper.filters import normalize
from scraper.models import Availability
from sites.masterset import Masterset, _is_merch

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_P1 = FIXTURES / "masterset_pokemon_p1.json"
POKEMON_P2 = FIXTURES / "masterset_pokemon_p2.json"
POKEMON_P3 = FIXTURES / "masterset_pokemon_p3.json"
ONE_PIECE = FIXTURES / "masterset_one_piece.json"


def _load(path: Path) -> list[dict]:
    # Explicit encoding: the fixtures are UTF-8 (accented French titles, Korean
    # and Japanese set names) and read_text() would otherwise decode with the
    # machine's locale — ASCII under LANG=C, which fails on the first "Boîte".
    return json.loads(path.read_text(encoding="utf-8"))["products"]


def _parse(products: list[dict], category: str):
    scraper = Masterset(http=None)  # _parse_product doesn't touch the network
    return [
        p
        for raw in products
        if (p := scraper._parse_product(raw, category)) is not None
    ]


def _pokemon_products():
    return (
        _parse(_load(POKEMON_P1), "Pokémon")
        + _parse(_load(POKEMON_P2), "Pokémon")
        + _parse(_load(POKEMON_P3), "Pokémon")
    )


def _one_piece_products():
    return _parse(_load(ONE_PIECE), "One Piece")


def test_pokemon_fixtures_parse_all_products_across_three_pages():
    # 250 (page 1) + 250 (page 2) + 81 (page 3, < 250 -> stop) = 581 raw
    # products, of which 44 are merchandise (caps, plushies, figures, ...).
    assert len(_pokemon_products()) == 581 - 44


def test_one_piece_fixture_parses_all_products():
    # Single page, 104 < 250 -> stop after page 1; 2 of them are playmats.
    assert len(_one_piece_products()) == 104 - 2


def test_availability_matches_the_raw_signals_for_every_product():
    """Availability is derived from the source fields, for all 685 products.

    Checked as a property against each raw product rather than as hardcoded
    totals, so refreshing the fixtures (stock moves constantly) can't break
    this on a count mismatch that says nothing about which rule regressed.
    """
    raws = (
        [(r, "Pokémon") for path in (POKEMON_P1, POKEMON_P2, POKEMON_P3) for r in _load(path)]
        + [(r, "One Piece") for r in _load(ONE_PIECE)]
    )
    scraper = Masterset(http=None)
    seen = Counter()
    for raw, category in raws:
        product = scraper._parse_product(raw, category)
        if _is_merch(raw["title"], raw["tags"]):
            assert product is None, raw["title"]
            continue
        available = bool(raw["variants"][0].get("available"))
        is_preorder = "precommande" in normalize(raw["title"])
        if is_preorder:
            expected = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            expected = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
        assert product.availability == expected, raw["title"]
        seen[expected] += 1

    # The states the live catalogue actually exercises must all stay covered,
    # so a fixture refresh that flattens one of them fails loudly here.
    assert seen[Availability.IN_STOCK] > 0
    assert seen[Availability.OUT_OF_STOCK] > 0
    assert seen[Availability.COMING_SOON] > 0


def test_pokemon_in_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "16002138341701")
    assert p.name == "Pokémon [KR] - Boîte de 30 Boosters -  sv7a Paradise Dragona"
    assert p.url == (
        "https://masterset.store/products/"
        "pokemon-kr-boite-de-30-boosters-sv7a-paradise-dragona"
    )
    assert p.price == "65.00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"


def test_pokemon_out_of_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "15994003521861")
    assert p.name == (
        "Coffret Légendes Brillantes Collection Pouvoirs Premium Ho-Oh GX "
        "(trou scellage)"
    )
    assert p.price == "360.00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Pokémon"


def test_one_piece_coming_soon_product():
    p = next(p for p in _one_piece_products() if p.id == "15732262797637")
    assert p.name == "[PRECOMMANDE] One Piece CG - Double Pack Set - DP10 [EN]"
    assert p.url == (
        "https://masterset.store/products/precommande-one-piece-cg-double-pack-set-dp10-en"
    )
    assert p.price == "12.50 €"
    assert p.release == "03/04/2026"
    assert p.availability == Availability.COMING_SOON
    assert p.category == "One Piece"


def test_pokemon_product_without_game_name_in_title_still_gets_category():
    """Gotcha #1: category must be hardcoded, never read from product_type.

    This product's title contains neither "pokemon" nor "pokémon", yet it
    lives in the `pokemon` master collection and must still be tagged
    category="Pokémon" so the central keyword filter doesn't drop it.
    """
    p = next(p for p in _pokemon_products() if p.id == "15997260104005")
    assert p.name == (
        "ETB (Coffret dresseur d'élite) - Necrozma - Ultra Prisme - SL05 - "
        "Français (+ acrylique)"
    )
    assert p.category == "Pokémon"
    assert p.price == "480.00 €"
    assert p.availability == Availability.IN_STOCK


def test_open_preorder_maps_to_preorder():
    """The forward-looking branch no live product exercises yet (spec gotcha #3)."""
    scraper = Masterset(http=None)
    raw = {
        "id": 99,
        "title": "[PRECOMMANDE] One Piece CG - Booster - OP99 [EN]",
        "handle": "op99-booster",
        "variants": [{"price": "18.00", "available": True}],
    }
    p = scraper._parse_product(raw, "One Piece")
    assert p.availability == Availability.PREORDER


def test_preorder_title_match_is_accent_insensitive():
    scraper = Masterset(http=None)
    for prefix in ("PRECOMMANDE", "Précommande", "précommande"):
        raw = {
            "id": 100,
            "title": f"[{prefix}] Pokémon - Display - SV10",
            "handle": "sv10-display",
            "variants": [{"price": "150.00", "available": False}],
        }
        p = scraper._parse_product(raw, "Pokémon")
        assert p.availability == Availability.COMING_SOON, prefix


def test_product_without_image_src_is_still_parsed():
    """A missing image entry must not raise out of fetch()."""
    scraper = Masterset(http=None)
    raw = {
        "id": 101,
        "title": "Pokémon - Booster",
        "handle": "pk-booster",
        "images": [],
        "variants": [{"price": "5.00", "available": True}],
    }
    p = scraper._parse_product(raw, "Pokémon")
    assert p.image_url is None


def test_product_without_id_or_variants_is_skipped():
    scraper = Masterset(http=None)
    assert scraper._parse_product({"title": "No id"}, "Pokémon") is None
    assert scraper._parse_product({"id": 1, "title": "No variants"}, "Pokémon") is None


def test_fetch_dedupes_same_run_duplicate_ids(monkeypatch):
    """A product surfacing twice within a run yields once, not twice."""
    import sites.masterset as masterset

    scraper = Masterset(http=None)
    shared = {
        "id": 42,
        "title": "Pokémon - Crossover",
        "handle": "crossover",
        "variants": [{"price": "10.00", "available": True}],
    }
    monkeypatch.setattr(
        masterset, "iter_collection_products", lambda scraper, handle: iter([shared])
    )
    products = list(scraper.fetch())
    assert [p.id for p in products] == ["42"]
    # First listing wins, so the category is the first collection's ("Pokémon"),
    # not silently retagged by the One Piece pass — a wrong category here would
    # route the product to the wrong Discord channel.
    assert products[0].category == "Pokémon"


def _raw(title: str, tags: list[str]) -> dict:
    return {
        "id": 9,
        "title": title,
        "handle": "x",
        "tags": tags,
        "variants": [{"price": "20.00", "available": True}],
    }


def test_merch_is_dropped_on_the_store_tags():
    """~50 tracked items were caps, plushies, figures and the like (audit
    2026-10-03); the store tags them, and that is what is read."""
    scraper = Masterset(http=None)
    for title, tags in [
        ("Casquette Pokemon Ronflex", ["PD", "pokemon", "vetement", "vetement poké"]),
        ("Pokémon Peluche Carapuce avec écharpe 20 cm", ["PD", "pokemon"]),
        ("Pokemon Figurine - POP - 9cm - GIVRALI", ["figurine poké", "PD", "pokemon"]),
        ("Re-Ment - Lot de 6 boîtes mystères - Pokémon Pocket Bonsai 3", ["figurine", "pokemon"]),
        ("Pokémon - Binder 12 cases - Aquali", ["accessoires", "pokemon", "rangements"]),
    ]:
        assert scraper._parse_product(_raw(title, tags), "Pokémon") is None, title


def test_untagged_merch_is_dropped_on_title_tokens():
    scraper = Masterset(http=None)
    for title, tags in [
        ("Carte-cadeau MASTERSET", ["pokemon", "tcg"]),
        ("Pokemon [Chinois] - Magnet Collect - 151 Journey", ["cn", "pokemon"]),
        ("Pokémon [Chinois] - Blind box 151C Figure set", ["cn", "coffrets", "pokemon"]),
        ("One Piece CG - Tapis de Jeu + 1 Carte Promo - Limited Edition Vol.3", ["op", "tcg"]),
    ]:
        assert scraper._parse_product(_raw(title, tags), "Pokémon") is None, title


def test_sealed_products_near_the_merch_rules_are_kept():
    """A figure coffret is tagged "coffrets", and "accessoires" also tags a
    sealed portfolio with a booster, so neither may count as merch."""
    scraper = Masterset(http=None)
    for title, tags in [
        ("Coffret Collection avec figurine Méga-Lucario ex", ["coffrets", "pokemon"]),
        ("Coffret 4 boosters - 1 figurine - Arceus V", ["coffrets", "pokemon"]),
        ("Pokémon - Portfolio Pikachu + Booster - ME01 Méga-Évolution", ["accessoires", "binder", "pokemon"]),
        ("POKEMON - Calendrier des fêtes 2024", ["coffrets", "pokemon"]),
        # A coffret carrying a playmat is a coffret (review): the "coffrets"
        # tag and the sealed container both outrank "tapis de jeu".
        ("Coffret Ultra Premium Amphinobi EX - 16 Boosters + Tapis de jeu", ["coffrets", "pokemon"]),
        ("Pokémon - Collection Tapis de jeu", ["coffrets", "pokemon"]),
        ("Pokémon - Coffret Tapis de jeu avec 6 boosters", ["pokemon"]),
    ]:
        assert scraper._parse_product(_raw(title, tags), "Pokémon") is not None, title

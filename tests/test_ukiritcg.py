import json
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.ukiritcg import UkiriTCG

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "ukiritcg.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _products(data=DATA) -> dict:
    urls = []

    def fake_get(url: str) -> str:
        urls.append(url)
        return json.dumps(data)

    s = UkiriTCG(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    out = {p.id: p for p in s.fetch()}
    assert len(urls) == 1 and "/products.json?limit=250" in urls[0]
    return out


def test_singles_and_gift_scoped_out():
    products = _products()
    assert len(DATA["products"]) == 20
    assert len(products) == 18
    assert "10905896255816" not in products  # single
    assert "10934398058824" not in products  # gift


def test_in_stock_pokemon_display():
    p = _products()["10994104762696"]
    assert p.name == "Display Aura Seeker (M7) – Japonais"
    assert p.url == "https://ukiritcg.com/products/" + next(
        x["handle"] for x in DATA["products"] if str(x["id"]) == p.id
    )
    assert p.price == "59.99 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon Display"
    assert p.language == "jp"
    assert p.image_url


def test_out_of_stock():
    p = _products()["10977766867272"]
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.price == "199.99 €"
    assert p.language == "fr"


def test_one_piece_category_and_targeting():
    products = _products()
    p = products["10905926140232"]
    assert p.category == "One Piece Display"
    assert p.availability == Availability.OUT_OF_STOCK
    # Titles omitting the game must still be tracked via the category.
    tracked = [
        x
        for x in products.values()
        if is_target(x, config.KEYWORDS, config.EXCLUDE_KEYWORDS)
    ]
    assert any(x.id == "10977766867272" for x in tracked)
    assert any(x.id == "10905926140232" for x in tracked)


def test_every_product_has_price_and_game_category():
    for p in _products().values():
        assert p.price
        assert p.category.startswith(("Pokémon", "One Piece"))


def _one(**overrides) -> dict:
    base = next(x for x in DATA["products"] if str(x["id"]) == "10977766867272")
    return {**json.loads(json.dumps(base)), **overrides}


def _parse(item: dict):
    return UkiriTCG(http=None)._parse_product(item)


def test_singles_scoped_out_despite_accents_and_apostrophes():
    # A graded slab typed with an accent, tagged with an accented slug.
    assert _parse(_one(product_type="Carte gradée", tags=["type-carte-gradée"])) is None
    # Curly apostrophe / NFD form of the singles type, no tag.
    assert _parse(_one(product_type="Carte à l’unité", tags=[])) is None
    assert _parse(_one(product_type="Carte à l'unité", tags=[])) is None


def test_gift_tag_on_sealed_product_is_kept():
    p = _parse(_one(tags=["jeu-pokemon", "idee-cadeau"]))
    assert p is not None and p.category == "Pokémon Display"


def test_game_falls_back_to_vendor_or_tags_without_jeu_tag():
    p = _parse(_one(tags=["langue-francais"], vendor="Pokemon"))
    assert p.category == "Pokémon Display"
    p = _parse(_one(tags=["collection-display-one-piece"], vendor="UKIRI TCG"))
    assert p.category == "One Piece Display"

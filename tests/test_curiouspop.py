import json
import re
from collections import Counter
from pathlib import Path

from scraper.filters import is_target
from scraper.models import Availability
from scraper import woocommerce
from sites import curiouspop
from sites.curiouspop import CuriousPop

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
MERGED = FIXTURES / "curiouspop.json"
PAGE_1 = FIXTURES / "curiouspop_p1.json"
PAGE_2 = FIXTURES / "curiouspop_p2.json"

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse(items: list[dict]):
    scraper = CuriousPop(http=None)  # _parse_item doesn't touch the network
    return [p for raw in items if (p := scraper._parse_item(raw)) is not None]


def _all_products():
    return _parse(_load(MERGED))


def test_merged_fixture_parses_all_products():
    assert len(_all_products()) == 183


def test_no_duplicate_ids():
    ids = {p.id for p in _all_products()}
    assert len(ids) == 183


def test_raw_pages_have_no_id_overlap_and_sum_to_total():
    p1_ids = {d["id"] for d in _load(PAGE_1)}
    p2_ids = {d["id"] for d in _load(PAGE_2)}
    assert len(p1_ids) == 100
    assert len(p2_ids) == 83
    assert p1_ids.isdisjoint(p2_ids)


def test_out_of_stock_product_with_html_entity_in_name():
    """id 2379: '&#8211;' entity in the name + Japanese import display."""
    p = next(p for p in _all_products() if p.id == "2379")
    assert p.name == "Display Pokémon 151 NEUF SCELLE – SV2A JAPONAIS"
    assert "&#8211;" not in p.name
    assert p.url == (
        "https://curiouspop.com/produit/display-pokemon-151-neuf-scelle-sv2a-japonais/"
    )
    assert p.price == "170,00 €"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Cartes pokémon, Displays Pokémon Japonaises, Pokémon Japonais"
    assert p.image_url == (
        "https://curiouspop.com/wp-content/uploads/2025/02/Display-pokemon-151-Japonais.webp"
    )


def test_graded_single_card_has_no_pokemon_word_in_name():
    """id 1337: graded single, 'pokemon'/'pokémon' only appears via category,
    confirming the scraper must not pre-filter by name. categories[0] alone
    ("Cartes gradées PCA PSA") carries no game signal either — only joining
    all three categories exposes "Cartes pokémon", which is what lets the
    central is_target()/detect_game() (name + category) actually catch it."""
    p = next(p for p in _all_products() if p.id == "1337")
    assert p.name == "Nosferalto obscur 7/82 Team Rocket PCA 6"
    assert "pok" not in p.name.lower()
    assert p.category == "Cartes gradées PCA PSA, Cartes pokémon, Cartes Pokémon à l'unité"


def test_the_one_piece_product():
    p = next(p for p in _all_products() if p.id == "2373")
    assert p.name == (
        "One Piece – Display Les Nouveaux Empereurs – OP09 –  24 boosters en français"
    )
    assert p.category == "Cartes One Piece"
    assert p.availability == Availability.OUT_OF_STOCK


def test_in_stock_product_fields():
    p = next(p for p in _all_products() if p.id == "1375")
    assert p.name == "Catan Le jeu de base"
    assert p.url == "https://curiouspop.com/produit/catan/"
    assert p.price == "36,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Jeux de société"


def test_graded_single_is_only_caught_via_joined_category():
    """Guards the categories[0]-vs-joined-category fix: with only categories[0]
    ("Cartes gradées PCA PSA"), is_target() would miss id 1337 entirely since
    its name has no "pokemon" text either — joining all categories is what
    makes central filtering catch it, per specs/curiouspop.md."""
    p = next(p for p in _all_products() if p.id == "1337")
    assert is_target(p, ["pokemon"], [])


def test_full_catalogue_keyword_match_count_matches_recon():
    """81/183 products match pokemon/one piece via name+joined-category, per
    the spec's recon count (config.KEYWORDS = ["one piece", "pokemon"])."""
    matched = [p for p in _all_products() if is_target(p, ["one piece", "pokemon"], [])]
    assert len(matched) == 81


def test_availability_counts_match_recon():
    counts = Counter(p.availability for p in _all_products())
    assert counts[Availability.OUT_OF_STOCK] == 165
    assert counts[Availability.IN_STOCK] == 18
    assert counts[Availability.COMING_SOON] == 0
    assert counts[Availability.PREORDER] == 0


def test_availability_matches_the_raw_signals_for_every_product():
    """Property check across all 183 products, so a fixture refresh can't
    silently break the mapping without failing on the specific product."""
    raws = _load(MERGED)
    scraper = CuriousPop(http=None)
    for raw in raws:
        product = scraper._parse_item(raw)
        name = product.name
        is_preorder = bool(PREORDER_RE.search(name))
        is_in_stock = bool(raw["is_in_stock"])
        minor = raw["prices"]["price"]
        if is_preorder:
            expected = Availability.PREORDER if is_in_stock else Availability.COMING_SOON
        elif is_in_stock:
            expected = Availability.IN_STOCK
        elif minor in (None, ""):
            expected = Availability.COMING_SOON
        else:
            expected = Availability.OUT_OF_STOCK
        assert product.availability == expected, name


def test_no_price_maps_to_coming_soon():
    """No real example exists in the fixture (every product has a price) —
    this exercises the fallback branch directly, per the spec."""
    scraper = CuriousPop(http=None)
    raw = {
        "id": 1,
        "name": "Pokémon – Test No Price Yet",
        "permalink": "https://curiouspop.com/produit/test/",
        "prices": {"price": ""},
        "is_in_stock": False,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_no_price_but_in_stock_is_in_stock_not_coming_soon():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 3,
        "name": "Pokémon – Prix sur demande",
        "permalink": "https://curiouspop.com/produit/sur-demande/",
        "prices": {"price": ""},
        "is_in_stock": True,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None
    assert p.availability == Availability.IN_STOCK


def test_pending_preorder_maps_to_coming_soon_not_preorder():
    """No real example exists on this site — exercises the defensive
    name-regex branch mirrored from konobacards (untested against live
    curiouspop data, per the spec)."""
    scraper = CuriousPop(http=None)
    raw = {
        "id": 4,
        "name": "Précommande – Pokémon – Display Test",
        "permalink": "https://curiouspop.com/produit/precommande-test/",
        "prices": {"price": "5000"},
        "is_in_stock": False,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.availability == Availability.COMING_SOON


def test_open_preorder_maps_to_preorder():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 5,
        "name": "Précommande – Pokémon – Display Test",
        "permalink": "https://curiouspop.com/produit/precommande-test-2/",
        "prices": {"price": "5000"},
        "is_in_stock": True,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.availability == Availability.PREORDER


def test_product_without_id_is_skipped():
    scraper = CuriousPop(http=None)
    assert scraper._parse_item({"name": "No id"}) is None


def test_product_without_image_or_category_is_still_parsed():
    scraper = CuriousPop(http=None)
    raw = {
        "id": 2,
        "name": "One Piece – Booster",
        "permalink": "https://curiouspop.com/produit/op-booster/",
        "prices": {"price": "500"},
        "is_in_stock": True,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.image_url is None
    assert p.category == ""


def _paginated_fake_get(calls: list[str]):
    """Serve the real raw pages the way the live API paginates, recording URLs."""
    pages = {1: _load(PAGE_1), 2: _load(PAGE_2)}

    def fake_get(url, **kwargs):
        calls.append(url)
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(pages.get(page, []))

    return fake_get


def test_fetch_paginates_to_completion_in_two_requests(monkeypatch):
    scraper = CuriousPop(http=None)
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _paginated_fake_get(calls))

    products = list(scraper.fetch())

    assert len(products) == 183
    assert len({p.id for p in products}) == 183
    assert len(calls) == 2
    assert all("per_page=100" in u for u in calls)
    assert all("search=" not in u for u in calls)


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    """A WAF/edge cache that serves a full page for every ?page must not spin
    an unbounded request loop — MAX_PAGES bounds it and logs a warning."""
    scraper = CuriousPop(http=None)
    full_page = json.dumps(_load(PAGE_1))  # always 100 items
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return full_page

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert len(calls) == woocommerce.MAX_PAGES
    assert len(products) == woocommerce.MAX_PAGES * 100
    assert "page cap" in caplog.text


def test_non_json_response_ends_pagination_without_raising(monkeypatch, caplog):
    """The runner materialises fetch() with list(), so an exception here
    would discard every product already yielded, not just the failed page."""
    scraper = CuriousPop(http=None)
    calls: list[str] = []
    good = _paginated_fake_get(calls)

    def fake_get(url, **kwargs):
        if "page=2" in url:
            calls.append(url)
            return "<html>Attention Required! | Cloudflare</html>"
        return good(url, **kwargs)

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert "non-JSON response" in caplog.text
    assert len(products) == 100


def test_name_html_entities_are_unescaped():
    p = next(p for p in _all_products() if p.id == "1596")
    assert p.name == "Coffret Dracaufeu Ultra premium – Vente uniquement en Boutique à Paris-"
    assert "&#8211;" not in p.name

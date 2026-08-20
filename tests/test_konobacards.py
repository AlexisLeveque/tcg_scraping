import html
import json
import re
from collections import Counter
from pathlib import Path

from scraper.models import Availability
from scraper import woocommerce
from sites import konobacards
from sites.konobacards import KonobaCards

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
POKEMON_P1 = FIXTURES / "konobacards_pokemon_p1.json"
POKEMON_P2 = FIXTURES / "konobacards_pokemon_p2.json"
POKEMON_P3 = FIXTURES / "konobacards_pokemon_p3.json"
ONE_PIECE_P1 = FIXTURES / "konobacards_one_piece_p1.json"
ONE_PIECE_P2 = FIXTURES / "konobacards_one_piece_p2.json"
PREORDER_SAMPLE = FIXTURES / "konobacards_preorder_sample.json"

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse(items: list[dict]):
    scraper = KonobaCards(http=None)  # _parse_item doesn't touch the network
    return [p for raw in items if (p := scraper._parse_item(raw)) is not None]


def _pokemon_products():
    return _parse(_load(POKEMON_P1) + _load(POKEMON_P2) + _load(POKEMON_P3))


def _one_piece_products():
    return _parse(_load(ONE_PIECE_P1) + _load(ONE_PIECE_P2))


def test_pokemon_fixtures_parse_all_products_across_three_pages():
    # 100 + 100 + 14 = 214, matching x-wp-total at recon time.
    assert len(_pokemon_products()) == 214


def test_one_piece_fixtures_parse_all_products_across_two_pages():
    # 100 + 21 = 121, matching x-wp-total at recon time.
    assert len(_one_piece_products()) == 121


def test_no_duplicate_ids_within_or_across_games():
    pokemon_ids = {p.id for p in _pokemon_products()}
    one_piece_ids = {p.id for p in _one_piece_products()}
    assert len(pokemon_ids) == 214
    assert len(one_piece_ids) == 121
    assert pokemon_ids.isdisjoint(one_piece_ids)


def test_in_stock_product_fields():
    p = next(p for p in _pokemon_products() if p.id == "18187")
    assert p.name == "Pokémon – Mewtwo VSTAR Collection Set Gift Box"
    assert p.url == (
        "https://www.konobacards.fr/produit/pokemon-mewtwo-vstar-collection-set-gift-box/"
    )
    assert p.price == "300,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon"
    assert p.image_url == (
        "https://www.konobacards.fr/wp-content/uploads/2026/07/big_1470-1.jpg"
    )


def test_open_preorder_product_is_preorder_not_coming_soon():
    """id 18101: 'Précommande' prefix + is_in_stock true -> orderable now."""
    p = next(p for p in _pokemon_products() if p.id == "18101")
    assert p.name == "Précommande – Pokémon – Boîte de 36 Boosters – Nuit Noire"
    assert p.price == "240,00 €"
    assert p.availability == Availability.PREORDER


def test_availability_counts_match_recon():
    counts = Counter(p.availability for p in _pokemon_products() + _one_piece_products())
    assert counts[Availability.OUT_OF_STOCK] == 262
    assert counts[Availability.IN_STOCK] == 70
    assert counts[Availability.PREORDER] == 3
    assert counts[Availability.COMING_SOON] == 0


def test_availability_matches_the_raw_signals_for_every_product():
    """Property check across all 335 products, so a fixture refresh can't
    silently break the mapping without failing on the specific product.
    """
    raws = _load(POKEMON_P1) + _load(POKEMON_P2) + _load(POKEMON_P3)
    raws += _load(ONE_PIECE_P1) + _load(ONE_PIECE_P2)
    scraper = KonobaCards(http=None)
    for raw in raws:
        product = scraper._parse_item(raw)
        name = html.unescape(raw["name"])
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


def test_pending_preorder_maps_to_coming_soon_not_preorder():
    """id 18122 (Naruto Mythos, from the dedicated pre-order sample fixture):
    'Précommande' prefix + is_in_stock false -> announced, not orderable yet.

    This is what makes the later COMING_SOON -> PREORDER flip fire the
    "Précommande ouverte" event once the pre-order actually opens.
    """
    items = _load(PREORDER_SAMPLE)
    products = _parse(items)
    p = next(p for p in products if p.id == "18122")
    assert p.name == "Précommande – Naruto Mythos – Pack Chunin – Français"
    assert p.price == "90,00 €"
    assert p.availability == Availability.COMING_SOON


def test_preorder_sample_open_preorders_map_to_preorder():
    items = _load(PREORDER_SAMPLE)
    products = _parse(items)
    open_preorders = [p for p in products if p.availability == Availability.PREORDER]
    # 9 of the 10 sample items are in_stock:true pre-orders (only id 18122 is
    # pending), per the fixture captured at recon time.
    assert len(open_preorders) == 9
    p = next(p for p in products if p.id == "18120")
    assert p.name == "Précommande – Naruto Mythos – Pack Genin – Français"
    assert p.price == "70,00 €"
    assert p.availability == Availability.PREORDER


def test_no_price_maps_to_coming_soon():
    scraper = KonobaCards(http=None)
    raw = {
        "id": 1,
        "name": "Pokémon – Test No Price Yet",
        "permalink": "https://www.konobacards.fr/produit/test/",
        "prices": {"price": ""},
        "is_in_stock": False,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_no_price_but_in_stock_is_in_stock_not_coming_soon():
    """`is_in_stock` is the authoritative orderability signal: an item you can
    actually buy is never reported as "à venir", whatever its price field says.
    """
    scraper = KonobaCards(http=None)
    raw = {
        "id": 3,
        "name": "Pokémon – Prix sur demande",
        "permalink": "https://www.konobacards.fr/produit/sur-demande/",
        "prices": {"price": ""},
        "is_in_stock": True,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None
    assert p.availability == Availability.IN_STOCK


def test_product_without_id_is_skipped():
    scraper = KonobaCards(http=None)
    assert scraper._parse_item({"name": "No id"}) is None


def test_product_without_image_or_category_is_still_parsed():
    scraper = KonobaCards(http=None)
    raw = {
        "id": 2,
        "name": "One Piece – Booster",
        "permalink": "https://www.konobacards.fr/produit/op-booster/",
        "prices": {"price": "500"},
        "is_in_stock": True,
        "images": [],
        "categories": [],
    }
    p = scraper._parse_item(raw)
    assert p.image_url is None
    assert p.category == ""


def _paginated_fake_get(calls: list[str]):
    """Serve the real fixtures the way the live API paginates, recording URLs.

    search=pokemon -> p1(100), p2(100), p3(14); search=one+piece -> p1(100),
    p2(21). Any page past the last is an empty array, as the API returns.
    """
    pages = {
        ("pokemon", 1): _load(POKEMON_P1),
        ("pokemon", 2): _load(POKEMON_P2),
        ("pokemon", 3): _load(POKEMON_P3),
        ("one+piece", 1): _load(ONE_PIECE_P1),
        ("one+piece", 2): _load(ONE_PIECE_P2),
    }

    def fake_get(url, **kwargs):
        calls.append(url)
        query = "one+piece" if "search=one+piece" in url else "pokemon"
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(pages.get((query, page), []))

    return fake_get


def test_fetch_paginates_both_searches_to_completion(monkeypatch):
    """End-to-end fetch(): both searches are paginated until a short page,
    assembling the full 214 + 121 catalogue."""
    scraper = KonobaCards(http=None)
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _paginated_fake_get(calls))

    products = list(scraper.fetch())

    assert len(products) == 335
    assert len({p.id for p in products}) == 335


def test_fetch_costs_exactly_five_requests_at_max_page_size(monkeypatch):
    """Request budget from the spec: 3 pages for pokemon + 2 for one+piece.
    A short page ends the search, so no extra confirming request is spent."""
    scraper = KonobaCards(http=None)
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _paginated_fake_get(calls))

    list(scraper.fetch())

    assert len(calls) == 5
    assert sum("search=pokemon" in u for u in calls) == 3
    assert sum("search=one+piece" in u for u in calls) == 2
    assert all("per_page=100" in u for u in calls)


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    """A WAF/edge cache that serves a full page for every ?page must not spin
    an unbounded request loop — MAX_PAGES bounds it and logs a warning."""
    scraper = KonobaCards(http=None)
    full_page = json.dumps(_load(POKEMON_P1))  # always 100 items
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return full_page

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    # Both searches stop at the cap rather than looping forever.
    assert len(calls) == 2 * woocommerce.MAX_PAGES
    assert len(products) == 2 * woocommerce.MAX_PAGES * 100
    assert "page cap" in caplog.text


def test_non_json_response_ends_that_search_without_raising(monkeypatch, caplog):
    """A Cloudflare/HTML error page must not raise out of fetch(): the runner
    materialises fetch() with list(), so an exception would discard every
    product already yielded, not just the failed page."""
    scraper = KonobaCards(http=None)
    calls: list[str] = []
    good = _paginated_fake_get(calls)

    def fake_get(url, **kwargs):
        # Page 2 of the pokemon search breaks; one+piece is unaffected.
        if "search=pokemon" in url and "page=2" in url:
            calls.append(url)
            return "<html>Attention Required! | Cloudflare</html>"
        return good(url, **kwargs)

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    assert "non-JSON response" in caplog.text
    # Page 1 of pokemon survives, pokemon page 3 is abandoned, and the
    # one+piece search still yields in full.
    assert len(products) == 100 + 121


def test_name_html_entities_are_unescaped():
    p = next(p for p in _pokemon_products() if p.id == "18096")
    assert p.name == "Précommande – Pokémon – Coffret Dresseur d’Élite – Nuit Noire"
    assert "&#8211;" not in p.name
    assert "&rsquo;" not in p.name

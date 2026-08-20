import html
import json
import re
from pathlib import Path

from scraper.filters import is_french_product
from scraper.models import Availability
from scraper import woocommerce
from sites import figuyatta
from sites.figuyatta import Figuyatta

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CATALOGUE = FIXTURES / "figuyatta.json"
PREORDER_OPEN_SAMPLE = FIXTURES / "figuyatta_preorder_open_sample.json"


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse(items: list[dict]):
    scraper = Figuyatta(http=None)  # _parse_item doesn't touch the network
    return [p for raw in items if (p := scraper._parse_item(raw)) is not None]


def _products():
    return _parse(_load(CATALOGUE))


def test_fixture_parses_all_38_products():
    # 26 Pokémon TCG + 12 One Piece Card Game, matching X-WP-Total at recon.
    assert len(_products()) == 38


def test_no_duplicate_ids():
    products = _products()
    ids = [p.id for p in products]
    assert len(ids) == len(set(ids)) == 38


def test_in_stock_product_fields():
    p = next(p for p in _products() if p.id == "69936")
    assert p.name == "Pokémon – Bundle ME05 Nuit Noire (FR)"
    assert p.url == "https://www.figuyatta.com/produit/pokemon-bundle-me05-nuit-noire-fr/"
    assert p.price == "39,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokémon TCG"
    assert p.image_url == (
        "https://i2.wp.com/embedded.parkage.com/files/img/products/pokemon/"
        "mega-evolution/pbl/pome056b_box3d_20260506.jpg?w=698&resize=698,1023&ssl=1"
    )


def test_out_of_stock_product():
    p = next(p for p in _products() if p.id == "69923")
    assert p.name == "Pokémon – Coffret Dresseur d’Elite ETB ME05 Nuit Noire (FR)"
    assert p.price == "59,90 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_pending_preorder_maps_to_coming_soon_not_preorder():
    """id 69861: 'Précommander' label + is_in_stock false -> announced, not
    orderable yet."""
    p = next(p for p in _products() if p.id == "69861")
    assert "Weekly Shonen Jump" in p.name
    assert p.price == "37,90 €"
    assert p.availability == Availability.COMING_SOON


def test_second_pending_preorder_also_coming_soon():
    p = next(p for p in _products() if p.id == "69542")
    assert p.price == "67,90 €"
    assert p.availability == Availability.COMING_SOON


def test_open_preorder_sample_maps_to_preorder():
    """id 69719 (Riftbound, not a target-game product — kept only to exercise
    the open/orderable PREORDER branch, since neither target category had one
    at recon time)."""
    products = _parse(_load(PREORDER_OPEN_SAMPLE))
    p = next(p for p in products if p.id == "69719")
    assert p.availability == Availability.PREORDER
    assert p.price == "34,90 €"


def test_availability_counts_match_recon():
    counts = {}
    for p in _products():
        counts[p.availability] = counts.get(p.availability, 0) + 1
    assert counts.get(Availability.IN_STOCK, 0) == 10
    assert counts.get(Availability.OUT_OF_STOCK, 0) == 26
    assert counts.get(Availability.COMING_SOON, 0) == 2
    assert counts.get(Availability.PREORDER, 0) == 0


def test_availability_matches_the_raw_signals_for_every_product():
    """Property check across all 38 products, so a fixture refresh can't
    silently break the mapping without failing on the specific product."""
    raws = _load(CATALOGUE)
    scraper = Figuyatta(http=None)
    for raw in raws:
        product = scraper._parse_item(raw)
        is_in_stock = bool(raw["is_in_stock"])
        is_preorder = (raw.get("add_to_cart") or {}).get("text") == "Précommander"
        minor = (raw.get("prices") or {}).get("price")
        if is_preorder:
            expected = Availability.PREORDER if is_in_stock else Availability.COMING_SOON
        elif is_in_stock:
            expected = Availability.IN_STOCK
        elif minor in (None, ""):
            expected = Availability.COMING_SOON
        else:
            expected = Availability.OUT_OF_STOCK
        assert product.availability == expected, raw["name"]


def test_language_set_from_tags_for_non_french_variants():
    """CN/KR imports aren't caught by the central name-only heuristic (which
    only recognises EN/JP/VO markers) — language must be read from the
    product's own tags so these don't get misrouted as French."""
    p = next(p for p in _products() if p.id == "69523")
    assert p.name == "Pokémon – Tripack Gem Pack (CN)"
    assert p.language == "cn"


def test_language_defaults_to_none_when_no_language_tag():
    """Not every product carries a language tag; when absent, leave
    `language=None` and let the central name-heuristic fall back."""
    scraper = Figuyatta(http=None)
    raw = {
        "id": 1,
        "name": "Pokémon – Test",
        "permalink": "https://www.figuyatta.com/produit/test/",
        "prices": {"price": "1000"},
        "is_in_stock": True,
        "images": [],
        "categories": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.language is None


def test_language_fr_tag_is_read():
    fr_products = [p for p in _products() if p.language == "fr"]
    assert len(fr_products) == 13


def test_fr_tag_is_dropped_when_the_name_says_otherwise():
    """The store mis-tags this English display as `fr`. Trusting the tag would
    route an EN import into the French-only deal channel — the one direction
    where a wrong tag *adds* a bogus alert rather than just suppressing one.
    Falling back to None lets the name heuristic read "(EN)" correctly."""
    p = next(p for p in _products() if p.id == "67863")
    assert p.name.endswith("(EN)")
    assert next(
        t["slug"] for t in next(r for r in _load(CATALOGUE) if r["id"] == 67863)["tags"]
        if t["slug"] in {"fr", "en", "jp", "cn", "kr"}
    ) == "fr"  # the site really does tag it French
    assert p.language is None
    assert not is_french_product(p)


def test_name_html_entities_are_unescaped():
    raws = {raw["id"]: raw for raw in _load(CATALOGUE)}
    products = {int(p.id): p for p in _products()}
    entity_ids = [
        rid for rid, raw in raws.items() if "&#8211;" in raw["name"] or "&#8217;" in raw["name"]
    ]
    assert entity_ids  # sanity: fixture does contain entities
    for rid in entity_ids:
        p = products[rid]
        assert "&#8211;" not in p.name
        assert "&#8217;" not in p.name
        assert p.name == html.unescape(raws[rid]["name"])


def test_no_price_maps_to_coming_soon():
    scraper = Figuyatta(http=None)
    raw = {
        "id": 2,
        "name": "Pokémon – Test No Price Yet",
        "permalink": "https://www.figuyatta.com/produit/test-no-price/",
        "prices": {"price": ""},
        "is_in_stock": False,
        "images": [],
        "categories": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.price is None
    assert p.availability == Availability.COMING_SOON


def test_product_without_id_is_skipped():
    scraper = Figuyatta(http=None)
    assert scraper._parse_item({"name": "No id"}) is None


def test_category_prefers_leaf_over_shared_parent():
    p = next(p for p in _products() if p.id == "69936")
    assert p.category == "Pokémon TCG"
    assert p.category != "Cartes / TCG"


def test_product_without_image_or_category_is_still_parsed():
    scraper = Figuyatta(http=None)
    raw = {
        "id": 3,
        "name": "One Piece – Booster",
        "permalink": "https://www.figuyatta.com/produit/op-booster/",
        "prices": {"price": "500"},
        "is_in_stock": True,
        "images": [],
        "categories": [],
        "tags": [],
    }
    p = scraper._parse_item(raw)
    assert p.image_url is None
    assert p.category == ""


def _paginated_fake_get(calls: list[str]):
    """Serve the real fixture split by category, the way the live API
    paginates (both fit on a single page today: 26 and 12 items)."""
    catalogue = _load(CATALOGUE)
    by_category = {422: [], 423: []}
    for item in catalogue:
        for cat in item.get("categories", []):
            if cat.get("id") in by_category:
                by_category[cat["id"]].append(item)

    def fake_get(url, **kwargs):
        calls.append(url)
        category_id = 422 if "category=422" in url else 423
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return json.dumps(by_category[category_id] if page == 1 else [])

    return fake_get


def test_fetch_paginates_both_categories_to_completion(monkeypatch):
    scraper = Figuyatta(http=None)
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _paginated_fake_get(calls))

    products = list(scraper.fetch())

    assert len(products) == 38
    assert len({p.id for p in products}) == 38


def test_fetch_costs_exactly_two_requests(monkeypatch):
    """Request budget from the spec: 1 page for category=422 + 1 page for
    category=423 -> 2 requests/run."""
    scraper = Figuyatta(http=None)
    calls: list[str] = []
    monkeypatch.setattr(scraper, "get", _paginated_fake_get(calls))

    list(scraper.fetch())

    assert len(calls) == 2
    assert sum("category=422" in u for u in calls) == 1
    assert sum("category=423" in u for u in calls) == 1
    assert all("per_page=100" in u for u in calls)


def test_a_full_page_is_followed_by_a_second_request(monkeypatch):
    """Both categories fit on one page today, so the continuation path would
    otherwise never run: a category that grows past per_page must be followed
    to its second page instead of being silently truncated at 100."""
    scraper = Figuyatta(http=None)
    calls: list[str] = []
    # 100 distinct items on page 1 (a full page => "there may be more"),
    # 3 on page 2 (a short page => the end).
    def _items(start: int, count: int) -> list[dict]:
        return [
            {
                "id": start + i,
                "name": f"Pokémon – Display {start + i}",
                "permalink": f"https://www.figuyatta.com/produit/p{start + i}/",
                "prices": {"price": "1000"},
                "is_in_stock": True,
                "images": [],
                "categories": [],
                "tags": [],
            }
            for i in range(count)
        ]

    def fake_get(url, **kwargs):
        calls.append(url)
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        if "category=422" in url:
            return json.dumps(_items(1000 * page, 100 if page == 1 else 3))
        return json.dumps([])

    monkeypatch.setattr(scraper, "get", fake_get)

    products = list(scraper.fetch())

    # Category 422: page 1 (100) + page 2 (3) then stops. Category 423: 1 page.
    assert [u for u in calls if "category=422" in u] == [
        f"{scraper.base_url}/wp-json/wc/store/v1/products"
        f"?category=422&per_page=100&page={n}"
        for n in (1, 2)
    ]
    assert len(products) == 103


def test_pagination_is_bounded_when_endpoint_ignores_page(monkeypatch, caplog):
    """A WAF/edge cache that serves a full page for every ?page must not spin
    an unbounded request loop — MAX_PAGES bounds it and logs a warning."""
    scraper = Figuyatta(http=None)
    full_page = json.dumps(
        [
            {
                "id": i,
                "name": f"Pokémon – Display {i}",
                "permalink": f"https://www.figuyatta.com/produit/p{i}/",
                "prices": {"price": "1000"},
                "is_in_stock": True,
                "images": [],
                "categories": [],
                "tags": [],
            }
            for i in range(1, woocommerce.PAGE_SIZE + 1)
        ]
    )
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return full_page

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    # Both categories stop at the cap rather than looping forever.
    assert len(calls) == 2 * woocommerce.MAX_PAGES
    assert len(products) == 2 * woocommerce.MAX_PAGES * woocommerce.PAGE_SIZE
    assert "page cap" in caplog.text


def test_non_json_response_ends_that_category_without_raising(monkeypatch, caplog):
    """A Cloudflare/HTML error page must not raise out of fetch(): the runner
    materialises fetch() with list(), so an exception would discard every
    product already yielded, not just the failed page."""
    scraper = Figuyatta(http=None)
    calls: list[str] = []
    good = _paginated_fake_get(calls)

    def fake_get(url, **kwargs):
        # The Pokémon category breaks; One Piece is unaffected.
        if "category=422" in url:
            calls.append(url)
            return "<html>Attention Required! | Cloudflare</html>"
        return good(url, **kwargs)

    monkeypatch.setattr(scraper, "get", fake_get)

    with caplog.at_level("WARNING"):
        products = list(scraper.fetch())

    # The 12 One Piece products still come through despite the broken category.
    assert len(products) == 12
    assert "non-JSON" in caplog.text

import json
from pathlib import Path

import pytest

from scraper.models import Availability, Game
from sites.masteryeti import MasterYeti

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _parse_fixture(fname: str):
    scraper = MasterYeti(http=None)  # _parse_block doesn't touch the network
    # Read bytes and let BeautifulSoup sniff the charset (repo convention —
    # see CLAUDE.md "Conventions & gotchas"); a UTF-8 read_text() would crash
    # on a fixture re-captured in another encoding.
    soup = scraper.soup(FIXTURES.joinpath(fname).read_bytes())
    return [
        p
        for block in soup.select("li.product")
        if (p := scraper._parse_block(block)) is not None
    ]


# --- précommandes (masteryeti.html) ----------------------------------------


def test_precommandes_parses_all_products():
    products = _parse_fixture("masteryeti.html")
    assert len(products) == 12


def test_precommandes_open_preorder_fields():
    """Open pre-order: orderable button + pre-order tag -> PREORDER."""
    products = _parse_fixture("masteryeti.html")
    p = next(p for p in products if p.id == "32847")
    assert p.name == "Unlock! New Game Adventures"
    assert p.url == (
        "https://masteryeti.fr/produits/jeux-de-societe/cooperation/"
        "unlock-new-game-adventures/"
    )
    assert p.price == "34,20€"
    assert p.release == "Précommande, sortie prévue mi-Septembre"
    assert p.availability == Availability.PREORDER
    assert p.image_url == (
        "https://masteryeti.fr/wp-content/uploads/2026/07/LTQMFUF020559.jpg"
    )


def test_precommandes_all_open_and_orderable():
    """Every current précommandes item is an already-open pre-order (spec: 12/12)."""
    products = _parse_fixture("masteryeti.html")
    assert all(p.availability == Availability.PREORDER for p in products)


# --- out-of-stock example (masteryeti_outofstock_example.html) -------------


def test_outofstock_page_parses_all_products():
    products = _parse_fixture("masteryeti_outofstock_example.html")
    assert len(products) == 18


def test_outofstock_pokemon_product():
    """Not-orderable button, no pre-order tag -> OUT_OF_STOCK."""
    products = _parse_fixture("masteryeti_outofstock_example.html")
    p = next(p for p in products if p.id == "432")
    assert p.name == "Pokémon – Booster Evolution Céleste (Blister) FR"
    assert p.category == "Pokémon"
    assert p.availability == Availability.OUT_OF_STOCK


def test_outofstock_one_piece_product():
    products = _parse_fixture("masteryeti_outofstock_example.html")
    p = next(p for p in products if p.id == "21794")
    assert p.name == "One Piece : PRB01 The Best Premium Display 20 Booster FR"
    assert p.category == "One Piece TCG"
    assert p.availability == Availability.OUT_OF_STOCK


def test_availability_split_across_outofstock_fixture():
    """The fixture is documented as 18 products, 9 of them outofstock."""
    products = _parse_fixture("masteryeti_outofstock_example.html")
    out_of_stock = [p for p in products if p.availability == Availability.OUT_OF_STOCK]
    assert len(out_of_stock) == 9
    # The rest are all orderable now (no pre-order items in this fixture).
    assert all(
        p.availability == Availability.IN_STOCK
        for p in products
        if p not in out_of_stock
    )


# --- availability mapping rule (COMING_SOON is inferred, not fixture-backed) --


def test_coming_soon_rule_pre_order_tag_but_not_orderable():
    """COMING_SOON case per spec: pre-order tag + non-orderable button.

    Not observed live at recon time (every current pre-order on the site is
    already open) — this asserts the *mapping rule* directly rather than via
    a fixture example. See the spec's availability-mapping ⚠️ note: verify
    live the first time such a product appears on masteryeti.fr.
    """
    availability = MasterYeti._availability(
        li_classes=["pre-order", "product", "instock"],
        btn_classes=["button", "product_type_simple"],  # no add_to_cart_button
    )
    assert availability == Availability.COMING_SOON


def test_variable_product_button_is_orderable():
    """An in-stock *variable* product ("Choix des options") is IN_STOCK.

    Its loop button carries ``add_to_cart_button`` but not
    ``ajax_add_to_cart`` — keying on the ajax class alone would wrongly read
    it as OUT_OF_STOCK and suppress its alerts. No live fixture example (the
    store's TCG items are all simple products), so assert the rule directly.
    """
    availability = MasterYeti._availability(
        li_classes=["product", "instock"],
        btn_classes=["button", "product_type_variable", "add_to_cart_button"],
    )
    assert availability == Availability.IN_STOCK


# --- Store API (2026-10-03: replaces the HTML game listings) ----------------
#
# Captured live with the scraper's exact query (FIELDS + add_to_cart):
# masteryeti_api_pokemon_p4.json is Pokémon page 4 of 4 (88 items, the short
# last page), masteryeti_api_one_piece.json the whole One Piece term (67).

API_POKEMON = FIXTURES / "masteryeti_api_pokemon_p4.json"
API_ONE_PIECE = FIXTURES / "masteryeti_api_one_piece.json"


def _api_items(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_api(path: Path, game: Game, label: str, preorders=None):
    scraper = MasterYeti(http=None)
    return [
        p
        for item in _api_items(path)
        if (p := scraper._parse_item(item, game, label, preorders or {})) is not None
    ]


def test_api_in_stock_product_fields():
    products = _parse_api(API_POKEMON, Game.POKEMON, "Pokémon")
    assert len(products) == 88
    p = next(p for p in products if p.id == "26442")
    assert p.name == "Pokémon : Display 15 Boosters Gem Pack Vol.2 CBB2C (Chinois)"
    assert p.url == (
        "https://masteryeti.fr/produits/cartes-a-collectionner/pokemon/"
        "pokemon-display-15-boosters-gem-pack-vol-2-cbb2c-chinois/"
    )
    assert p.price == "120,00 €"
    assert p.availability == Availability.IN_STOCK
    assert p.game == Game.POKEMON
    # Game label first, then the shop's own terms (type words for deal typing).
    assert p.category.startswith("Pokémon, ")
    assert p.image_url == (
        "https://masteryeti.fr/wp-content/uploads/2025/10/LTQMFUF017006.jpg"
    )


def test_api_out_of_stock_product_and_unescaped_name():
    products = _parse_api(API_POKEMON, Game.POKEMON, "Pokémon")
    p = next(p for p in products if p.id == "26254")
    assert p.name == "Pokemon – Mini Tin Méga-Héroïsme"  # &#8211; decoded
    assert p.availability == Availability.OUT_OF_STOCK


def test_api_one_piece_listing():
    products = _parse_api(API_ONE_PIECE, Game.ONE_PIECE, "One Piece TCG")
    assert len(products) == 67
    p = next(p for p in products if p.id == "17585")
    assert p.name == "One Piece : OP07 500 years in the future Booster EN"
    assert p.price == "5,50 €"
    assert p.game == Game.ONE_PIECE
    assert p.availability == Availability.OUT_OF_STOCK


def test_api_preorder_signals():
    """Any of the plugin's marks makes a pre-order; is_in_stock splits open
    (PREORDER) from announced (COMING_SOON). No live pre-order existed on
    2026-10-03, so the rule is asserted on edited copies of a real item."""
    base = dict(_api_items(API_POKEMON)[0])
    scraper = MasterYeti(http=None)

    def availability(**changes):
        item = {**base, **changes}
        return scraper._parse_item(item, Game.POKEMON, "Pokémon", {}).availability

    button = {"text": "Précommander dès maintenant"}
    assert availability(is_in_stock=True, add_to_cart=button) == Availability.PREORDER
    assert availability(is_in_stock=False, add_to_cart=button) == Availability.COMING_SOON
    term = base["categories"] + [
        {"id": 244, "name": "Précommandes", "slug": "precommandes"}
    ]
    # A category the shop forgot to clear after release is not a pre-order mark.
    assert availability(is_in_stock=True, categories=term) == Availability.IN_STOCK
    plain = {"text": "Ajouter au panier"}
    assert availability(is_in_stock=True, add_to_cart=plain) == Availability.IN_STOCK


def test_api_takes_release_from_the_precommandes_listing():
    html_products = _parse_fixture("masteryeti.html")
    listed = {p.id: p for p in html_products}
    item = dict(_api_items(API_POKEMON)[0])
    item["id"] = int(html_products[0].id)
    item["is_in_stock"] = True
    p = MasterYeti(http=None)._parse_item(item, Game.POKEMON, "Pokémon", listed)
    assert p.release == html_products[0].release
    assert p.availability == Availability.PREORDER


def test_api_listed_tile_without_preorder_class_is_stock():
    """A released product left in the précommandes listing (no plugin class on
    its tile) grades as stock, so RELEASED can fire."""
    html_products = _parse_fixture("masteryeti.html")
    stale = html_products[0]
    stale.availability = Availability.IN_STOCK  # tile without the pre-order class
    item = dict(_api_items(API_POKEMON)[0])
    item["id"] = int(stale.id)
    item["is_in_stock"] = True
    p = MasterYeti(http=None)._parse_item(item, Game.POKEMON, "Pokémon", {stale.id: stale})
    assert p.availability == Availability.IN_STOCK
    assert p.release == stale.release


def test_api_missing_add_to_cart_field_raises():
    """add_to_cart is hand-added to _fields; if the shop stops returning it the
    site must go red, not silently grade every pre-order as stock."""
    item = dict(_api_items(API_POKEMON)[0])
    del item["add_to_cart"]
    with pytest.raises(KeyError):
        MasterYeti(http=None)._parse_item(item, Game.POKEMON, "Pokémon", {})


class _FakeHttp:
    def __init__(self):
        self.calls: list[str] = []

    def get_text(self, url, **_):
        self.calls.append(url)
        if "/categorie-produit/precommandes/" in url:
            return (FIXTURES / "masteryeti.html").read_bytes().decode("utf-8")
        if "category=86" in url:
            page = int(url.split("&page=", 1)[1].split("&", 1)[0])
            if page < 4:
                # Three full pages of distinct ids, then the real short page.
                items = (_api_items(API_POKEMON) * 2)[:100]
                return json.dumps(
                    [{**it, "id": page * 1000 + n} for n, it in enumerate(items)]
                )
            return API_POKEMON.read_text(encoding="utf-8")
        if "category=241" in url:
            return API_ONE_PIECE.read_text(encoding="utf-8")
        raise AssertionError(url)


def test_fetch_covers_the_whole_pokemon_term():
    """The HTML version stopped at the 36 newest Pokémon products."""
    http = _FakeHttp()
    products = list(MasterYeti(http=http).fetch())
    api_calls = [c for c in http.calls if "wp-json" in c]
    assert len(http.calls) == 6  # 1 précommandes + 4 Pokémon + 1 One Piece
    assert all(c.endswith(",add_to_cart") for c in api_calls)
    pokemon = [p for p in products if p.game == Game.POKEMON]
    assert len(pokemon) == 300 + 88
    assert len({p.id for p in products}) == len(products)
    # The 12 cross-game pre-orders are still yielded, release text and all.
    assert sum(p.release is not None for p in products) == 12

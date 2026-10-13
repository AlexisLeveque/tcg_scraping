from pathlib import Path

import pytest

from scraper.models import Availability
from sites.shop_tcg import MAX_PAGES, SINGLE_CARD_RE, ShopTcg

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
PAGES = {
    "/pokemon/": FIXTURES_DIR / "shop-tcg.html",
    "/one-piece/": FIXTURES_DIR / "shop-tcg_one_piece.html",
    "/precommandes/": FIXTURES_DIR / "shop-tcg_precommandes.html",
}


class _Offline(ShopTcg):
    """Serves the saved listings instead of the network, and counts requests."""

    def __init__(self):
        super().__init__(http=None)
        self.requested: list[str] = []

    def get(self, url, **kwargs):
        path = url.removeprefix(self.base_url)
        self.requested.append(path)
        return PAGES[path].read_bytes().decode("utf-8")


def _fetch():
    scraper = _Offline()
    return scraper, {p.id: p for p in scraper.fetch()}


def test_three_requests_and_all_tiles_parsed():
    scraper, products = _fetch()
    assert scraper.requested == ["/precommandes/", "/pokemon/", "/one-piece/"]
    assert len(products) == 29  # 16 + 16, less the 3 "Carte promo" singles


def test_ids_are_prefixed():
    _, products = _fetch()
    assert all(i.startswith("w") and i[1:].isdigit() for i in products)


def test_in_stock_product_fields():
    _, products = _fetch()
    p = products["w84"]
    assert p.name == "Display Pokémon Abyss Eye M5 JP"
    assert p.price == "79,90 €"
    assert p.availability == Availability.IN_STOCK
    assert p.category == "Pokemon"
    assert p.url == "https://www.shop-tcg.fr/display-pokemon-abyss-eye-jp"
    assert p.image_url.startswith("https://media.cdnws.com/")


def test_sold_out_stays_listed():
    _, products = _fetch()
    assert products["w26"].availability == Availability.OUT_OF_STOCK
    assert products["w26"].price == "195,90 €"


def test_category_carries_the_game():
    _, products = _fetch()
    assert products["w14"].category == "One Piece"
    assert products["w35"].category == "One Piece"


def test_preorder_open_via_precommandes_set():
    _, products = _fetch()
    assert products["w35"].availability == Availability.PREORDER


def test_preorder_pending_is_coming_soon():
    _, products = _fetch()
    assert products["w21"].availability == Availability.COMING_SOON


def test_promo_singles_are_dropped_but_promo_sets_kept():
    # "Carte promo …" singles are out of scope; the sealed "Set promo" boxes and
    # the Collector "(avec carte promo)" must survive the gate.
    _, products = _fetch()
    assert not {"w386", "w38", "w36"} & set(products)
    assert {"w21", "w117", "w393"} <= set(products)


def test_release_read_from_name_only_when_present():
    scraper = _Offline()
    soup = scraper.soup(PAGES["/precommandes/"].read_bytes())
    block = soup.select_one("article.prod__article")
    product = scraper._parse_block(block, "5", "Pokemon", True)
    assert product.release == "2026-12-04"
    assert product.availability == Availability.COMING_SOON
    assert _fetch()[1]["w84"].release is None


def test_unrecognised_button_is_unknown():
    scraper = _Offline()
    soup = scraper.soup(
        '<article class="prod__article"><a class="prod__link" href="/x">'
        '<span class="prod__name__title">X Pokémon</span></a></article>'
    )
    p = scraper._parse_block(soup.article, "9", "Pokemon", False)
    assert p.availability == Availability.UNKNOWN
    assert p.price is None


def test_pagination_follows_next_and_is_capped():
    looping = (
        '<html><head><link rel="next" href="/pokemon/2"></head><body>'
        '<article class="prod__article"><input name="id_prod" value="1"></article>'
        "</body></html>"
    )
    scraper = ShopTcg(http=None)
    calls = []
    scraper.get = lambda url, **kw: calls.append(url) or looping
    tiles = list(scraper._tiles("https://www.shop-tcg.fr/pokemon/"))
    assert len(calls) == MAX_PAGES
    assert len(tiles) == MAX_PAGES


class _BlankOnePiece(_Offline):
    def get(self, url, **kwargs):
        if url.endswith("/one-piece/"):
            return "<html><body>Catégorie introuvable</body></html>"
        return super().get(url, **kwargs)


def test_a_blank_game_listing_fails_the_run():
    with pytest.raises(RuntimeError, match="/one-piece/"):
        list(_BlankOnePiece().fetch())


def test_single_gate_keys_on_the_leading_word():
    assert SINGLE_CARD_RE.match("Carte One Piece Luffy OP13-001 Alt-Art JP")
    assert SINGLE_CARD_RE.match("Single One Piece Zoro JP")
    assert not SINGLE_CARD_RE.match("Collector One Piece Chopper's 1 JP (avec carte promo)")
    assert not SINGLE_CARD_RE.match("Cartes à collectionner Display")  # whole word only


def test_image_url_is_the_full_image():
    _, products = _fetch()
    assert products["w84"].image_url.startswith("https://media.cdnws.com/")

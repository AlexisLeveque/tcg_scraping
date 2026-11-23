"""Offline tests for the lemantcg Shopify scraper (fixture is a products.json union)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import config
from scraper.filters import is_target
from scraper.models import Availability
from sites.lemantcg import LeManTCG

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "lemantcg.json"
# Fixed clock: the pre-order window must not depend on the day the suite runs.
NOW = datetime(2026, 11, 15, tzinfo=timezone.utc)


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all():
    s = LeManTCG(http=None)
    return [p for r in _raw() if (p := s._parse_product(r, NOW))]


def test_fetch_reads_one_root_page_only():
    """The root safety net is page 1 only; the collections paginate normally.

    ``head_only`` reads up to ``max_pages`` pages (default 20), so without
    ``max_pages=1`` every run walked 20 pages of a catalogue of singles.
    """
    from sites.lemantcg import LISTINGS

    urls = []
    full_page = {"products": [{"id": 10_000 + i, "title": f"Carte {i}"} for i in range(250)]}

    def fake_get(url, **kw):
        urls.append(url)
        # produits-scelles spans two pages, like the live shop (259 products).
        if "/collections/produits-scelles/" in url and url.endswith("page=1"):
            return json.dumps(full_page)
        if "/collections/" in url:
            return json.dumps({"products": []})
        return json.dumps(full_page)

    s = LeManTCG(http=None)
    s.get = fake_get  # type: ignore[method-assign]
    list(s.fetch())
    root = [u for u in urls if "/collections/" not in u]
    assert root == ["https://lemantcg.fr/products.json?limit=250&page=1"]
    scelles = [u for u in urls if "/collections/produits-scelles/" in u]
    assert len(scelles) == 2  # the collections still paginate
    assert len(urls) == len(LISTINGS) + 1 + 1  # + scelles page 2 + 1 root page


def _by_id():
    return {p.id: p for p in _parse_all()}


def _item(variants, tags=(), title="Display de 36 boosters - Règne Delta ME06 🇫🇷",
          published="2026-10-19T10:00:00+02:00", ptype="Display"):
    return {
        "id": 1, "title": title, "handle": "display-test", "body_html": "",
        "images": [], "variants": variants, "tags": list(tags),
        "product_type": ptype, "published_at": published,
    }


def _v(price, available, title="Default Title"):
    return {"id": 2, "price": price, "available": available, "title": title}


def _parse(item):
    return LeManTCG(http=None)._parse_product(item, NOW)


def test_counts_scope_and_dedup():
    assert len(_raw()) == 528
    parsed = _parse_all()
    assert len(parsed) == 469
    assert len({p.id for p in parsed}) == len(parsed)
    names = " ".join(p.name for p in parsed)
    for out in ("Lorcana", "Carte One Piece", "PAF ", "League Challenge", "Kayou", "Gourde"):
        assert out not in names, out


def test_tracked_count_pinned():
    tracked = [p for p in _parse_all() if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    assert len(tracked) == 467
    assert all("Lorcana" not in p.name for p in tracked)


def test_preorder_open_etb():
    p = _by_id()["15890704990548"]
    assert p.name == "Coffret Dresseur d'Elite / ETB - Règne Delta ME06 🇫🇷"
    assert p.url == "https://lemantcg.fr/products/" + p.url.rsplit("/", 1)[1]
    assert _by_id()["15890729697620"].url == (
        "https://lemantcg.fr/products/display-de-36-boosters-regne-delta-me06"
    )
    assert p.price == "119.90 €"
    assert p.availability == Availability.PREORDER
    assert p.language == "fr"
    assert p.category == "Pokémon ETB"


def test_preorder_pending_is_coming_soon():
    p = _by_id()["15890729697620"]
    assert p.price == "239.90 €"
    assert p.availability == Availability.COMING_SOON
    op = _by_id()["15890776392020"]
    assert op.price == "199.90 €"
    assert op.availability == Availability.COMING_SOON
    assert op.category == "One Piece Display"


def test_jp_display_priced_off_first_variant_not_the_booster():
    p = _by_id()["11885710573908"]
    assert p.price == "129.90 €"
    assert p.availability == Availability.OUT_OF_STOCK  # the 4 EUR booster is orderable
    assert p.language == "jp"


def test_damaged_variant_does_not_price_the_etb():
    p = _by_id()["15739966161236"]
    assert p.price == "450.00 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_stale_preorder_tag_falls_through():
    tag = ["précommandes"]
    old = _parse(_item([_v("100.00", True)], tag, published="2026-06-10T10:00:00+02:00"))
    assert old.availability == Availability.IN_STOCK
    old = _parse(_item([_v("100.00", False)], tag, published="2026-06-10T10:00:00+02:00"))
    assert old.availability == Availability.OUT_OF_STOCK
    new = _parse(_item([_v("100.00", True)], tag))
    assert new.availability == Availability.PREORDER
    assert _parse(_item([_v("100.00", False)], tag)).availability == Availability.COMING_SOON
    assert _parse(_item([_v("100.00", True)])).availability == Availability.IN_STOCK


def test_zero_price_is_none():
    assert _parse(_item([_v("0.00", True)])).price is None


def test_scope_classes():
    assert _parse(_item([_v("1.00", True)], ptype="carte", title="Pikachu")) is None
    assert _parse(_item([_v("1.00", True)], title="Op13-043 - O-Tama - Carte One Piece")) is None
    assert _parse(_item([_v("6.00", True)], title="PAF 09.10.2026")) is None
    assert _parse(_item([_v("9.00", True)], title="S8A-P/005 - Dark Gyarados - Pokémon JAP - CCC 9")) is None
    assert _parse(_item([_v("9.00", True)], title="Display Riftbound Origins")) is None
    assert _parse(_item([_v("9.00", True)], title="Display Disney Lorcana Chapitre 14")) is None
    # a sealed coffret that merely names a figurine stays in
    assert _parse(_item([_v("30.00", True)], title="Coffret Figurine Arceus V")) is not None


def test_categories():
    cat = LeManTCG._category
    assert cat("Display de 24 boosters - ONE PIECE EB05", "") == "One Piece Display"
    assert cat("Display de 24 boosters - EB05 Heroines", "") == "One Piece Display"
    assert cat("Coffret Dresseur d'Elite ME06", "ETB") == "Pokémon ETB"
    assert cat("Booster ONE PIECE OP15", "") == "One Piece Booster"
    assert cat("Booster OP15", "") == "One Piece Booster"
    # A bare "dresseur" is not an ETB (Trainer's Toolkit); title type beats ptype.
    assert cat("Kit du Dresseur 2026", "") == "Pokémon"
    assert cat("Coffret Deck Combat", "booster japonais") == "Pokémon Coffret"


def test_languages():
    lang = LeManTCG._language
    assert lang("Display ME06 🇫🇷") == "fr"
    assert lang("Display de 30 boosters sv9a - JAP") == "jp"
    assert lang("Display de 30 boosters s6a Coreen") == "kr"
    assert lang("Display CSV5C Chinois") == "cn"
    assert lang("Display Pokémon ME05 EN") == "en"
    assert lang("Display ONE PIECE OP13") is None


def test_french_preposition_en_is_not_english():
    lang = LeManTCG._language
    assert lang("Booster en loose - Soleil et Lune - Duo de Choc") is None
    assert lang("Booster en loose - Duo de Choc - EN") == "en"
    assert lang("Display Truc", ["chinois"]) == "cn"


def test_magicarpe_is_not_magic():
    from sites.lemantcg import _out_of_scope
    assert not _out_of_scope("Coffret Magicarpe et Léviator", "", [])
    assert _out_of_scope("Coffret cadeau Stitch - Chapitre 15", "Coffret", ["Lorcana Disney"])


def test_colour_variants_any_orderable():
    item = {
        "id": 9, "title": "Deck de Démarrage ST23-ST28 - ONE PIECE FR", "handle": "deck",
        "body_html": "", "tags": [], "images": [], "product_type": "",
        "variants": [
            {"id": 1, "title": "ROUGE Shanks", "price": "14.90", "available": False},
            {"id": 2, "title": "VERT Bonney", "price": "14.90", "available": True},
        ],
    }
    p = LeManTCG(http=None)._parse_product(item, NOW)
    assert p.availability == Availability.IN_STOCK
    assert p.price == "14.90 €"

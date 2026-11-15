"""Offline tests for the lebordelmagique Shopify scraper (fixture is products.json)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from scraper.models import Availability
from sites.lebordelmagique import LeBordelMagique

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "lebordelmagique.json"


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_bytes())["products"]


def _parse_all():
    s = LeBordelMagique(http=None)
    return [p for r in _raw() if (p := s._parse_product(r))]


def _by_id():
    return {p.id: p for p in _parse_all()}


def _item(variants, body="", title="Display TEST"):
    return {
        "id": 1, "title": title, "handle": "display-test", "body_html": body,
        "images": [], "variants": variants,
    }


def _v(price, available, title="Default Title"):
    return {"id": 2, "price": price, "available": available, "title": title}


def _parse(item):
    return LeBordelMagique(http=None)._parse_product(item)


def test_counts_merch_scoped_out():
    assert len(_raw()) == 250
    names = [p.name for p in _parse_all()]
    assert 200 <= len(names) < 250
    assert not any(n.startswith(("Re-Ment", "FUNISM", "Figurine")) for n in names)


def test_banner_unavailable_past_release_is_out_of_stock():
    p = _by_id()["16686845034841"]
    assert p.name == "Display Pokémon ME06 Règne Delta"
    assert p.url.endswith("/products/display-pokemon-me06-regne-delta")
    assert p.price == "215.64 €"
    assert p.release == "06/11/2026"
    assert p.availability == Availability.OUT_OF_STOCK
    assert p.category == "Display"


def test_no_banner_available_is_in_stock():
    p = _by_id()["16256166887769"]
    assert p.price == "215.64 €"
    assert p.availability == Availability.IN_STOCK


def test_multi_variant_takes_dearest_variant_not_first():
    p = _by_id()["16748945113433"]
    assert p.price == "399.99 €"
    assert p.category == "Pokémon Display"  # EB + a Pokémon set name


def test_dearest_variant_decides_availability():
    p = _parse(_item([_v("5.99", True, "Booster (unité)"), _v("124.99", False, "Display Scellé")]))
    assert p.price == "124.99 €"
    assert p.availability == Availability.OUT_OF_STOCK


def test_zero_price_is_none():
    assert _parse(_item([_v("0.00", True)])).price is None


def _body(release):
    return (
        "<p>PRODUIT EN PRECOMMANDE</p><p>Sortie Officielle le : "
        f"{release[:2]}<span>{release[2:]}</span></p>"
    )


def test_banner_future_date_preorder_or_coming_soon():
    future = (date.today() + timedelta(days=30)).strftime("%d/%m/%Y")
    ok = _parse(_item([_v("100.00", True)], _body(future)))
    assert ok.release == future
    assert ok.availability == Availability.PREORDER
    wait = _parse(_item([_v("100.00", False)], _body(future)))
    assert wait.availability == Availability.COMING_SOON


def test_banner_without_date_is_pending_and_past_date_overrides():
    banner = "<p>PRODUIT EN PRÉCOMMANDE</p>"
    assert _parse(_item([_v("1.00", True)], banner)).availability == Availability.PREORDER
    assert _parse(_item([_v("1.00", False)], banner)).availability == Availability.COMING_SOON
    past = _parse(_item([_v("1.00", True)], _body("01/01/2020")))
    assert past.availability == Availability.IN_STOCK


def test_categories():
    cat = LeBordelMagique._category
    assert cat("ETB EV10 Rivalités Destinées") == "Pokémon ETB"
    assert cat("Display OP13 Successeurs") == "One Piece Display"
    assert cat("Display EB04 Mystery") == "Display"  # EB alone: game unset
    assert cat("Display Yu-Gi-Oh! RA05") == "Display"
    assert cat("Pokebox Mega-Dracaufeu EX") == "Pokémon Coffret"  # default game
    assert cat("Disney Lorcana Display Set 11 Givresort") == "Display"


def test_languages():
    lang = LeBordelMagique._language
    assert lang("Display OP16 JPN") == "jp"
    assert lang("Display CSV5C Dark Crystal Blaze") == "cn"
    assert lang("Display S6a Eevee Heroes Coréen") == "kr"
    assert lang("Display M4 Ninja Spinner") == "jp"
    assert lang("Display Pokémon ME05 Nuit Noire") is None


def test_tracked_coverage():
    import config
    from scraper.filters import is_target
    tracked = [p for p in _parse_all() if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS)]
    names = {p.name for p in tracked}
    for n in ("Pokebox Mega-Dracaufeu EX", "Coffret Victini", "Duopack Raikou",
              "Coffret Collection Illustration Premiers Partenaires - Série 1",
              "Display Gem Pack Vol 5"):
        assert n in names, n
    assert not any("Lorcana" in n or "Yu-Gi-Oh" in n for n in names)
    assert len(tracked) >= 120


def test_display_variant_wins_over_case():
    p = _parse(_item([_v("64.99", True, "Display"), _v("759.99", False, "Case")],
                     title="Display One Piece OP14 The Azure Sea's Seven"))
    assert p.price == "64.99 €"
    assert p.availability == Availability.IN_STOCK
    q = _parse(_item([_v("36.99", False, "1 Display"), _v("184.99", True, "5 Displays + 2 Cartes promos")],
                     title="Display Naruto T4w8"))
    assert q.price == "36.99 €"


def test_footer_mention_is_not_a_banner():
    body = "<p>Les commandes comportant des produits en précommandes sont envoyées…</p>"
    assert _parse(_item([_v("99.99", True)], body)).availability == Availability.IN_STOCK


def test_other_release_labels_end_the_preorder():
    for label in ("Sortie le 09/10/25", "date de sortie officielle : 05/09/25",
                  "Livraison à partir du : 18/02/26", "Expédition à partir du 18/08/25"):
        body = f"<p>PRODUIT EN PRECOMMANDE</p><p>{label}</p>"
        p = _parse(_item([_v("10.00", True)], body))
        assert p.release is not None, label
        assert p.availability == Availability.IN_STOCK, label


def test_pokeball_sealed_product_kept():
    assert _parse(_item([_v("18.99", True)], title="Pokeball 2025 Q4")) is not None

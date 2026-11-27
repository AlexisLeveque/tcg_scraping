"""Phase 6: the shop scorecard, the cross-shop minimum, and the sets editor.

Offline like the rest of the suite — every database is built in ``tmp_path``
through :func:`scraper.history.connect` (same migrations, same grouping code as
the box) and every application is pointed at it with a ``SimpleNamespace``.

The fixture is built around the *statistic*, not around the pages. Each shop in
it exists to be a way a scorecard lies:

* ``cher`` is above the median on every product and ``pascher`` below it, so a
  deviation that had its sign backwards or was computed against the mean would
  show;
* ``suisse`` prices in CHF at an *amount* that is the smallest number in its
  group and a ``price_eur`` that is not, so nothing may rank on ``price_amount``;
* ``rupture`` is the cheapest number in the database and is sold out, so a
  scorecard that forgot "orderable" would crown it;
* ``fantome`` is cheap and has not been served in five days, so the 48h window
  has something to exclude;
* ``minus`` is the cheapest shop on the one product it appears on — the whole
  reason :data:`web.insights.MIN_SAMPLE` exists;
* one member of a group has **no observation at all** and one canonical group
  has **no members at all**, the two shapes Phases 4 and 5 record as real.
"""

from __future__ import annotations

import json
import re
import sqlite3
import stat
import threading
from urllib.parse import unquote
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import config
from scraper import classify, history
from web import admin, auth, db as webdb, insights, queries, sets_editor
from web.app import create_app

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

#: The registry the repository actually ships. The round-trip test reads it
#: rather than a copy, because the property under test is about *that* file.
COMMITTED_REGISTRY = Path(__file__).resolve().parents[1] / "data" / "sets.json"


def iso(offset_hours=0):
    return (NOW + timedelta(hours=offset_hours)).isoformat()


# --- fixture -----------------------------------------------------------------


def add_product(conn, **kw):
    """One ``products`` row, grouped by the real grouping code."""
    row = {
        "site": "alpha", "site_product_id": "x", "name": "Produit",
        "url": "https://exemple.test/x", "game": "pokemon", "category": "",
        "language": None, "image_url": None,
        "first_seen_at": iso(-240), "last_seen_at": iso(-1),
        "set_code": None, "product_type": None, "cls_language": None,
        "pack_count_est": None, "is_lot": 0, "confidence": "high",
        "classifier_version": classify.CLASSIFIER_VERSION,
        "set_code_override": None, "product_type_override": None,
        "language_override": None,
    }
    row.update(kw)
    columns = ", ".join(row)
    conn.execute(
        f"INSERT INTO products ({columns}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )
    product_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    history.map_canonical(conn, product_id)
    return product_id


def observe(conn, product_id, *, at=None, amount=None, currency="EUR", eur=None,
            availability="in_stock", raw=None):
    conn.execute(
        "INSERT INTO observations (product_id, observed_at, price_raw, "
        "price_amount, price_currency, price_eur, availability) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (product_id, at or iso(-2), raw, amount, currency,
         eur if eur is not None else amount, availability),
    )


#: The four sets the fixture prices, and the shops on each. ``None`` means the
#: listing exists and was never observed.
def _seed(conn):
    ids = {}

    def display(code, site, price, **kw):
        key = f"{site}_{code}"
        ids[key] = add_product(
            conn, site=site, site_product_id=key, name=f"Display {code}",
            url=f"https://{site}.test/{code}", set_code=code,
            product_type="display", cls_language="fr",
            **{k: v for k, v in kw.items() if k in ("last_seen_at", "game")},
        )
        if price is not None:
            observe(
                conn, ids[key], amount=price,
                currency=kw.get("currency", "EUR"), eur=kw.get("eur", price),
                availability=kw.get("availability", "in_stock"),
            )
        return ids[key]

    # --- ME01: five shops, the spread that everything is measured on --------
    # median of (90, 100, 100, 110, 130) = 100.
    display("ME01", "pascher", 90.0)
    display("ME01", "milieu", 100.0)
    display("ME01", "milieu2", 100.0)
    display("ME01", "cher", 110.0)
    display("ME01", "minus", 130.0)

    # --- ME02: the traps ----------------------------------------------------
    # median of the *countable* cells (100, 110) = 105. The three below must
    # not be cells at all.
    display("ME02", "pascher", 100.0)
    display("ME02", "cher", 110.0)
    # cheapest number in the database, and sold out
    display("ME02", "rupture", 10.0, availability="out_of_stock")
    # cheap, and not served for five days
    display("ME02", "fantome", 20.0, last_seen_at=iso(-120))
    # exists, never observed: a shop on the product page, not a price
    display("ME02", "muet", None)

    # --- ME03: the CHF trap -------------------------------------------------
    # 95 CHF is the smallest *amount*; 114 € is not the smallest *price*.
    display("ME03", "pascher", 90.0)
    display("ME03", "suisse", 95.0, currency="CHF", eur=114.0)
    display("ME03", "cher", 110.0)

    # --- ME04: two shops, both cheapest (a tie) -----------------------------
    display("ME04", "pascher", 50.0)
    display("ME04", "milieu", 50.0)

    # --- ME05: one shop only — no median to deviate from --------------------
    display("ME05", "cher", 200.0)

    # --- OP01: the other game, so the per-game split has two columns --------
    display("OP01", "pascher", 40.0, game="one_piece")
    display("OP01", "cher", 60.0, game="one_piece")

    # --- BL01..BL13: three shops with a real sample -------------------------
    # Everything above is deliberately *thin* — it exists to pin exact numbers —
    # so nothing above ever reaches :data:`web.insights.MIN_SAMPLE` and the
    # ranked table would be empty, which would make every assertion about
    # ordering vacuously true. These three carry the ranked table:
    #
    #   bloc_med   13 produits   écart médian   0 %   1/13 le moins cher
    #   bloc_bas   12 produits   écart médian −10 %  12/12 le moins cher
    #   bloc_haut  11 produits   écart médian +10 %   0/11 le moins cher
    #
    # Coverage, deviation, cheapest-share and name each order them differently,
    # so no sort can be confused with another.
    for n in range(1, 11):
        code = f"BL{n:02d}"
        display(code, "bloc_bas", 90.0)
        display(code, "bloc_med", 100.0)
        display(code, "bloc_haut", 110.0)
    for code in ("BL11", "BL12"):
        display(code, "bloc_bas", 90.0)
        display(code, "bloc_med", 110.0)
    display("BL13", "bloc_med", 100.0)
    display("BL13", "bloc_haut", 120.0)

    # A listing served 24h ago: inside the 48h window and outside a 24h one, so
    # narrowing the window is a change the suite can see.
    display("BL13", "recent", 100.0, last_seen_at=iso(-24))

    # One ungrouped listing, so the review queue has a row and therefore a
    # correction form — which is what fills the ``set_options`` cache the sets
    # editor has to drop after a write. It carries no set code, so it reaches
    # neither ``canonical_products`` nor the scorecard.
    ids["a_relire"] = add_product(
        conn, site="pascher", site_product_id="inconnu",
        name="Coffret mystère", url="https://pascher.test/inconnu",
        set_code=None, product_type="coffret", cls_language="fr",
        confidence="low",
    )
    observe(conn, ids["a_relire"], amount=30.0)
    return ids


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "history.db"
    conn = history.connect(path)
    ids = _seed(conn)
    conn.commit()

    # A canonical group every member has left. ``--remap`` never deletes one
    # (22 exist live) and it must not reach the scorecard as a zero-shop row.
    conn.execute(
        "INSERT INTO canonical_products (game, set_code, product_type, language, "
        "display_name, created_by) VALUES ('pokemon', 'ZZ99', 'display', 'fr', "
        "'Pokémon ZZ99 display [FR]', 'test')"
    )
    conn.commit()

    # A merge, so every read has to follow the tombstone. ME16 and ME17 are the
    # same product spelled two ways; folded together they are one comparable
    # group of two shops, and a query that read ``canonical_id`` directly would
    # see two groups of one and compare nothing at all.
    ids["fusion_a"] = add_product(
        conn, site="fusionA", site_product_id="me16", name="Display ME16",
        url="https://fusiona.test/me16", set_code="ME16",
        product_type="display", cls_language="fr",
    )
    observe(conn, ids["fusion_a"], amount=80.0)
    ids["fusion_b"] = add_product(
        conn, site="fusionB", site_product_id="me17", name="Display ME17",
        url="https://fusionb.test/me17", set_code="ME17",
        product_type="display", cls_language="fr",
    )
    observe(conn, ids["fusion_b"], amount=120.0)
    conn.commit()
    keep, drop = (
        conn.execute("SELECT canonical_id FROM products WHERE id = ?", (pid,)).fetchone()[0]
        for pid in (ids["fusion_a"], ids["fusion_b"])
    )
    history.merge(conn, keep, drop)

    # A third shop, left pointing at the **tombstone**. The recorder's worker
    # threads run outside the merge's transaction, so one can land its
    # ``UPDATE canonical_id`` just after a merge and write the folded-away id —
    # a state ``tests/test_web.py`` records as real. Reading ``canonical_id``
    # directly leaves this listing in a group of its own, which the "two shops"
    # rule then drops: the shop disappears from the scorecard entirely.
    ids["fusion_c"] = add_product(
        conn, site="fusionC", site_product_id="me17", name="Display ME17",
        url="https://fusionc.test/me17", set_code="ME17",
        product_type="display", cls_language="fr",
    )
    observe(conn, ids["fusion_c"], amount=100.0)
    conn.execute(
        "UPDATE products SET canonical_id = ? WHERE id = ?",
        (drop, ids["fusion_c"]),
    )
    conn.commit()
    conn.close()
    return SimpleNamespace(path=path, ids=ids, merge_keep=keep, merge_drop=drop)


@pytest.fixture()
def registry(tmp_path):
    """A copy of the shipped registry, so edits never touch the real file."""
    path = tmp_path / "sets.json"
    path.write_bytes(COMMITTED_REGISTRY.read_bytes())
    return path


@pytest.fixture()
def client(db, registry):
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db.path,
            SETS_REGISTRY_PATH=registry,
            PRODUCTS_REGISTRY_PATH=config.PRODUCTS_REGISTRY_PATH,
        ),
        clock=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _no_stray_job():
    """No reclassification may outlive the test that started it.

    ``admin.reclassement`` is a module global (one machine, one job), so a
    daemon thread left running here would go on writing into the *previous*
    test's ``tmp_path`` database while the next one is running.
    """
    yield
    assert admin.reclassement.join(30), "reclassement toujours en cours"


def conn_of(db):
    return webdb.connect(db.path)


def card(db, **kw):
    conn = conn_of(db)
    try:
        return insights.scorecard(conn, now=NOW, **kw)
    finally:
        conn.close()


def by_site(scorecard):
    return {row.site: row for row in (*scorecard.lignes, *scorecard.insuffisantes)}


# --- the population the scorecard is computed over ---------------------------


def test_only_products_two_shops_currently_price_are_compared(db):
    """ME05 has one shop; it cannot be part of anybody's median."""
    score = card(db)
    # ME01-ME04, OP01, BL01-BL13, and the merged ME16/ME17 — 19. Not ME05 (one
    # shop), not ZZ99 (no members), and not the tombstoned half of the merge.
    assert score.n_groupes == 19
    assert score.n_groupes_total == 21
    conn = conn_of(db)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM canonical_products WHERE set_code = 'ME05'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_an_empty_canonical_group_is_not_a_shop(db):
    """``--remap`` leaves groups nobody is in; they must not reach the table."""
    score = card(db)
    assert "" not in by_site(score)
    assert score.n_cellules == sum(row.n_produits for row in
                                   (*score.lignes, *score.insuffisantes))


def test_a_member_with_no_observation_does_not_remove_its_group(db):
    """ME02's ``muet`` is a shop with no price. Its *group* still counts.

    The inner join to ``latest`` drops the cell; a query that dropped the group
    with it would silently shrink the comparison — the Phase 4 failure, in a
    statistic instead of on a board.
    """
    score = card(db)
    sites = by_site(score)
    assert "muet" not in sites
    assert "ME02" in _groups_of(db, "pascher")


def test_a_merged_group_is_compared_as_one_product(db):
    """ME16 and ME17 were merged; the two shops must meet inside one group.

    Reading ``products.canonical_id`` directly leaves them in two groups of one
    shop each, which the ``>= 2 shops`` rule then drops entirely — the merge
    would *remove* a comparison instead of creating one.
    """
    got = by_site(card(db))
    for site in ("fusionA", "fusionB", "fusionC"):
        assert site in got, site
        assert got[site].n_produits == 1
    # 80 / 100 / 120 in one group: median 100, so −20%, 0 and +20%, and A is the
    # cheapest. Two groups of one would have removed all three shops instead.
    assert got["fusionA"].ecart_median == pytest.approx(-20.0, abs=0.01)
    assert got["fusionC"].ecart_median == pytest.approx(0.0, abs=0.01)
    assert got["fusionB"].ecart_median == pytest.approx(20.0, abs=0.01)
    assert got["fusionA"].n_moins_cher == 1


def test_a_sold_out_listing_never_scores_its_shop(db):
    """``rupture`` is the cheapest number in the database and unbuyable."""
    assert "rupture" not in by_site(card(db))


def test_a_listing_not_seen_for_two_days_is_not_a_current_price(db):
    """``fantome`` is cheap and was last served five days ago."""
    assert "fantome" not in by_site(card(db))


def test_a_listing_seen_yesterday_is_still_a_current_price(db):
    """``recent`` was served 24h ago — inside the window, and it must count.

    The other half of the window test: ``fantome`` proves 120h is excluded, and
    without this a window narrowed to 6h would look exactly as correct.
    """
    assert "recent" in by_site(card(db))


def test_the_window_is_the_one_the_staleness_badge_uses(db):
    """One 48h in the codebase, not two.

    A listing badged "périmée" on ``/p/{id}`` is exactly one that no longer
    scores its shop here; two constants would let a shop be ranked on a price
    the product page is already disowning.
    """
    from web import app as webapp

    assert insights.COMPARABLE_WINDOW == webapp.STALE_AFTER


def test_a_shop_is_counted_once_per_product_at_its_cheapest(db, tmp_path):
    """A second listing at the same shop is not a second comparison."""
    before = by_site(card(db))["cher"]
    conn = history.connect(db.path)
    pid = add_product(
        conn, site="cher", site_product_id="cher_ME01_bis", name="Display ME01",
        url="https://cher.test/bis", set_code="ME01", product_type="display",
        cls_language="fr",
    )
    observe(conn, pid, amount=95.0)
    conn.commit()
    conn.close()

    after = by_site(card(db))["cher"]
    assert after.n_produits == before.n_produits
    # …and the shop is now judged on the cheaper of its two listings.
    assert after.ecart_median < before.ecart_median


def _groups_of(db, site):
    conn = conn_of(db)
    try:
        rows = conn.execute(
            "SELECT cp.set_code FROM products p "
            "JOIN canonical_products cp ON cp.id = p.canonical_id "
            "WHERE p.site = ?", (site,)
        ).fetchall()
    finally:
        conn.close()
    return {row[0] for row in rows}


# --- the numbers -------------------------------------------------------------


def test_the_deviation_is_against_the_group_median(db):
    """ME01: five shops, median 100 — ``pascher`` is −10% and ``minus`` +30%."""
    conn = conn_of(db)
    try:
        rows = queries.scorecard_rows(conn, insights.cutoff(NOW), grain="site")
    finally:
        conn.close()
    got = {row["site"]: row["ecart_median"] for row in rows}
    # pascher: −10 (ME01), −4.76 (ME02), −18.18 (ME03), 0 (ME04), −20 (OP01)
    assert got["pascher"] == pytest.approx(-10.0, abs=0.01)
    # minus: ME01 alone, 130 against a median of 100
    assert got["minus"] == pytest.approx(30.0, abs=0.01)
    # ME05 has one shop and therefore no median: ``cher``'s +200% there is not in
    # its numbers at all.
    assert got["cher"] == pytest.approx(7.38, abs=0.01)


def test_the_median_is_a_median_and_not_a_mean(db):
    """``cher``'s deviations are 0, 4.76, 10 and 20 — mean 8.69, median 7.38.

    ``milieu`` sits exactly on two medians and reads 0 either way, so it proves
    nothing; ``cher`` is the shop the two statistics disagree about.
    """
    got = by_site(card(db))
    assert got["cher"].ecart_median == pytest.approx(7.38, abs=0.01)


def test_an_even_sample_averages_the_two_middle_values(tmp_path):
    """Four shops at 10, 20, 30 and 100: the median is 25, not 20 and not 30.

    Integer division picking one middle row instead of both is the classic way
    to get this wrong, and it is invisible on odd samples — which is what the
    rest of the fixture is made of.
    """
    path = tmp_path / "paire.db"
    conn = history.connect(path)
    for site, price in (("a", 10.0), ("b", 20.0), ("c", 30.0), ("d", 100.0)):
        pid = add_product(conn, site=site, site_product_id=site, set_code="ME01",
                          product_type="display", cls_language="fr")
        observe(conn, pid, amount=price)
    conn.commit()
    conn.close()

    conn = webdb.connect(path)
    try:
        rows = queries.scorecard_rows(conn, insights.cutoff(NOW), grain="site")
    finally:
        conn.close()
    got = {row["site"]: row["ecart_median"] for row in rows}
    assert got["a"] == pytest.approx((10 - 25) / 25 * 100, abs=0.01)   # −60
    assert got["a"] != pytest.approx(-50.0, abs=0.01)                  # lower middle
    assert got["a"] != pytest.approx(-66.67, abs=0.01)                 # upper middle


def test_a_shop_at_the_median_reads_zero(db):
    """``suisse`` appears on ME03 alone: 114 € against a median of 110 €."""
    got = by_site(card(db))
    assert got["suisse"].n_produits == 1
    assert got["suisse"].ecart_median == pytest.approx((114 - 110) / 110 * 100, abs=0.01)


def test_a_foreign_currency_shop_is_judged_on_its_euros(db):
    """95 CHF is the smallest amount in ME03 and 114 € is not the smallest price.

    Ranking on ``price_amount`` would make ``suisse`` the cheapest shop on ME03
    *and* move the group's median from 110 to 95, so both numbers here move.
    """
    got = by_site(card(db))
    assert got["suisse"].n_moins_cher == 0
    assert got["suisse"].ecart_median == pytest.approx((114 - 110) / 110 * 100, abs=0.01)
    # …and the shop that really is cheapest on ME03 keeps its count.
    assert got["pascher"].n_moins_cher == 5


def test_a_tie_on_the_lowest_price_counts_for_both_shops(db):
    """ME04: two shops at 50 €. You can buy at either, so both are "le moins cher"."""
    got = by_site(card(db))
    assert got["milieu"].n_moins_cher == 1        # ME04 only
    # ME01 (90), ME02 (100), ME03 (90), ME04 (50, tied), OP01 (40)
    assert got["pascher"].n_moins_cher == 5
    assert "OP01" not in _groups_of(db, "milieu")


def test_the_per_game_split_sums_to_the_whole(db):
    got = by_site(card(db))
    for row in (*card(db).lignes, *card(db).insuffisantes):
        assert sum(jeu.n_produits for jeu in row.par_jeu) == row.n_produits
        assert sum(jeu.n_moins_cher for jeu in row.par_jeu) == row.n_moins_cher
    assert {jeu.game for jeu in got["cher"].par_jeu} == {"pokemon", "one_piece"}
    assert {jeu.game for jeu in got["suisse"].par_jeu} == {"pokemon"}


def test_the_per_game_deviation_is_computed_within_the_game(db):
    """``cher`` is +20% on One Piece and +10% overall — not the same number."""
    got = by_site(card(db))
    one_piece = {jeu.game: jeu for jeu in got["cher"].par_jeu}["one_piece"]
    assert one_piece.ecart_median == pytest.approx(20.0, abs=0.01)
    assert got["cher"].ecart_median == pytest.approx(7.38, abs=0.01)


# --- the small-sample policy -------------------------------------------------


def test_a_one_product_shop_is_not_ranked(db):
    """``minus`` appears on one product. It never enters the ranked table."""
    score = card(db)
    assert "minus" in {row.site for row in score.insuffisantes}
    assert "minus" not in {row.site for row in score.lignes}


def test_a_thin_sample_cannot_outrank_a_thick_one_on_any_sort(db):
    """The assertion the whole threshold exists for.

    ``suisse`` is 100% "le moins cher" on nothing and ``minus`` is a single
    sample; whatever the reader sorts by, neither may appear above a shop with a
    real sample. The two populations are separate lists precisely so that no
    ordering can interleave them.
    """
    thin = {"minus", "suisse", "milieu2", "rupture", "fantome"}
    for sort in insights.SCORECARD_SORTS:
        score = card(db, sort=sort)
        assert not (thin & {row.site for row in score.lignes}), sort


def test_the_threshold_is_the_only_thing_separating_them(db):
    """Lower it and the thin shops become rankable — nothing else changes."""
    conn = conn_of(db)
    try:
        rows = queries.scorecard_rows(conn, insights.cutoff(NOW), grain="site")
    finally:
        conn.close()
    everyone = {row["site"] for row in rows}
    score = card(db)
    assert {row.site for row in (*score.lignes, *score.insuffisantes)} == everyone


def test_the_thin_shops_are_shown_and_not_hidden(db):
    """Hiding them would misreport the fleet; ranking them would misreport prices."""
    score = card(db)
    assert score.insuffisantes
    assert [row.site for row in score.insuffisantes] == sorted(
        row.site for row in score.insuffisantes
    )


def test_the_page_states_its_sample(client, db):
    page = client.get("/boutiques")
    assert page.status_code == 200
    score = card(db)
    assert f"<strong>{score.n_groupes}</strong>" in page.text
    assert f"{score.n_groupes_total} produits canoniques" in page.text
    assert f"<strong>{score.n_cellules}</strong>" in page.text
    assert f"<strong>{insights.MIN_SAMPLE}</strong>" in page.text


# --- sorting -----------------------------------------------------------------


def test_the_default_sort_is_coverage(db):
    sites = [row.site for row in card(db).lignes]
    counts = [row.n_produits for row in card(db).lignes]
    assert counts == sorted(counts, reverse=True)
    assert sites == [row.site for row in card(db, sort="couverture").lignes]


def test_every_sort_orders_the_ranked_table(db):
    ranked = card(db, sort="ecart").lignes
    assert [row.ecart_median for row in ranked] == sorted(
        row.ecart_median for row in ranked
    )
    ranked = card(db, sort="ecart_desc").lignes
    assert [row.ecart_median for row in ranked] == sorted(
        (row.ecart_median for row in ranked), reverse=True
    )
    ranked = card(db, sort="moins_cher").lignes
    assert [row.part_moins_cher for row in ranked] == sorted(
        (row.part_moins_cher for row in ranked), reverse=True
    )
    assert [row.site for row in card(db, sort="nom").lignes] == sorted(
        row.site for row in card(db).lignes
    )


def test_an_unknown_sort_falls_back_to_the_default(client, db):
    page = client.get("/boutiques?tri=DROP+TABLE")
    assert page.status_code == 200
    # The select shows the sort actually in force, so an un-whitelisted value
    # reaching the template would leave every option unselected — a page whose
    # dropdown disagrees with its own table.
    assert f'value="{insights.DEFAULT_SCORECARD_SORT}" selected' in page.text
    assert "DROP" not in page.text
    assert [row.site for row in card(db, sort="zzz").lignes] == [
        row.site for row in card(db).lignes
    ]


def test_an_empty_database_renders_the_page(tmp_path):
    """No products at all is a supported state, not a division by zero."""
    path = tmp_path / "vide.db"
    history.connect(path).close()
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=path,
                        SETS_REGISTRY_PATH=tmp_path / "absent.json"),
        clock=lambda: NOW,
    )
    page = TestClient(app, raise_server_exceptions=False).get("/boutiques")
    assert page.status_code == 200
    assert "Aucune boutique" in page.text


# --- the cross-shop minimum --------------------------------------------------


def valeurs(points):
    """The step values, without the terminal "still true when we last looked".

    That last point carries the same value as the one before it and exists only
    to extend the line to ``last_seen_at``; it is asserted on separately by
    :func:`test_the_minimum_is_extended_to_the_last_time_anyone_was_seen`.
    """
    return [point["y"] for point in points if not point.get("actuel")]


def minimum_of(db, head):
    conn = conn_of(db)
    try:
        return insights.cross_site_minimum(queries.canonical_history(conn, head))
    finally:
        conn.close()


def head_of(db, set_code):
    conn = conn_of(db)
    try:
        return conn.execute(
            "SELECT id FROM canonical_products WHERE set_code = ? "
            "AND merged_into IS NULL", (set_code,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_the_minimum_is_the_cheapest_orderable_price_at_each_moment(tmp_path):
    path = tmp_path / "m.db"
    conn = history.connect(path)
    a = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                    product_type="display", cls_language="fr")
    b = add_product(conn, site="b", site_product_id="b", set_code="ME01",
                    product_type="display", cls_language="fr")
    observe(conn, a, at=iso(-10), amount=100.0)
    observe(conn, b, at=iso(-8), amount=90.0)
    observe(conn, b, at=iso(-6), amount=120.0)
    conn.commit()
    head = conn.execute("SELECT canonical_id FROM products WHERE id = ?", (a,)).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    points = insights.cross_site_minimum(rows)
    assert valeurs(points) == [100.0, 90.0, 100.0]


def test_a_sold_out_listing_leaves_the_minimum(tmp_path):
    """The cheapest price in the record is not a price you can pay."""
    path = tmp_path / "m.db"
    conn = history.connect(path)
    a = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                    product_type="display", cls_language="fr")
    b = add_product(conn, site="b", site_product_id="b", set_code="ME01",
                    product_type="display", cls_language="fr")
    observe(conn, a, at=iso(-10), amount=100.0)
    observe(conn, b, at=iso(-8), amount=90.0)
    observe(conn, b, at=iso(-6), amount=90.0, availability="out_of_stock")
    conn.commit()
    head = conn.execute("SELECT canonical_id FROM products WHERE id = ?", (a,)).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    assert valeurs(insights.cross_site_minimum(rows)) == [100.0, 90.0, 100.0]


def test_the_minimum_breaks_when_nothing_is_buyable(tmp_path):
    path = tmp_path / "m.db"
    conn = history.connect(path)
    a = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                    product_type="display", cls_language="fr")
    observe(conn, a, at=iso(-10), amount=100.0)
    observe(conn, a, at=iso(-8), amount=100.0, availability="out_of_stock")
    observe(conn, a, at=iso(-6), amount=95.0, availability="in_stock")
    conn.commit()
    head = conn.execute("SELECT canonical_id FROM products WHERE id = ?", (a,)).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    # ``None`` is a *hole*: the line breaks, it does not fall to zero and it does
    # not draw a straight segment across the days nobody could buy the thing.
    assert valeurs(insights.cross_site_minimum(rows)) == [100.0, None, 95.0]


def test_the_minimum_emits_one_point_per_change(tmp_path):
    path = tmp_path / "m.db"
    conn = history.connect(path)
    a = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                    product_type="display", cls_language="fr")
    b = add_product(conn, site="b", site_product_id="b", set_code="ME01",
                    product_type="display", cls_language="fr")
    observe(conn, a, at=iso(-10), amount=100.0)
    # b is dearer, twice: neither observation moves the minimum.
    observe(conn, b, at=iso(-8), amount=200.0)
    observe(conn, b, at=iso(-7), amount=210.0)
    conn.commit()
    head = conn.execute("SELECT canonical_id FROM products WHERE id = ?", (a,)).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    assert valeurs(insights.cross_site_minimum(rows)) == [100.0]


def test_the_minimum_is_replayed_in_time_order(tmp_path):
    """The rows arrive grouped by shop, not by date.

    :func:`web.queries.canonical_history` orders by ``site, product, observed_at``
    — that is what the per-shop chart wants — so ``b``'s two-week-old
    observations come *after* ``a``'s recent one in the result set. Replaying
    them in that order builds the state machine backwards and answers 95 €
    (``a``'s price alone) instead of 80 €.
    """
    path = tmp_path / "ordre.db"
    conn = history.connect(path)
    a = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                    product_type="display", cls_language="fr")
    b = add_product(conn, site="b", site_product_id="b", set_code="ME01",
                    product_type="display", cls_language="fr")
    # a is observed last, and sorts first.
    observe(conn, a, at=iso(-2), amount=95.0)
    observe(conn, b, at=iso(-20), amount=80.0)
    observe(conn, b, at=iso(-10), amount=200.0)
    conn.commit()
    head = conn.execute("SELECT canonical_id FROM products WHERE id = ?", (a,)).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    assert [row["site"] for row in rows] == ["a", "b", "b"]
    assert valeurs(insights.cross_site_minimum(rows)) == [80.0, 200.0, 95.0]


def test_the_minimum_is_extended_to_the_last_time_anyone_was_seen(db):
    points = minimum_of(db, head_of(db, "ME01"))
    assert points[-1].get("actuel") is True
    assert points[-1]["y"] == points[-2]["y"]


def test_the_minimum_reaches_the_chart_payload(client, db):
    head = head_of(db, "ME01")
    payload = client.get(f"/api/p/{head}/historique.json").json()
    assert payload["minimum"] == minimum_of(db, head)
    assert payload["minimum"]


def test_the_product_page_shows_each_shops_own_record(client, db):
    head = head_of(db, "ME01")
    page = client.get(f"/p/{head}")
    assert page.status_code == 200
    assert "Plus bas par boutique" in page.text
    assert "Le moins cher, toutes boutiques" in page.text
    # …and the table has the rows in it, not only the heading.
    conn = conn_of(db)
    try:
        lows = queries.canonical_lowest_by_site(conn, head)
    finally:
        conn.close()
    assert lows
    body = page.text.split("Plus bas par boutique", 1)[1]
    for row in lows:
        assert f'<td data-label="Boutique">{row["site"]}</td>' in body
    assert "130,00\u00a0€" in body  # ``minus``'s record, printed nowhere else


def test_the_record_low_is_per_shop_and_not_per_listing(db, tmp_path):
    """A shop with two listings has one record, its lowest."""
    conn = history.connect(db.path)
    pid = add_product(
        conn, site="cher", site_product_id="cher_ME01_bis", name="Display ME01",
        url="https://cher.test/bis", set_code="ME01", product_type="display",
        cls_language="fr",
    )
    observe(conn, pid, at=iso(-3), amount=70.0)
    conn.commit()
    conn.close()

    conn = conn_of(db)
    try:
        rows = queries.canonical_lowest_by_site(conn, head_of(db, "ME01"))
    finally:
        conn.close()
    per_site = {row["site"]: row for row in rows}
    assert len(rows) == len(per_site)
    assert per_site["cher"]["prix_eur"] == 70.0
    assert per_site["cher"]["product_id"] == pid


def test_the_record_low_counts_prices_that_are_no_longer_orderable(db):
    """A price displayed the day before a sell-out is a real record."""
    conn = conn_of(db)
    try:
        rows = queries.canonical_lowest_by_site(conn, head_of(db, "ME02"))
    finally:
        conn.close()
    assert {row["site"] for row in rows} >= {"rupture"}
    assert {row["site"] for row in rows}.isdisjoint({"muet"})


def test_the_current_price_per_shop_ignores_the_unbuyable(db):
    conn = conn_of(db)
    try:
        members = queries.canonical_members(conn, head_of(db, "ME02"))
    finally:
        conn.close()
    current = insights.current_by_site(members)
    assert "rupture" not in current
    assert "muet" not in current
    assert current["pascher"] == 100.0


def test_the_current_price_per_shop_is_the_cheapest_of_its_listings(db):
    """A shop with two buyable listings on one product asks the lower price."""
    conn = history.connect(db.path)
    pid = add_product(
        conn, site="pascher", site_product_id="me02_bis", name="Display ME02",
        url="https://pascher.test/bis", set_code="ME02", product_type="display",
        cls_language="fr",
    )
    observe(conn, pid, amount=70.0)
    conn.commit()
    conn.close()

    conn = conn_of(db)
    try:
        members = queries.canonical_members(conn, head_of(db, "ME02"))
    finally:
        conn.close()
    assert insights.current_by_site(members)["pascher"] == 70.0


# --- the sets registry: the file --------------------------------------------


def test_the_serialiser_round_trips_the_committed_file():
    """The property the "commit it by hand" workflow rests on.

    ``data/sets.json`` is git-tracked reference data. If loading and re-dumping
    it moved a single byte, every registry edit would arrive as a 108-entry
    reformat with the real change buried in it.
    """
    raw = COMMITTED_REGISTRY.read_text(encoding="utf-8")
    assert sets_editor.dumps(json.loads(raw)) == raw


def test_the_serialiser_keeps_the_alias_lists_in_their_order(registry):
    """Sorting them would rewrite entries nobody touched.

    Every ``code_aliases`` list in the committed file happens to be sorted
    already, so the round-trip test above cannot see this — and a serialiser
    that sorted them would silently reorder the day someone appends one.
    """
    payload = sets_editor.load(registry)
    sets_editor.find(payload, "pokemon", "ME05")["code_aliases"] = ["ZZ02", "AA01"]
    written = json.loads(sets_editor.dumps(payload))
    rewritten = [e for e in written["sets"] if e["code"] == "ME05" and e["game"] == "pokemon"]
    assert [e["code_aliases"] for e in rewritten] == [["ZZ02", "AA01"]]


def test_the_serialiser_keeps_accents(registry):
    """``ensure_ascii`` would turn "destinées" into ``\u00e9`` escapes.

    The committed file is pure ASCII today and everything :mod:`web.sets_editor`
    writes stays that way — names are stored ``filters.normalize``d, which
    strips accents. So the payload is built **by hand** here, which is also the
    only way the case arises for real: the owner edits and commits this file
    directly, and an accent typed there must survive the next save from the
    screen rather than being re-encoded into escapes under it.
    """
    payload = sets_editor.load(registry)
    sets_editor.find(payload, "pokemon", "ME05")["names"]["fr"].append(
        "destinées rivales"
    )
    assert "destinées rivales" in sets_editor.dumps(payload)
    assert "\\u00e9" not in sets_editor.dumps(payload)


def test_a_new_set_is_written_in_its_sorted_place(registry):
    """``OP00`` belongs between One Piece's EB06 and OP01, not at the end.

    Appending happens to be right for a code that sorts last, which is what
    every hand-written test tends to add; this one does not.
    """
    payload = sets_editor.load(registry)
    sets_editor.add_set(payload, game="one_piece", code="OP00", year=2022)
    codes = [(e["game"], e["code"]) for e in json.loads(sets_editor.dumps(payload))["sets"]]
    assert codes == sorted(codes)
    assert codes.index(("one_piece", "OP00")) < codes.index(("one_piece", "OP01"))


def test_adding_a_set_changes_only_its_own_lines(registry):
    before = registry.read_text(encoding="utf-8").splitlines()
    payload = sets_editor.load(registry)
    sets_editor.add_set(payload, game="pokemon", code="ME16", year=2027,
                        name="ciel ecarlate")
    sets_editor.save(registry, payload)
    after = registry.read_text(encoding="utf-8").splitlines()

    import difflib

    removed = [
        line for line in difflib.unified_diff(before, after, n=0, lineterm="")
        if line.startswith("-") and not line.startswith("---")
    ]
    assert removed == []
    assert len(after) - len(before) == 12


def test_the_written_file_is_what_the_classifier_then_reads(registry):
    payload = sets_editor.load(registry)
    sets_editor.add_set(payload, game="pokemon", code="ME16", year=2027,
                        name="ciel ecarlate")
    sets_editor.save(registry, payload)

    index = classify.load_registry(registry)
    assert index.codes["pokemon"]["ME16"] == "ME16"
    result = classify.classify(
        SimpleNamespace(name="Display Pokémon Ciel Écarlate FR", game="pokemon",
                        category=""),
        index,
    )
    assert result.set_code == "ME16"


def test_a_failed_write_leaves_the_file_and_no_debris(registry, monkeypatch):
    before = registry.read_bytes()

    def boom(*args, **kwargs):
        raise OSError("disque plein")

    monkeypatch.setattr(sets_editor.os, "replace", boom)
    payload = sets_editor.load(registry)
    sets_editor.add_set(payload, game="pokemon", code="ME16", year=2027)
    with pytest.raises(OSError):
        sets_editor.save(registry, payload)

    assert registry.read_bytes() == before
    assert [p.name for p in registry.parent.iterdir()] == [registry.name]


def test_the_temp_file_is_written_beside_the_target(registry, monkeypatch):
    """``os.replace`` is only atomic within one filesystem."""
    seen = {}
    real = sets_editor.tempfile.NamedTemporaryFile

    def spy(*args, **kwargs):
        seen["dir"] = kwargs.get("dir")
        return real(*args, **kwargs)

    monkeypatch.setattr(sets_editor.tempfile, "NamedTemporaryFile", spy)
    sets_editor.save(registry, sets_editor.load(registry))
    assert seen["dir"] == str(registry.parent)


def test_a_missing_registry_is_refused_and_not_invented(tmp_path):
    with pytest.raises(sets_editor.RegistryError):
        sets_editor.load(tmp_path / "absent.json")
    assert not (tmp_path / "absent.json").exists()


# --- the sets registry: validation ------------------------------------------


def test_a_non_canonical_code_is_refused_with_the_spelling_that_works(registry):
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="ME16"):
        sets_editor.add_set(payload, game="pokemon", code="ME 16", year=2027)


def test_a_name_the_matcher_would_throw_away_is_refused(registry):
    """"151" is EV03.5's real name and indistinguishable from a card number.

    ``load_registry`` silently drops an alias this short, so a form that
    accepted it would write a line that never fires and say nothing.
    """
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="151"):
        sets_editor.add_name(payload, game="pokemon", code="ME05",
                             language="en", name="151")


@pytest.mark.parametrize("kwargs", [
    {"game": "other", "code": "ME16", "year": 2027},
    {"game": "magic", "code": "ME16", "year": 2027},
    {"game": "pokemon", "code": "", "year": 2027},
    {"game": "pokemon", "code": "ME16", "year": "bientôt"},
    {"game": "pokemon", "code": "ME16", "year": 1900},
    {"game": "pokemon", "code": "ME05", "year": 2027},
])
def test_a_junk_set_is_refused_and_writes_nothing(registry, kwargs):
    before = registry.read_bytes()
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError):
        sets_editor.add_set(payload, **kwargs)
    assert registry.read_bytes() == before


def test_a_duplicate_set_says_it_already_exists(registry):
    """Its own message, not the alias-collision one.

    ``_owner_of`` would catch this too — a set's own code is a spelling it
    claims — but "ME05 est déjà revendiqué par ME05" is not a sentence anyone
    can act on.
    """
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="existe déjà"):
        sets_editor.add_set(payload, game="pokemon", code="ME05", year=2027)


def test_a_code_alias_another_set_already_claims_is_refused(registry):
    """An alias naming two sets merges them — the ``SV11`` failure, mechanised."""
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="revendiqué"):
        sets_editor.add_code_alias(payload, game="pokemon", code="ME05",
                                   alias="EV10")


def test_an_alias_is_checked_against_regional_codes_too(registry):
    """``SV11B`` is EV10.5B's Japanese spelling in the shipped file.

    It is *only* a regional code — it appears in no ``code_aliases`` list — so a
    collision check that read only those would happily hand it to another set,
    which is exactly the ``SV11`` merge the classifier's registry is written to
    avoid.
    """
    payload = sets_editor.load(registry)
    entry = sets_editor.find(payload, "pokemon", "EV10.5B")
    assert entry["regional_codes"]["jp"] == ["SV11B"]
    assert entry["code_aliases"] == []
    with pytest.raises(sets_editor.RegistryError, match="revendiqué"):
        sets_editor.add_code_alias(payload, game="pokemon", code="ME05",
                                   alias="SV11B")


def test_the_same_code_may_exist_in_both_games(registry):
    """``EB`` is Pokémon's Épée & Bouclier and One Piece's Extra Booster.

    The shipped registry already carries ``EB01`` under both, which is the shape
    a collision check that forgot the game scoping would have refused to create —
    and would go on refusing every alias added to either.
    """
    payload = sets_editor.load(registry)
    assert sets_editor.find(payload, "one_piece", "EB01") is not None
    assert sets_editor.find(payload, "pokemon", "EB01") is not None
    # An alias claimed on one game's EB01 says nothing about the other's.
    sets_editor.add_code_alias(payload, game="pokemon", code="EB01", alias="ZZ01")
    sets_editor.add_code_alias(payload, game="one_piece", code="EB01", alias="ZZ01")
    # ``SWSH01`` is Pokémon EB01's existing alias; the new one is appended to it
    # rather than replacing it, and One Piece's entry is untouched by either.
    assert sets_editor.find(payload, "pokemon", "EB01")["code_aliases"] == [
        "SWSH01", "ZZ01"
    ]
    assert sets_editor.find(payload, "one_piece", "EB01")["code_aliases"] == ["ZZ01"]


def test_a_duplicate_name_is_refused(registry):
    payload = sets_editor.load(registry)
    sets_editor.add_name(payload, game="pokemon", code="ME05", language="en",
                         name="black night deluxe")
    with pytest.raises(sets_editor.RegistryError, match="déjà ce nom"):
        sets_editor.add_name(payload, game="pokemon", code="ME05", language="en",
                             name="Black Night Deluxe")


def test_an_alias_on_an_unknown_set_is_refused(registry):
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="n'existe pas"):
        sets_editor.add_code_alias(payload, game="pokemon", code="ZZ99",
                                   alias="YY88")


def test_the_editors_games_are_the_ones_the_classifier_can_reach():
    """A set filed under ``other`` would be data nothing can ever look up."""
    assert sets_editor.GAMES == ("pokemon", "one_piece")
    assert classify._game_key("other") is None


# --- the sets registry: the screen -------------------------------------------


def post_set(client, **fields):
    return client.post("/admin/sets", data=fields, follow_redirects=False)


def test_the_screen_lists_the_registry(client):
    page = client.get("/admin/sets")
    assert page.status_code == 200
    assert "ME05" in page.text
    assert "nuit noire" in page.text


def test_the_screen_says_how_many_listings_have_no_set_code(client, db):
    page = client.get("/admin/sets")
    conn = conn_of(db)
    try:
        expected = queries.review_motif_counts(conn, None).get("sans_code", 0)
    finally:
        conn.close()
    assert f">{expected}</strong>" in page.text


def test_adding_a_set_through_the_screen_writes_the_file(client, registry):
    response = post_set(client, action="set", game="pokemon", code="ME16",
                        year="2027", name="ciel ecarlate", language="fr")
    assert response.status_code == 303
    payload = sets_editor.load(registry)
    assert sets_editor.find(payload, "pokemon", "ME16")["names"] == {
        "fr": ["ciel ecarlate"]
    }


def test_a_refused_edit_goes_back_to_the_form_with_the_reason(client, registry):
    before = registry.read_bytes()
    response = post_set(client, action="set", game="pokemon", code="ME 16",
                        year="2027")
    assert response.status_code == 303
    assert "erreur=" in response.headers["location"]
    assert registry.read_bytes() == before
    page = client.get(response.headers["location"])
    assert "ME16" in page.text


def test_the_banner_text_is_escaped(client):
    """``?message=`` and ``?erreur=`` are round-tripped from the query string.

    They are written by the redirects above, but anybody can type them, so the
    banner is a reflected-input surface. Jinja autoescapes ``.html`` templates —
    this is the test that says so out loud, since turning that off is one
    ``Jinja2Templates(..., autoescape=False)`` away.
    """
    page = client.get("/admin/sets?erreur=<script>alert(1)</script>")
    assert page.status_code == 200
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;" in page.text


def test_an_unknown_action_is_refused(client, registry):
    before = registry.read_bytes()
    response = post_set(client, action="supprimer", game="pokemon", code="ME05")
    assert response.status_code == 400
    assert registry.read_bytes() == before


def test_the_running_app_sees_the_new_set_without_a_restart(client, db, registry):
    """The edit is worthless until ``app.state.registry`` carries it.

    ``create_app`` loads the registry once; the set-name filter and the review
    screen's ``<select>`` both read that one object, and a cached
    ``set_options`` derived from it.
    """
    app = client.app
    assert ("pokemon", "ME16") not in app.state.registry.entries
    head = head_of(db, "ME16")
    assert "Ciel ecarlate" not in client.get(f"/p/{head}").text
    # Fill the derived cache the review form reads, so dropping it is visible.
    client.get("/admin/verifier")
    assert app.state.set_options is not None
    assert "ME16" not in dict(app.state.set_options["pokemon"])

    post_set(client, action="set", game="pokemon", code="ME16", year="2027",
             name="ciel ecarlate")

    assert ("pokemon", "ME16") in app.state.registry.entries
    assert app.state.set_options is None
    client.get("/admin/verifier")
    assert "ME16" in dict(app.state.set_options["pokemon"])
    # …and the template global that prints set names reads the *live* registry,
    # not the one captured when the app was built.
    set_name = app.state.templates.env.globals["set_name"]
    assert set_name("pokemon", "ME16") == "Ciel ecarlate"

    # …and so does the product page, which resolves the set name itself rather
    # than through that global. ME16 is the fixture's merged group, and the set
    # it names did not exist in the registry a moment ago.
    head = head_of(db, "ME16")
    assert "Ciel ecarlate" in client.get(f"/p/{head}").text


def test_the_screen_404s_when_there_is_no_registry(db, tmp_path):
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db.path,
                        SETS_REGISTRY_PATH=tmp_path / "absent.json"),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    page = client.get("/admin/sets")
    assert page.status_code == 404
    assert not (tmp_path / "absent.json").exists()


# --- the reclassification job -------------------------------------------------


def test_the_reclassify_button_does_not_block_the_request(client, registry):
    """The job runs on its own thread; the POST answers immediately.

    Proved by holding the job open: ``reclassify`` is monkeypatched to block on
    an event, and the response still comes back. Without the thread this test
    would deadlock rather than fail, which is the honest shape of the failure.
    """
    started, release = threading.Event(), threading.Event()
    real = history.reclassify

    def slow(conn, index, **kw):
        started.set()
        assert release.wait(10)
        return real(conn, index, **kw)

    admin.history.reclassify = slow
    try:
        response = client.post("/admin/sets/reclassifier", follow_redirects=False)
        assert response.status_code == 303
        assert started.wait(10)
        assert admin.reclassement.en_cours
        # …and a second click is refused rather than queued.
        second = client.post("/admin/sets/reclassifier", follow_redirects=False)
        assert "déjà en cours" in unquote(second.headers["location"])
    finally:
        release.set()
        admin.reclassement.join(30)
        admin.history.reclassify = real


def test_the_job_re_derives_the_rows_a_registry_edit_reaches(client, db, registry):
    """The end-to-end point of the screen: an entry, then rows that move.

    ``muet`` is filed under a set the registry does not carry until this test
    adds it; before the job it is ungrouped, after it is in a group.
    """
    conn = history.connect(db.path)
    pid = add_product(
        conn, site="orphelin", site_product_id="zz", game="pokemon",
        name="Display Pokémon Ciel Écarlate FR", url="https://o.test/zz",
        set_code=None, product_type=None, cls_language=None, confidence="low",
    )
    observe(conn, pid, amount=42.0)
    conn.commit()
    conn.close()

    def row():
        conn = conn_of(db)
        try:
            return conn.execute(
                "SELECT set_code, canonical_id FROM products WHERE id = ?", (pid,)
            ).fetchone()
        finally:
            conn.close()

    assert row()["set_code"] is None

    post_set(client, action="set", game="pokemon", code="ME16", year="2027",
             name="ciel ecarlate")
    # The file changed; the recorded rows have not.
    assert row()["set_code"] is None

    client.post("/admin/sets/reclassifier", follow_redirects=False)
    assert admin.reclassement.join(30)
    assert admin.reclassement.etat == "terminé", admin.reclassement.message

    after = row()
    assert after["set_code"] == "ME16"
    assert after["canonical_id"] is not None


def test_the_job_keeps_the_product_keys_it_did_not_derive(client, db, registry):
    """The button reclassifies **both** registries, or it destroys half its work.

    ``reclassify`` rewrites every derived column, ``product_key`` included. Run
    without ``data/products.json`` it writes NULL into all of them and silently
    un-groups the line products — the exact opposite of what a curator pressed
    the button for. This is what pins the products registry to the route.
    """
    conn = history.connect(db.path)
    pid = add_product(
        conn, site="poke_geek", site_product_id="ib7", game="one_piece",
        name="Coffret One Piece Illustration Box Vol.7 [IB-07] – Anglais",
        url="https://p.test/ib7", set_code=None, product_type="coffret",
        cls_language="en", confidence="low",
    )
    observe(conn, pid, amount=29.9)
    conn.commit()
    conn.close()

    def row():
        conn = conn_of(db)
        try:
            return conn.execute(
                "SELECT product_key, canonical_id FROM products WHERE id = ?", (pid,)
            ).fetchone()
        finally:
            conn.close()

    assert row()["product_key"] is None  # inserted by hand, never classified

    client.post("/admin/sets/reclassifier", follow_redirects=False)
    assert admin.reclassement.join(30)
    assert admin.reclassement.etat == "terminé", admin.reclassement.message

    after = row()
    assert after["product_key"] == "OP-ILLUSTRATION-BOX#07"
    assert after["canonical_id"] is not None


def test_the_job_reports_a_failure_instead_of_raising_on_a_thread(client, registry):
    def boom(*args, **kwargs):
        raise RuntimeError("base cassée")

    real = history.reclassify
    admin.history.reclassify = boom
    try:
        client.post("/admin/sets/reclassifier", follow_redirects=False)
        assert admin.reclassement.join(30)
        assert admin.reclassement.etat == "échec"
        assert "base cassée" in admin.reclassement.message
        assert client.get("/admin/sets").status_code == 200
    finally:
        admin.history.reclassify = real


def test_the_job_never_writes_through_the_read_only_connection(client, db):
    """It takes its own read-write connection, on its own thread."""
    client.post("/admin/sets/reclassifier", follow_redirects=False)
    assert admin.reclassement.join(30)
    assert admin.reclassement.etat == "terminé", admin.reclassement.message
    with pytest.raises(sqlite3.OperationalError):
        webdb.connect(db.path).execute("UPDATE products SET name = 'x'")


# --- the guard ----------------------------------------------------------------


def test_the_new_admin_routes_are_gated_like_the_others(client):
    """The registry editor is on the existing router, so it inherits the guard."""
    paths = [
        ("GET", "/admin/sets"),
        ("POST", "/admin/sets"),
        ("POST", "/admin/sets/reclassifier"),
    ]
    declared = {
        (method, route.path)
        for route in admin.router.routes
        for method in getattr(route, "methods", set())
    }
    assert set(paths) <= declared

    def refuse():
        raise HTTPException(status_code=401, detail="non authentifié")

    client.app.dependency_overrides[auth.admin_guard] = refuse
    try:
        for method, path in paths:
            assert client.request(method, path).status_code == 401, path
        # …and the public scorecard is untouched by it.
        assert client.get("/boutiques").status_code == 200
    finally:
        client.app.dependency_overrides.clear()


def test_boutiques_is_a_read_only_page(client, db):
    """It renders through the read-only connection like every other public page."""
    assert client.get("/boutiques").status_code == 200
    with pytest.raises(sqlite3.OperationalError):
        webdb.connect(db.path).execute("DELETE FROM observations")


def test_the_page_survives_the_database_going_away(db, registry, tmp_path):
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=tmp_path / "parti.db",
                        SETS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    page = TestClient(app, raise_server_exceptions=False).get("/boutiques")
    assert page.status_code == 503
    assert "indisponible" in page.text.lower()


def test_the_scorecard_never_interpolates_a_request_value():
    """Every grain is a whitelisted column list; nothing else reaches the SQL."""
    for grain in queries.SCORECARD_GRAINS:
        assert re.fullmatch(r"[a-z, ]+", queries.SCORECARD_GRAINS[grain])
    with pytest.raises(KeyError):
        queries._scorecard_sql("site; DROP TABLE products")


def test_the_minimum_collapses_observations_sharing_one_instant(tmp_path):
    """A backfill stamps every listing it seeds with the *same* timestamp.

    Replaying those one shop at a time walks the running minimum down through
    each of them, and every step lands on the same ``x``. Chart.js draws that as
    a vertical plunge at the leading edge — on the live catalogue ``/p/51``
    (ME05 display FR) opened at 1 000 € and fell to 220 € in zero elapsed time,
    a price that was never the cheapest anything.

    One moment is one value: the series must carry only what the minimum settled
    at once every observation bearing that instant had been applied.
    """
    path = tmp_path / "m.db"
    conn = history.connect(path)
    dear = add_product(conn, site="a", site_product_id="a", set_code="ME01",
                       product_type="display", cls_language="fr")
    cheap = add_product(conn, site="b", site_product_id="b", set_code="ME01",
                        product_type="display", cls_language="fr")
    seeded = iso(-10)
    observe(conn, dear, at=seeded, amount=1000.0)
    observe(conn, cheap, at=seeded, amount=220.0)
    observe(conn, cheap, at=iso(-8), amount=210.0)
    conn.commit()
    head = conn.execute(
        "SELECT canonical_id FROM products WHERE id = ?", (dear,)
    ).fetchone()[0]
    conn.close()
    conn = webdb.connect(path)
    try:
        rows = queries.canonical_history(conn, head)
    finally:
        conn.close()

    points = insights.cross_site_minimum(rows)
    # No 1 000 € anywhere: at the only instant it was ever the running minimum,
    # 220 € was already known for the same instant.
    assert valeurs(points) == [220.0, 210.0]
    # And the instant appears once, not twice.
    assert [point["x"] for point in points].count(seeded) == 1


# --- the registry validator refuses what the matcher could never use ---------
#
# Four ways a form post could quietly corrupt ``data/sets.json``, each one
# measured against the committed file before it was closed.


def test_a_name_another_set_already_answers_to_is_refused(registry):
    """The collision check ``add_code_alias`` has, for the *name* half.

    Names compile per game and **flattened across languages**, so filing EB02's
    real French name under EB01 is a collision whatever language it is filed in.
    It is the invisible kind: both aliases compile to the identical pattern and
    match the same span, so ``extract_set``'s two-set guard — which fires on
    *disjoint* matches — never sees it and just returns whichever entry sorted
    first. Every name-attributed listing of the set would move to the wrong
    group on the next reclassification, silently.
    """
    title = classify.normalize("display pokemon clash des rebelles")
    before = classify.extract_set(title, "pokemon", classify.load_registry(registry))
    assert before[0] == "EB02"

    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError, match="EB02"):
        sets_editor.add_name(
            payload, game="pokemon", code="EB01",
            language="fr", name="clash des rebelles",
        )

    sets_editor.save(registry, payload)
    after = classify.extract_set(title, "pokemon", classify.load_registry(registry))
    assert after == before


def test_a_name_the_set_already_has_is_refused_whatever_the_accents(registry):
    """``.lower()`` is not the registry's notion of "the same name".

    Every name in the file is stored ``filters.normalize``d — accent-stripped —
    so "Évolution celeste" is not caught by a case fold against the stored
    "evolution celeste", yet compiles to the very same pattern.
    """
    payload = sets_editor.load(registry)
    with pytest.raises(sets_editor.RegistryError):
        sets_editor.add_name(
            payload, game="pokemon", code="EB07",
            language="fr", name="Évolution celeste",
        )


def test_a_new_name_is_stored_normalised(registry):
    """What is written must be what the matcher is handed at load time."""
    payload = sets_editor.load(registry)
    sets_editor.add_name(
        payload, game="pokemon", code="EB07",
        language="en", name="Darkness Ablaze Deluxe",
    )
    stored = sets_editor.find(payload, "pokemon", "EB07")["names"]["en"]
    assert "darkness ablaze deluxe" in stored
    assert all(name == classify.normalize(name) for name in stored)


@pytest.mark.parametrize("code", ["EV0O5", "ME16.", "ZZZZZZ", "HELLO WORLD"])
def test_a_code_the_matcher_could_never_produce_is_refused(code):
    """``_normalise_registry_code`` returns ``code.upper()`` for a non-code.

    So the "is it already canonical?" round-trip is *vacuously* true for
    anything that is not a near-miss, and only near-misses ("ME6") were ever
    caught. ``extract_set`` only looks up spellings ``_CODE_TOKEN_RE`` matched,
    so each of these would have been a permanently dead entry in a git-tracked
    file — the "I added it and nothing happened" the validator exists to stop.
    """
    with pytest.raises(sets_editor.RegistryError):
        sets_editor.clean_code(code)


@pytest.mark.parametrize("code", ["ME05", "EV10.5", "OP16", "PRB02"])
def test_real_codes_still_pass(code):
    """The stricter rule must not reject the file it is guarding: all 139
    codes and aliases in the committed registry pass it."""
    assert sets_editor.clean_code(code) == code


def test_the_atomic_write_keeps_the_registry_readable(registry):
    """``NamedTemporaryFile`` creates at 0600 and ``os.replace`` carries it over.

    The fleet re-reads this file every five minutes; a write that turned it
    private would break any reader that is not the web app's own user, on a run
    that used to work, saying nothing.
    """
    registry.chmod(0o644)
    payload = sets_editor.load(registry)
    sets_editor.add_name(
        payload, game="pokemon", code="ME05",
        language="en", name="black night edition",
    )
    sets_editor.save(registry, payload)
    assert stat.S_IMODE(registry.stat().st_mode) == 0o644


def test_a_registry_edit_during_a_run_is_not_dropped(client, db, registry):
    """Single-flight is right for the button and wrong for a registry edit.

    Refusing a second run assumes the one in flight will do the work anyway.
    That holds for a button clicked twice over an unchanged file — the job is
    idempotent, the second has nothing to do. It does not hold when the file
    changed in between: ``_pass`` loads ``data/products.json`` when it *starts*,
    so a line seeded a moment later is absent from the index that run is using,
    and a plain refusal drops that line's re-derivation on the floor while the
    page reports success.

    So ``rerun_if_busy`` coalesces: any number of requests arriving mid-run
    become exactly one more pass, never a queue of them.
    """
    passes, started, release = [], threading.Event(), threading.Event()
    real = history.reclassify

    def slow(conn, index, **kw):
        passes.append(1)
        started.set()
        # Only the first pass blocks; the second must be free to finish.
        if len(passes) == 1:
            assert release.wait(10)
        return real(conn, index, **kw)

    admin.history.reclassify = slow
    try:
        assert client.post(
            "/admin/sets/reclassifier", follow_redirects=False
        ).status_code == 303
        assert started.wait(10)

        # Three edits land while the first pass is still blocked.
        for _ in range(3):
            assert admin.reclassement.start(
                lambda: webdb.connect_write(db.path),
                client.app.state.sets_path, client.app.state.products_path, rerun_if_busy=True,
            ) is False
    finally:
        release.set()
        assert admin.reclassement.join(30)
        admin.history.reclassify = real

    assert admin.reclassement.etat == "terminé", admin.reclassement.message
    assert passes == [1, 1], "trois demandes doivent donner une seule reprise"


def test_a_second_click_on_the_button_is_still_refused(client):
    """``rerun_if_busy`` is opt-in: the button's contract does not change."""
    passes, started, release = [], threading.Event(), threading.Event()
    real = history.reclassify

    def slow(conn, index, **kw):
        passes.append(1)
        started.set()
        if len(passes) == 1:
            assert release.wait(10)
        return real(conn, index, **kw)

    admin.history.reclassify = slow
    try:
        client.post("/admin/sets/reclassifier", follow_redirects=False)
        assert started.wait(10)
        client.post("/admin/sets/reclassifier", follow_redirects=False)
    finally:
        release.set()
        assert admin.reclassement.join(30)
        admin.history.reclassify = real

    assert passes == [1], "un second clic ne doit pas relancer le travail"


def test_a_rerun_request_does_not_survive_into_the_next_job(client, db, registry):
    """``_again`` is cleared on the way *in* as well as on the way out.

    It is set by a request that arrived while a run was busy. If that run
    finishes without consuming it — which the lost-wakeup window allowed — the
    flag would sit there and buy the *next*, unrelated job a spurious second
    pass over 11k rows.
    """
    passes = []
    real = history.reclassify

    def counted(conn, index, **kw):
        passes.append(1)
        return real(conn, index, **kw)

    admin.history.reclassify = counted
    try:
        with admin.reclassement._lock:
            admin.reclassement._again = True  # left over from an earlier race
        assert admin.reclassement.start(
            lambda: webdb.connect_write(db.path),
            client.app.state.sets_path, client.app.state.products_path,
        ) is True
        assert admin.reclassement.join(30)
    finally:
        admin.history.reclassify = real

    assert passes == [1], "un drapeau périmé ne doit pas offrir un second passage"
    assert admin.reclassement._again is False


def test_the_job_reports_itself_idle_only_once_it_really_is(client, db, registry):
    """``en_cours`` is a flag released under the lock, not ``thread.is_alive()``.

    A thread stays alive for a window after ``_run`` returns, and a
    ``rerun_if_busy`` request landing in that window set ``_again`` on a thread
    that would never read it again — the seeded line's re-derivation dropped
    while the page said it had been launched.
    """
    assert admin.reclassement.start(
        lambda: webdb.connect_write(db.path),
        client.app.state.sets_path, client.app.state.products_path,
    ) is True
    assert admin.reclassement.join(30)
    assert admin.reclassement.en_cours is False
    # And the job is genuinely free again, rather than merely looking free.
    assert admin.reclassement.start(
        lambda: webdb.connect_write(db.path),
        client.app.state.sets_path, client.app.state.products_path,
    ) is True
    assert admin.reclassement.join(30)

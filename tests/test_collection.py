"""The rules of the collection database — money, not HTTP.

Two halves, split the way ``tests/test_web_admin.py`` splits its own. This file
tests what :mod:`scraper.collection` decides: that a shipping allocation adds up
to what the bank saw, that the valuation ladder picks the rung plan §5 says it
should, that a reference into the *other* database survives a merge. The screens
that put those on a page are ``tests/test_web_collection.py``'s problem.

Offline like the rest of the suite: every test builds both databases in
``tmp_path`` through the real openers, so the schema, the migrations and the
grouping code are the ones the box runs.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from scraper import classify, collection, history

NOW = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
RATES = {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}


# --- fixtures ----------------------------------------------------------------


def add_listing(conn, site, name, price, availability="in_stock", **kw):
    """One ``products`` row plus one observation, grouped by the real code."""
    row = {
        "site": site, "site_product_id": name, "name": name,
        "url": f"https://{site}.test/{name}", "game": "pokemon", "category": "",
        "language": None, "image_url": None,
        "first_seen_at": NOW.isoformat(), "last_seen_at": NOW.isoformat(),
        "set_code": "ME05", "product_type": "display", "cls_language": "fr",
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
    history.map_canonical(conn, product_id, None)
    if price is not None:
        conn.execute(
            "INSERT INTO observations (product_id, observed_at, price_raw, "
            "price_amount, price_currency, price_eur, availability) "
            "VALUES (?, ?, ?, ?, 'EUR', ?, ?)",
            (product_id, NOW.isoformat(), f"{price} €", price, price, availability),
        )
    return product_id


@pytest.fixture
def prices(tmp_path):
    """A price database with one group: 199,00 € in stock, 195,90 € pre-order."""
    path = tmp_path / "state" / "history.db"
    conn = history.connect(path)
    conn.execute("BEGIN IMMEDIATE")
    first = add_listing(conn, "gamesavenue", "Display ME05", 199.00, "in_stock")
    add_listing(conn, "shop-tcg", "Display ME05 bis", 195.90, "preorder")
    # A cheaper listing nobody can buy — the reason "prix mini" is not a bare
    # MIN, and the reason this fixture has three members.
    add_listing(conn, "epuise", "Display ME05 ter", 150.00, "out_of_stock")
    conn.execute("COMMIT")
    canonical_id = conn.execute(
        "SELECT canonical_id FROM products WHERE id = ?", (first,)
    ).fetchone()[0]
    conn.close()
    return type("Prices", (), {"path": path, "canonical_id": canonical_id})


@pytest.fixture
def conn(tmp_path, prices):
    connection = collection.connect(
        tmp_path / "state" / "collection.db", history_db=prices.path
    )
    yield connection
    connection.close()


def an_order(conn, **kw):
    """Two displays at 189 € plus 8,90 € of postage, unless told otherwise."""
    kw.setdefault("placed_on", "2026-08-15")
    kw.setdefault("shop_label", "Games Avenue")
    kw.setdefault("shipping", 8.90)
    kw.setdefault("rates", RATES)
    kw.setdefault("now", NOW)
    kw.setdefault(
        "lines",
        [{"label": "Display ME05 FR", "unit_price": 189.00, "quantity": 2}],
    )
    return collection.record_order(conn, **kw)


# --- the schema --------------------------------------------------------------


def test_a_fresh_database_is_at_the_current_version(tmp_path, prices):
    conn = collection.connect(tmp_path / "c.db", history_db=prices.path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == (
            collection.SCHEMA_VERSION
        )
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table'"
            )
        }
        assert {"orders", "items", "valuations"} <= tables
    finally:
        conn.close()


def test_reopening_an_up_to_date_database_changes_nothing(tmp_path, prices):
    path = tmp_path / "c.db"
    first = collection.connect(path, history_db=prices.path)
    an_order(first)
    first.close()
    second = collection.connect(path, history_db=prices.path)
    try:
        assert len(collection.items(second)) == 2
        assert second.execute("PRAGMA user_version").fetchone()[0] == (
            collection.SCHEMA_VERSION
        )
    finally:
        second.close()


def test_the_price_database_is_attached_read_only(conn):
    """Plan §2's reason 3, as an engine guarantee rather than a promise.

    This is what makes it safe for the collection's *write* connection to read
    prices at all: the screens cannot corrupt the price history even by
    accident, because SQLite refuses.
    """
    assert conn.execute("SELECT COUNT(*) FROM h.products").fetchone()[0] == 3
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("UPDATE h.products SET name = 'écrasé'")
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM h.observations")


def test_a_missing_price_database_is_named_at_the_open(tmp_path):
    with pytest.raises(collection.CollectionError, match="base de prix introuvable"):
        collection.connect(tmp_path / "c.db", history_db=tmp_path / "absente.db")


def test_the_valuation_scopes_cannot_both_be_set(conn):
    """The CHECK, not a convention: two answers to "which valuation applies"."""
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO valuations (scope, canonical_id, item_id, source, amount, "
            "currency, checked_on, created_at) "
            "VALUES ('item', 1, 1, 'manuel', 10, 'EUR', '2026-09-01', '2026-09-01')"
        )


# --- the shipping allocation -------------------------------------------------


def test_the_parts_sum_to_the_whole_exactly():
    """Three units splitting 100,00 € get 33,34 / 33,33 / 33,33, never 99,99."""
    shares = collection.allocate([10, 10, 10], 100.00)
    assert sorted(shares, reverse=True) == [33.34, 33.33, 33.33]
    assert round(sum(shares), 2) == 100.00


@pytest.mark.parametrize(
    "prices_in, total",
    [
        ([189.0, 189.0], 386.90),
        ([189.0, 3.5], 201.40),
        ([1.0, 2.0, 3.0, 4.0, 5.0], 15.07),
        ([0.01, 0.01, 0.01], 1.00),
        ([250.0], 250.0),
    ],
)
def test_the_allocation_never_loses_a_cent(prices_in, total):
    shares = collection.allocate(prices_in, total)
    assert round(sum(shares), 2) == round(total, 2)


def test_postage_lands_in_proportion_to_price():
    """The dear unit carries more of the postage than the cheap one."""
    dear, cheap = collection.allocate([189.00, 3.50], 201.40)
    assert dear > 189.00 and cheap > 3.50
    assert dear - 189.00 > cheap - 3.50


def test_a_free_lot_splits_evenly():
    """Weighting by price divides by zero when every price is zero."""
    assert collection.allocate([0, 0, 0, 0], 12.00) == (3.0, 3.0, 3.0, 3.0)


def test_the_allocation_is_deterministic():
    """Two runs of the same order must produce the same cost of goods."""
    first = collection.allocate([1, 1, 1], 10.00)
    second = collection.allocate([1, 1, 1], 10.00)
    assert first == second


def test_a_negative_total_is_refused():
    with pytest.raises(collection.CollectionError, match="négatif"):
        collection.allocate([10, 10], -5)
    with pytest.raises(collection.CollectionError, match="négatif"):
        collection.allocate([-10, 10], 5)


def test_order_total_is_the_arithmetic_written_once():
    assert collection.order_total(100, 8.90, 1.10, 10) == 100.00


# --- recording an order ------------------------------------------------------


def test_a_quantity_unfolds_into_that_many_units(conn):
    """Plan §3: no ``quantity`` column, because the units diverge."""
    result = an_order(conn)
    assert len(result.item_ids) == 2
    rows = collection.items(conn)
    assert len({row["lot_key"] for row in rows}) == 1
    assert {row["label"] for row in rows} == {"Display ME05 FR"}


def test_two_lines_are_two_lots(conn):
    an_order(
        conn,
        lines=[
            {"label": "Display", "unit_price": 189.0, "quantity": 2},
            {"label": "Sleeves", "unit_price": 3.5},
        ],
    )
    lots = {row["label"]: row["lot_key"] for row in collection.items(conn)}
    assert lots["Display"] != lots["Sleeves"]


def test_the_unit_costs_reconcile_with_the_order(conn):
    result = an_order(conn)
    rows = collection.items(conn)
    assert round(sum(row["unit_cost"] for row in rows), 2) == result.total
    assert result.total == 386.90  # 2 × 189 + 8,90 of postage


def test_the_classification_is_snapshotted_onto_the_item(conn, prices):
    """Denormalised on purpose: a ``--remap`` must never rewrite an accounting row."""
    an_order(
        conn,
        lines=[{
            "label": "Display ME05 FR", "unit_price": 189.0,
            "canonical_id": prices.canonical_id, "game": "pokemon",
            "set_code": "ME05", "product_type": "display", "language": "fr",
        }],
    )
    row = collection.items(conn)[0]
    assert (row["game"], row["set_code"], row["product_type"], row["language"]) == (
        "pokemon", "ME05", "display", "fr",
    )


def test_a_given_total_wins_over_the_computed_one(conn):
    """What the bank saw is what gets divided; the parts stay visible beside it."""
    result = an_order(conn, total=400.00)
    assert result.total == 400.00
    row = collection.orders(conn)[0]
    assert row["items_total"] == 378.00
    assert row["shipping"] == 8.90
    assert row["total"] == 400.00
    # …and the divergence is recoverable, which is what the screen prints.
    computed = collection.order_total(
        row["items_total"], row["shipping"], row["fees"], row["discount"]
    )
    assert round(computed - row["total"], 2) == -13.10
    assert round(sum(r["unit_cost"] for r in collection.items(conn)), 2) == 400.00


def test_a_foreign_currency_is_frozen_at_the_rate_of_the_day(conn):
    result = an_order(
        conn, currency="CHF", shipping=0,
        lines=[{"label": "Display", "unit_price": 200.0}],
    )
    assert result.total == 200.0
    assert result.total_eur == pytest.approx(212.0)
    row = collection.items(conn)[0]
    assert row["currency"] == "CHF"
    assert row["unit_cost"] == 200.0
    assert row["unit_cost_eur"] == pytest.approx(212.0)


def test_a_currency_with_no_rate_is_refused_rather_than_stored_as_null(conn):
    """Money that silently counts for nothing is worse than a refusal."""
    with pytest.raises(collection.CollectionError, match="devise sans taux"):
        an_order(conn, currency="JPY", lines=[{"label": "x", "unit_price": 1}])
    assert collection.orders(conn) == []


@pytest.mark.parametrize(
    "lines, message",
    [
        ([], "sans ligne"),
        ([{"label": "  ", "unit_price": 1}], "sans intitulé"),
        ([{"label": "x", "unit_price": 1, "quantity": 0}], "quantité"),
        ([{"label": "x", "unit_price": 1, "quantity": 5000}], "limite"),
        ([{"label": "x", "unit_price": 1, "state": "neuf"}], "état"),
    ],
)
def test_a_refused_order_writes_nothing(conn, lines, message):
    with pytest.raises(collection.CollectionError, match=message):
        an_order(conn, lines=lines)
    assert collection.orders(conn) == []
    assert collection.items(conn) == []


def test_an_unknown_status_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="état"):
        an_order(conn, status="en route")


def test_a_missing_date_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="date"):
        an_order(conn, placed_on="")


# --- editing -----------------------------------------------------------------


def test_opening_an_item_and_resealing_it_clears_the_date(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.update_item(conn, item_id, state="ouvert", opened_on="2026-08-20")
    assert collection.item(conn, item_id)["opened_on"] == "2026-08-20"
    collection.update_item(conn, item_id, state="scellé")
    assert collection.item(conn, item_id)["opened_on"] is None


def test_only_the_human_owned_columns_are_writable(conn):
    """The cost is a fact of the order, not something a screen may retype."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    with pytest.raises(collection.CollectionError, match="non modifiable"):
        collection.update_item(conn, item_id, unit_cost=1.0)
    with pytest.raises(collection.CollectionError, match="non modifiable"):
        collection.update_item(conn, item_id, canonical_id=1)


def test_editing_an_unknown_item_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.update_item(conn, 999, note="x")


# --- the cross-database reference --------------------------------------------


def test_attaching_snapshots_the_group_identity(conn, prices):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    row = collection.item(conn, item_id)
    assert row["canonical_id"] == prices.canonical_id
    assert (row["game"], row["set_code"], row["product_type"], row["language"]) == (
        "pokemon", "ME05", "display", "fr",
    )
    assert row["groupe"] == "Pokémon ME05 display [FR]"


def test_releasing_an_item_keeps_what_it_is(conn, prices):
    """"A ME05 display whose group I no longer know" beats a row that forgets."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.attach_item(conn, item_id, None)
    row = collection.item(conn, item_id)
    assert row["canonical_id"] is None
    assert row["set_code"] == "ME05"


def test_attaching_to_an_unknown_group_is_refused(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.attach_item(conn, item_id, 4242)


@pytest.mark.parametrize("junk", ["12a", "abc", "-3", "0", "1.5"])
def test_a_malformed_group_id_is_refused_not_read_as_detach(conn, prices, junk):
    """Junk used to fall through to ``None``, which means *release the object*.

    So a mistyped id quietly detached the item and the screen reported success.
    An id that is well-formed but names nothing was already refused; these now
    answer the same way.
    """
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.attach_item(conn, item_id, junk)
    assert collection.item(conn, item_id)["canonical_id"] == prices.canonical_id


def test_an_empty_value_still_detaches(conn, prices):
    """…while the deliberate release keeps working, which is the whole point."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    for empty in (None, "", "  "):
        collection.attach_item(conn, item_id, prices.canonical_id)
        collection.attach_item(conn, item_id, empty.strip() if empty else empty)
        assert collection.item(conn, item_id)["canonical_id"] is None


def merge_a_second_group_into(prices, keep):
    """Create a second group, fold it into ``keep``, return its (dead) id."""
    conn = history.connect(prices.path)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO canonical_products (game, set_code, product_type, language, "
        "display_name, created_by) "
        "VALUES ('pokemon', 'XX', 'display', 'fr', 'autre', 'test')"
    )
    dropped = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute("COMMIT")
    history.merge(conn, keep=keep, drop=dropped)
    conn.close()
    return dropped


def test_an_item_attached_to_a_tombstone_lands_on_the_keeper(conn, prices):
    dropped = merge_a_second_group_into(prices, prices.canonical_id)
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    assert collection.attach_item(conn, item_id, dropped) == prices.canonical_id
    assert collection.item(conn, item_id)["canonical_id"] == prices.canonical_id


def test_a_valuation_typed_on_a_tombstone_lands_on_the_keeper(conn, prices):
    dropped = merge_a_second_group_into(prices, prices.canonical_id)
    valuation_id = collection.set_valuation(
        conn, scope="canonical", target_id=dropped, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    stored = conn.execute(
        "SELECT canonical_id FROM valuations WHERE id = ?", (valuation_id,)
    ).fetchone()[0]
    assert stored == prices.canonical_id


def test_a_canonical_valuation_survives_its_group_being_merged(conn, prices):
    """The high finding: 150 € typed by hand vanished the day somebody merged.

    ``set_valuation`` resolves the chain at *write* time, so the row keeps
    whatever the head was that day. A later merge moves the head; the item then
    joins on the new one and the figure silently stops matching — the portfolio
    total changes on its own, and the valuation disappears from the object page
    so it cannot even be deleted. Both sides resolve now.
    """
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    before = valued(conn, item_id)
    assert (before.rung, before.amount_eur) == ("canonique", 150.0)

    # …now fold that group into a brand-new one, as /admin/fusion would.
    hconn = history.connect(prices.path)
    hconn.execute("BEGIN IMMEDIATE")
    hconn.execute(
        "INSERT INTO canonical_products (game, set_code, product_type, language, "
        "display_name, created_by) "
        "VALUES ('pokemon', 'ME05', 'display', 'en', 'gardé', 'test')"
    )
    keeper = hconn.execute("SELECT last_insert_rowid()").fetchone()[0]
    hconn.execute("COMMIT")
    history.merge(hconn, keep=keeper, drop=prices.canonical_id)
    hconn.close()

    after = valued(conn, item_id)
    assert (after.rung, after.amount_eur) == ("canonique", 150.0)
    # …and it is still listed under the group it now belongs to, so a human can
    # see it and delete it.
    listed = collection.valuations(conn, scope="canonical", target_id=keeper)
    assert [row["amount"] for row in listed] == [150.0]


def test_a_merged_group_keeps_every_valuation_of_the_family(conn, prices):
    """Both sides of a merge contribute, and the newest of the pair wins."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    dropped = merge_a_second_group_into(prices, prices.canonical_id)
    # One valuation written before the merge under the id that later died, one
    # after under the keeper.
    conn.execute(
        "INSERT INTO valuations (scope, canonical_id, source, amount, currency, "
        "amount_eur, checked_on, created_at) "
        "VALUES ('canonical', ?, 'manuel', 80, 'EUR', 80, '2026-08-20', ?)",
        (dropped, NOW.isoformat()),
    )
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).amount_eur == 150.0
    listed = collection.valuations(
        conn, scope="canonical", target_id=prices.canonical_id
    )
    assert sorted(row["amount"] for row in listed) == [80.0, 150.0]


def test_an_item_whose_group_is_merged_away_still_reads_through(conn, prices):
    """A merge rewrites no accounting row; every read follows the chain."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    # …now fold the group the item points at into a *new* one.
    hconn = history.connect(prices.path)
    hconn.execute("BEGIN IMMEDIATE")
    hconn.execute(
        "INSERT INTO canonical_products (game, set_code, product_type, language, "
        "display_name, created_by) "
        "VALUES ('pokemon', 'ME05', 'case', 'fr', 'gardé', 'test')"
    )
    keeper = hconn.execute("SELECT last_insert_rowid()").fetchone()[0]
    hconn.execute("COMMIT")
    history.merge(hconn, keep=keeper, drop=prices.canonical_id)
    hconn.close()

    row = collection.item(conn, item_id)
    assert row["canonical_id"] == prices.canonical_id  # the stored value is untouched
    assert row["cid"] == keeper  # …and the resolved one is the keeper


def test_the_canon_walk_agrees_with_resolve_canonical(conn, prices):
    """The SQL CTE and the Python resolver must answer the same thing.

    :data:`scraper.collection._CANON_CTE` is a second expression of
    :func:`scraper.history.resolve_canonical`, qualified with the attach alias.
    This is the contract that keeps them from drifting — the same role
    ``test_sql_effective_matches_history_effective`` plays in ``web/queries.py``.
    """
    hconn = history.connect(prices.path)
    hconn.execute("BEGIN IMMEDIATE")
    ids = []
    for index in range(3):
        hconn.execute(
            "INSERT INTO canonical_products (game, set_code, product_type, "
            "language, display_name, created_by) "
            f"VALUES ('pokemon', 'X{index}', 'display', 'fr', 'g{index}', 'test')"
        )
        ids.append(hconn.execute("SELECT last_insert_rowid()").fetchone()[0])
    hconn.execute("COMMIT")
    # A chain: ids[0] → ids[1] → ids[2] → the fixture's group.
    history.merge(hconn, keep=ids[1], drop=ids[0])
    history.merge(hconn, keep=ids[2], drop=ids[1])
    history.merge(hconn, keep=prices.canonical_id, drop=ids[2])
    hconn.close()

    walked = dict(
        conn.execute(f"WITH RECURSIVE {collection._CANON_CTE} SELECT id, head FROM canon")
    )
    for start in [*ids, prices.canonical_id]:
        assert walked[start] == history.resolve_canonical(conn, start), start
        assert walked[start] == prices.canonical_id


# --- the valuation ladder ----------------------------------------------------


def valued(conn, item_id, today=TODAY):
    return collection.choose_value(
        collection.item(conn, item_id, today=today), today
    )


def test_with_nothing_known_the_ladder_falls_to_the_purchase_price(conn):
    an_order(conn, lines=[{"label": "Sleeves", "unit_price": 3.50}], shipping=0)
    value = valued(conn, collection.items(conn)[0]["id"])
    assert (value.rung, value.amount_eur) == ("achat", 3.50)
    assert collection.RUNG_MEANING[value.rung] == "aucune"


def test_a_grouped_item_is_valued_at_the_market_floor(conn, prices):
    """The cheapest *orderable latest* price — 195,90 €, not the 150 € nobody can buy."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("marche", 195.90)
    assert collection.RUNG_MEANING[value.rung] == "remplacement"


def test_a_canonical_valuation_outranks_the_market_floor(conn, prices):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("canonique", 150.0)
    assert collection.RUNG_MEANING[value.rung] == "revente"


def test_an_item_valuation_outranks_its_group(conn, prices):
    """The exception the scope exists for: a damaged box, a graded copy."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        source="vente_comparable", checked_on="2026-08-28", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("item", 95.0)


def test_a_canonical_valuation_covers_every_copy_owned(conn, prices):
    """Typed once, applied to all four displays — plan §3's whole point."""
    an_order(conn, lines=[{"label": "Display", "unit_price": 100.0, "quantity": 4}])
    for row in collection.items(conn):
        collection.attach_item(conn, row["id"], prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    values = [collection.choose_value(row, TODAY) for row in collection.items(conn)]
    assert [v.rung for v in values] == ["canonique"] * 4
    assert sum(v.amount_eur for v in values) == 600.0


def test_only_the_newest_valuation_counts(conn, prices):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    for amount, day in ((80, "2026-08-10"), (95, "2026-08-28"), (70, "2026-08-20")):
        collection.set_valuation(
            conn, scope="item", target_id=item_id, amount=amount,
            checked_on=day, rates=RATES, now=NOW,
        )
    assert valued(conn, item_id).amount_eur == 95.0
    # …and nothing was overwritten: the older figures are still on the record.
    assert len(collection.valuations(conn, scope="item", target_id=item_id)) == 3


def test_two_valuations_on_the_same_day_are_broken_by_id(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=10,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=20,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).amount_eur == 20.0


@pytest.mark.parametrize(
    "checked_on, expected_rung",
    [
        ("2026-09-02", "item"),   # tomorrow — a typo, read as fresh
        ("2026-09-01", "item"),   # today
        ("2026-08-02", "item"),   # exactly 30 days
        ("2026-08-01", "marche"), # 31 days — falls through
        ("2026-05-01", "marche"),
    ],
)
def test_the_freshness_window_is_exactly_thirty_days(
    conn, prices, checked_on, expected_rung
):
    assert collection.VALUATION_FRESH.days == 30
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        checked_on=checked_on, rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).rung == expected_rung


def test_a_stale_valuation_falls_through_and_says_so(conn, prices):
    """It stops counting *and* it is flagged — that is what the badge is for."""
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        checked_on="2026-01-05", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert value.rung == "marche"
    assert value.amount_eur == 195.90
    assert value.stale is True
    # The date of the figure that expired, in its own field. ``checked_on`` is
    # the date of the one that *won* and there is none: this value came off a
    # shop price, which has no "relevé le".
    assert value.stale_on == "2026-01-05"
    assert value.checked_on is None


def test_the_winning_date_and_the_expired_one_are_different_fields(conn, prices):
    """One field carrying whichever applied told the reader the wrong thing.

    A stale estimate on the object, a fresh one on its group: the value is the
    group's two-day-old figure, and the object page printed *that* date under
    "elle date du …, donc elle ne compte plus" — describing a current figure as
    four months expired and pointing the re-check queue at the wrong one.
    """
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        checked_on="2026-01-15", rates=RATES, now=NOW,
    )
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("canonique", 150.0)
    assert value.checked_on == "2026-08-30"   # what this number is
    assert value.stale_on == "2026-01-15"     # what needs re-checking
    assert value.stale is True


def test_stale_cannot_disagree_with_the_date_it_comes_from(conn):
    """It is a property of the date, not a second field to keep in step."""
    assert collection.Value(1.0, "marche").stale is False
    assert collection.Value(1.0, "marche", stale_on="2026-01-01").stale is True


def test_a_stale_item_valuation_still_yields_to_a_fresh_group_one(conn, prices):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        checked_on="2026-01-05", rates=RATES, now=NOW,
    )
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert value.rung == "canonique"
    assert value.amount_eur == 150.0


def test_a_group_with_nothing_orderable_has_no_floor(tmp_path):
    """Everything sold out ⇒ no market answer, so the ladder drops a rung."""
    path = tmp_path / "state" / "history.db"
    hconn = history.connect(path)
    hconn.execute("BEGIN IMMEDIATE")
    first = add_listing(hconn, "epuise", "Display ME05", 150.00, "out_of_stock")
    hconn.execute("COMMIT")
    canonical_id = hconn.execute(
        "SELECT canonical_id FROM products WHERE id = ?", (first,)
    ).fetchone()[0]
    hconn.close()

    conn = collection.connect(tmp_path / "c.db", history_db=path)
    try:
        an_order(conn, lines=[{"label": "Display", "unit_price": 189.0}], shipping=0)
        item_id = collection.items(conn)[0]["id"]
        collection.attach_item(conn, item_id, canonical_id)
        value = valued(conn, item_id)
        assert (value.rung, value.amount_eur) == ("achat", 189.0)
    finally:
        conn.close()


# --- valuations --------------------------------------------------------------


def test_a_valuation_needs_a_target(conn):
    with pytest.raises(collection.CollectionError, match="sans cible"):
        collection.set_valuation(
            conn, scope="item", target_id="", amount=10, rates=RATES, now=NOW
        )


def test_a_valuation_on_an_unknown_item_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.set_valuation(
            conn, scope="item", target_id=999, amount=10, rates=RATES, now=NOW
        )


def test_a_negative_valuation_is_refused(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    with pytest.raises(collection.CollectionError, match="négative"):
        collection.set_valuation(
            conn, scope="item", target_id=item_id, amount=-5, rates=RATES, now=NOW
        )


def test_an_unknown_source_is_refused(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    with pytest.raises(collection.CollectionError, match="source"):
        collection.set_valuation(
            conn, scope="item", target_id=item_id, amount=5, source="ebay",
            rates=RATES, now=NOW,
        )


def test_a_valuation_defaults_to_today_and_is_never_undated(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=5, rates=RATES, now=NOW
    )
    stored = collection.valuations(conn, scope="item", target_id=item_id)[0]
    assert stored["checked_on"] == datetime.now(timezone.utc).date().isoformat()


def test_a_foreign_valuation_is_converted(conn):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=100, currency="CHF",
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).amount_eur == pytest.approx(106.0)


def test_deleting_a_valuation_restores_the_rung_below(conn, prices):
    an_order(conn)
    item_id = collection.items(conn)[0]["id"]
    collection.attach_item(conn, item_id, prices.canonical_id)
    valuation_id = collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=95,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).rung == "item"
    collection.delete_valuation(conn, valuation_id)
    assert valued(conn, item_id).rung == "marche"


# --- deleting an order -------------------------------------------------------


def test_deleting_an_order_takes_its_units_with_it(conn):
    result = an_order(conn)
    assert collection.delete_order(conn, result.order_id) == 2
    assert collection.items(conn) == []
    assert collection.orders(conn) == []


def test_an_order_carrying_a_hand_written_estimate_is_not_deleted(conn):
    """A judgement about a specific object is not collateral in a typo fix."""
    result = an_order(conn)
    collection.set_valuation(
        conn, scope="item", target_id=result.item_ids[0], amount=95,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    with pytest.raises(collection.CollectionError, match="estimation"):
        collection.delete_order(conn, result.order_id)
    assert len(collection.items(conn)) == 2


# --- the dashboard -----------------------------------------------------------


def test_the_portfolio_totals_and_their_provenance(conn, prices):
    an_order(
        conn,
        shipping=0,
        lines=[
            {"label": "Display", "unit_price": 189.0, "quantity": 2},
            {"label": "Sleeves", "unit_price": 3.5},
        ],
    )
    rows = collection.items(conn)
    for row in rows:
        if row["label"] == "Display":
            collection.attach_item(conn, row["id"], prices.canonical_id)

    stats = collection.portfolio(conn, today=TODAY)
    assert stats.n_objets == 3
    assert stats.n_lies == 2
    assert stats.investi_eur == 381.50
    # Two displays at the 195,90 € floor plus 3,50 € of sleeves at cost.
    assert stats.valeur_eur == pytest.approx(395.30)
    assert stats.remplacement_eur == pytest.approx(391.80)

    echelons = {row["echelon"]: row for row in stats.par_echelon}
    assert echelons["marche"]["n"] == 2
    assert echelons["achat"]["n"] == 1
    assert sum(row["valeur_eur"] for row in stats.par_echelon) == pytest.approx(
        stats.valeur_eur
    )


@pytest.mark.parametrize("state", ["offert", "perdu"])
def test_an_object_that_has_left_is_in_no_total(conn, prices, state):
    """The dashboard must not claim you own a display you gave away last month.

    ``vendu`` is not in this list because it is not reachable this way — see
    :func:`test_vendu_is_not_a_state_you_can_simply_choose`.
    """
    an_order(conn, lines=[{"label": "Display", "unit_price": 200.0, "quantity": 2}],
             shipping=0)
    rows = collection.items(conn)
    for row in rows:
        collection.attach_item(conn, row["id"], prices.canonical_id)
    full = collection.portfolio(conn, today=TODAY)
    assert full.n_objets == 2
    assert full.investi_eur == 400.0

    collection.update_item(conn, rows[0]["id"], state=state)
    after = collection.portfolio(conn, today=TODAY)
    assert after.n_objets == 1
    assert after.n_sortis == 1
    assert after.investi_eur == 200.0
    assert after.valeur_eur == 195.90
    assert after.remplacement_eur == 195.90
    # …and it is still in the inventory, which is where it belongs.
    assert len(collection.items(conn)) == 2


@pytest.mark.parametrize("state", ["scellé", "ouvert", "gradé"])
def test_an_object_still_owned_stays_in_the_totals(conn, state):
    an_order(conn, lines=[{"label": "Display", "unit_price": 200.0}], shipping=0)
    item_id = collection.items(conn)[0]["id"]
    collection.update_item(conn, item_id, state=state)
    stats = collection.portfolio(conn, today=TODAY)
    assert (stats.n_objets, stats.n_sortis) == (1, 0)
    assert stats.investi_eur == 200.0


def test_held_states_are_a_subset_of_the_vocabulary(conn):
    assert set(collection.HELD_STATES) < set(collection.ITEM_STATES)


def test_the_breakdowns_add_up_to_the_totals(conn, prices):
    an_order(
        conn,
        lines=[
            {"label": "Display", "unit_price": 189.0, "quantity": 2,
             "game": "pokemon", "set_code": "ME05"},
            {"label": "OP boîte", "unit_price": 60.0, "game": "one_piece",
             "set_code": "OP11"},
        ],
    )
    stats = collection.portfolio(conn, today=TODAY)
    for table in (stats.par_jeu, stats.par_etat, stats.par_extension):
        assert sum(row["n"] for row in table) == stats.n_objets
        assert sum(row["investi_eur"] for row in table) == pytest.approx(
            stats.investi_eur, abs=0.02
        )


def test_the_breakdowns_are_heaviest_first(conn):
    an_order(
        conn,
        shipping=0,
        lines=[
            {"label": "petit", "unit_price": 5.0, "set_code": "AAA"},
            {"label": "gros", "unit_price": 500.0, "set_code": "ZZZ"},
        ],
    )
    stats = collection.portfolio(conn, today=TODAY)
    assert [row["cle"] for row in stats.par_extension] == ["ZZZ", "AAA"]


def test_an_empty_collection_is_a_supported_state(conn):
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.n_objets == 0
    assert stats.investi_eur == 0
    assert stats.valeur_eur == 0
    assert stats.par_echelon == ()


def test_the_stale_count_is_what_the_badge_counts(conn, prices):
    an_order(conn)
    for row in collection.items(conn):
        collection.attach_item(conn, row["id"], prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-01-05", rates=RATES, now=NOW,
    )
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.n_perimes == 2
    assert {row["echelon"] for row in stats.par_echelon} == {"marche"}


# --- the prefill -------------------------------------------------------------


def test_the_prefill_carries_the_identity_and_the_floor(conn, prices):
    row = collection.canonical_snapshot(conn, prices.canonical_id)
    assert row["display_name"] == "Pokémon ME05 display [FR]"
    assert row["set_code"] == "ME05"
    assert row["plancher"] == 195.90
    assert row["n_sites"] == 3


def test_the_prefill_follows_a_tombstone(conn, prices):
    dropped = merge_a_second_group_into(prices, prices.canonical_id)
    assert collection.canonical_snapshot(conn, dropped)["id"] == prices.canonical_id


def test_the_prefill_of_nothing_is_none(conn):
    assert collection.canonical_snapshot(conn, None) is None
    assert collection.canonical_snapshot(conn, "abc") is None


# --- keeping a copy ----------------------------------------------------------


def test_the_backup_is_a_database_that_opens(tmp_path, prices):
    path = tmp_path / "state" / "collection.db"
    conn = collection.connect(path, history_db=prices.path)
    an_order(conn)
    conn.close()

    result = collection.backup(path, tmp_path / "backups", today="2026-09-01")
    assert result.path.name == "collection-2026-09-01.db"
    copy = sqlite3.connect(str(result.path))
    try:
        assert copy.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        copy.close()


def test_each_pruner_is_blind_to_the_other_database(tmp_path, prices):
    """One ``backups/`` directory, two retentions, and neither may touch the other."""
    path = tmp_path / "state" / "collection.db"
    conn = collection.connect(path, history_db=prices.path)
    conn.close()
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "history-2020-01-01.db").write_text("pas une base, mais pas la mienne")

    collection.backup(path, dest, keep_days=0, today="2026-09-01")
    assert (dest / "history-2020-01-01.db").exists()

    # …and symmetrically: the history pruner leaves the collection's copies.
    (dest / "collection-2020-01-01.db").write_bytes(b"x")
    history.backup(prices.path, dest, keep_days=0, today="2026-09-01")
    assert (dest / "collection-2020-01-01.db").exists()


def test_the_command_line_backs_up_and_reports(tmp_path, prices, monkeypatch, capsys):
    """``python -m scraper.collection`` — the two things it can do.

    Worth a test even though it is thin: nothing else imports :func:`main`, so a
    wrong argument to a helper in it is invisible until the night cron runs it.
    """
    import config as project_config

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (prices.path).replace(state / "history.db")
    monkeypatch.setattr(project_config, "STATE_DIR", state, raising=False)
    monkeypatch.setattr(project_config, "BASE_DIR", tmp_path, raising=False)

    # Nothing to back up yet: says so, and fails rather than writing an empty one.
    assert collection.main(["--backup"]) == 1
    assert "rien à sauvegarder" in capsys.readouterr().out

    conn = collection.connect(
        collection.db_path(state), history_db=state / "history.db"
    )
    an_order(conn)
    conn.close()

    assert collection.main([]) == 0
    summary = capsys.readouterr().out
    assert "2 objet(s)" in summary
    assert "386.90" in summary

    assert collection.main(["--backup"]) == 0
    assert "collection-" in capsys.readouterr().out
    assert list((tmp_path / "backups").glob("collection-*.db"))


def test_the_collection_is_kept_far_longer_than_the_price_history(tmp_path, prices):
    """Different value, different retention — plan §2's first reason, in a number."""
    assert collection.BACKUP_KEEP_DAYS > history.BACKUP_KEEP_DAYS
    path = tmp_path / "state" / "collection.db"
    conn = collection.connect(path, history_db=prices.path)
    conn.close()
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "collection-2026-01-01.db").write_bytes(b"x")
    result = collection.backup(path, dest, today="2026-09-01")
    assert result.pruned == ()  # eight months old, and still inside a year


# --- phase B: the money that comes back --------------------------------------


def test_the_net_of_a_sale_takes_the_seller_costs_out():
    """260 € that cost 12 € of commission and 6 € of postage returned 242 €."""
    assert collection.sale_net(260, 12, 6) == 242.0
    assert collection.sale_net(60) == 60.0


def test_selling_marks_the_object_sold_in_the_same_breath(conn):
    """One transaction writes both facts, so they can never disagree."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    collection.record_sale(
        conn, item_id=item_id, sold_on="2026-08-28", gross=260, fees=12,
        shipping_paid=6, channel="vinted", rates=RATES, now=NOW,
    )
    row = collection.item(conn, item_id)
    assert row["state"] == "vendu"
    assert row["vendu_net_eur"] == 242.0
    assert row["vendu_le"] == "2026-08-28"
    assert row["vendu_ou"] == "vinted"


def test_a_unit_sells_once(conn):
    result = an_order(conn)
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    with pytest.raises(collection.CollectionError, match="déjà été vendu"):
        collection.record_sale(
            conn, item_id=result.item_ids[0], sold_on="2026-08-29", gross=300,
            rates=RATES, now=NOW,
        )
    assert len(collection.sales(conn)) == 1


def test_selling_an_unknown_object_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.record_sale(
            conn, item_id=999, sold_on="2026-08-28", gross=10, rates=RATES, now=NOW
        )


def test_a_negative_sale_is_refused(conn):
    result = an_order(conn)
    with pytest.raises(collection.CollectionError, match="négatif"):
        collection.record_sale(
            conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=-1,
            rates=RATES, now=NOW,
        )
    assert collection.sales(conn) == []


def test_a_sale_in_another_currency_is_converted(conn):
    result = an_order(conn)
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=100,
        currency="CHF", rates=RATES, now=NOW,
    )
    assert collection.sale(conn, result.item_ids[0])["net_eur"] == pytest.approx(106.0)


def test_undoing_a_sale_restores_the_state_it_was_sold_from(conn):
    """Not "scellé" by default — that would re-seal every display sold opened."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    collection.update_item(conn, item_id, state="ouvert", opened_on="2026-08-01")
    sale_id = collection.record_sale(
        conn, item_id=item_id, sold_on="2026-08-28", gross=260, rates=RATES, now=NOW,
    )
    assert collection.item(conn, item_id)["state"] == "vendu"
    collection.delete_sale(conn, sale_id)
    assert collection.item(conn, item_id)["state"] == "ouvert"
    assert collection.sales(conn) == []


def test_undoing_an_unknown_sale_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.delete_sale(conn, 999)


def test_a_sold_object_leaves_the_totals_and_enters_the_realised_gain(conn, prices):
    an_order(conn, shipping=0,
             lines=[{"label": "Display", "unit_price": 200.0, "quantity": 2}])
    rows = collection.items(conn)
    for row in rows:
        collection.attach_item(conn, row["id"], prices.canonical_id)

    before = collection.portfolio(conn, today=TODAY)
    assert (before.n_objets, before.investi_eur) == (2, 400.0)
    assert before.realisee_eur == 0.0

    collection.record_sale(
        conn, item_id=rows[0]["id"], sold_on="2026-08-28", gross=260, fees=12,
        shipping_paid=6, rates=RATES, now=NOW,
    )
    after = collection.portfolio(conn, today=TODAY)
    assert (after.n_objets, after.n_sortis) == (1, 1)
    assert after.investi_eur == 200.0
    # 242 € net against a 200 € cost of goods.
    assert after.realisee_eur == 42.0
    assert after.ventes_eur == 242.0
    assert after.n_vendus == 1


def test_a_sale_at_a_loss_is_a_negative_realised_gain(conn):
    result = an_order(conn, shipping=0,
                      lines=[{"label": "Display", "unit_price": 200.0}])
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=150,
        rates=RATES, now=NOW,
    )
    assert collection.portfolio(conn, today=TODAY).realisee_eur == -50.0


def test_latent_and_realised_are_different_numbers(conn, prices):
    """One is money that came in; the other is an estimate. Never one figure."""
    an_order(conn, shipping=0,
             lines=[{"label": "Display", "unit_price": 200.0, "quantity": 2}])
    rows = collection.items(conn)
    for row in rows:
        collection.attach_item(conn, row["id"], prices.canonical_id)
    collection.record_sale(
        conn, item_id=rows[0]["id"], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.realisee_eur == 60.0            # 260 net − 200 cost
    assert stats.latente_eur == pytest.approx(-4.10)  # 195,90 floor − 200 cost
    assert stats.latente_eur != stats.realisee_eur


def test_latent_gain_is_derived_from_the_two_figures_beside_it(conn):
    an_order(conn, shipping=0, lines=[{"label": "x", "unit_price": 10.0}])
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.latente_eur == round(stats.valeur_eur - stats.investi_eur, 2)


# --- phase B: order states (plan §4.2) ---------------------------------------


def test_the_three_money_questions_are_not_a_partition(conn):
    """A paid, undelivered order is both spent *and* awaited. Both must say so."""
    an_order(conn, shipping=0, status="commandé",
             lines=[{"label": "Précommande", "unit_price": 180.0}])
    an_order(conn, shipping=0, status="payé",
             lines=[{"label": "En route", "unit_price": 60.0}])
    an_order(conn, shipping=0, status="reçu",
             lines=[{"label": "Arrivé", "unit_price": 200.0}])

    stats = collection.portfolio(conn, today=TODAY)
    assert stats.engage_eur == 180.0
    assert stats.attendu_eur == 60.0
    assert stats.n_attendus == 1
    assert stats.depense_eur == 260.0  # payé + reçu, and the awaited one is in it


@pytest.mark.parametrize("status", ["annulé", "remboursé"])
def test_a_cancelled_order_leaves_the_money_and_its_objects(conn, prices, status):
    """Its items never arrived, so they are not owned either — plan §4.2."""
    kept = an_order(conn, shipping=0, status="reçu",
                    lines=[{"label": "Arrivé", "unit_price": 200.0}])
    dead = an_order(conn, shipping=0, status="payé",
                    lines=[{"label": "Annulé", "unit_price": 180.0}])
    for row in collection.items(conn):
        collection.attach_item(conn, row["id"], prices.canonical_id)

    before = collection.portfolio(conn, today=TODAY)
    assert (before.n_objets, before.depense_eur) == (2, 380.0)

    collection.set_order_status(conn, dead.order_id, status)
    after = collection.portfolio(conn, today=TODAY)
    assert after.n_objets == 1
    assert after.n_sortis == 1
    assert after.depense_eur == 200.0
    assert after.attendu_eur == 0.0
    assert after.investi_eur == 200.0
    assert kept.order_id != dead.order_id


@pytest.mark.parametrize("status", ["annulé", "remboursé"])
def test_an_order_something_was_sold_out_of_cannot_be_cancelled(conn, status):
    """"Never delivered" and "I sold it" cannot both be true.

    Silently dropping the sale from the realised figure erases money that really
    came in; keeping it has the dashboard assert a sale of something that never
    arrived. The realistic route here is a *partial* refund, and a status is a
    property of the whole order — so this refuses and lets a human say which it
    is. Same rule as :func:`delete_order`.
    """
    result = an_order(conn, shipping=0, status="reçu",
                      lines=[{"label": "Display", "unit_price": 200.0}])
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    assert collection.portfolio(conn, today=TODAY).realisee_eur == 60.0

    with pytest.raises(collection.CollectionError, match="vendu"):
        collection.set_order_status(conn, result.order_id, status)

    stats = collection.portfolio(conn, today=TODAY)
    assert stats.realisee_eur == 60.0
    assert stats.n_vendus == 1
    assert collection.orders(conn)[0]["status"] == "reçu"


def test_a_cancellable_order_is_still_cancellable_once_the_sale_is_undone(conn):
    result = an_order(conn, shipping=0, status="reçu",
                      lines=[{"label": "Display", "unit_price": 200.0}])
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    collection.delete_sale(conn, collection.sales(conn)[0]["id"])
    collection.set_order_status(conn, result.order_id, "annulé")
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.n_objets == 0
    assert stats.realisee_eur == 0.0


def test_the_realised_figure_and_the_sales_listing_are_one_population(conn):
    """The dashboard links to /collection/ventes as "le détail"; it must be one."""
    result = an_order(conn, shipping=0,
                      lines=[{"label": "Display", "unit_price": 200.0, "quantity": 2}])
    for item_id, gross in zip(result.item_ids, (260, 150)):
        collection.record_sale(
            conn, item_id=item_id, sold_on="2026-08-28", gross=gross,
            rates=RATES, now=NOW,
        )
    stats = collection.portfolio(conn, today=TODAY)
    listed = collection.sales(conn)
    assert stats.n_vendus == len(listed)
    assert stats.ventes_eur == round(sum(row["net_eur"] for row in listed), 2)
    assert stats.realisee_eur == round(sum(row["gain_eur"] for row in listed), 2)


def test_an_unknown_status_is_refused_and_changes_nothing(conn):
    result = an_order(conn)
    with pytest.raises(collection.CollectionError, match="état"):
        collection.set_order_status(conn, result.order_id, "en route")
    assert collection.orders(conn)[0]["status"] == "reçu"


def test_setting_the_status_of_an_unknown_order_is_refused(conn):
    with pytest.raises(collection.CollectionError, match="introuvable"):
        collection.set_order_status(conn, 999, "payé")


def test_the_status_groupings_are_drawn_from_one_vocabulary(conn):
    """Every grouping is made of real statuses, and the dead ones are disjoint."""
    for group in (
        collection.COMMITTED_STATUSES,
        collection.AWAITED_STATUSES,
        collection.CHARGED_STATUSES,
        collection.DEAD_ORDER_STATUSES,
    ):
        assert set(group) <= set(collection.ORDER_STATUSES), group
    live = set(collection.COMMITTED_STATUSES) | set(collection.CHARGED_STATUSES)
    assert not live & set(collection.DEAD_ORDER_STATUSES)
    # …and the overlap that is deliberate really is there.
    assert set(collection.AWAITED_STATUSES) < set(collection.CHARGED_STATUSES)


def test_an_order_with_a_sale_is_not_deletable(conn):
    """A realised gain must not vanish as a side effect of tidying a purchase."""
    result = an_order(conn)
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    with pytest.raises(collection.CollectionError, match="vendu"):
        collection.delete_order(conn, result.order_id)
    assert len(collection.sales(conn)) == 1


def test_the_sales_listing_carries_the_gain_of_each(conn):
    result = an_order(conn, shipping=0,
                      lines=[{"label": "Display", "unit_price": 200.0}])
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260, fees=12,
        shipping_paid=6, rates=RATES, now=NOW,
    )
    row = collection.sales(conn)[0]
    assert row["label"] == "Display"
    assert row["net_eur"] == 242.0
    assert row["cout_eur"] == 200.0
    assert row["gain_eur"] == 42.0


def test_migration_two_lands_on_a_phase_a_database(tmp_path, prices):
    """The ladder has to carry an existing collection forward, not only a new one.

    Built at version 1 with real rows, then reopened by the current code: the
    orders and items have to survive, which is the only thing that matters about
    a migration over the one file in the project that does not regenerate.
    """
    path = tmp_path / "state" / "collection.db"
    original = collection._MIGRATIONS
    # Captured, not written out: restoring a hardcoded 2 pins the module global
    # for the rest of the session the day phase C bumps it to 3, and the test
    # that checks a fresh database is at the current version then fails against
    # a stale constant — a failure a long way from its cause.
    original_version = collection.SCHEMA_VERSION
    try:
        collection._MIGRATIONS = [step for step in original if step[0] <= 1]
        collection.SCHEMA_VERSION = 1
        old = collection.connect(path, history_db=prices.path)
        an_order(old)
        assert old.execute("PRAGMA user_version").fetchone()[0] == 1
        old.close()
    finally:
        collection._MIGRATIONS = original
        collection.SCHEMA_VERSION = original_version

    now = collection.connect(path, history_db=prices.path)
    try:
        assert now.execute("PRAGMA user_version").fetchone()[0] == original_version
        assert len(collection.items(now)) == 2
        assert collection.sales(now) == []
        # …and the new table is usable straight away.
        collection.record_sale(
            now, item_id=collection.items(now)[0]["id"], sold_on="2026-08-28",
            gross=100, rates=RATES, now=NOW,
        )
        assert len(collection.sales(now)) == 1
    finally:
        now.close()


def test_vendu_is_not_a_state_you_can_simply_choose(conn):
    """The rule lives in the store, not in a <select> that omits the option.

    Hiding it in the form would be cosmetic: a crafted POST would still produce
    an object that has left every total with nothing recording what it brought
    in — which is the hole phase B exists to close.
    """
    result = an_order(conn)
    item_id = result.item_ids[0]
    with pytest.raises(collection.CollectionError, match="enregistrant la vente"):
        collection.update_item(conn, item_id, state="vendu")
    assert collection.item(conn, item_id)["state"] == "scellé"


def test_a_sold_object_can_still_be_edited(conn):
    """…and the form it was loaded from still round-trips, sold state included."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    collection.record_sale(
        conn, item_id=item_id, sold_on="2026-08-28", gross=260, rates=RATES, now=NOW,
    )
    collection.update_item(conn, item_id, state="vendu", storage="Parti", note="ok")
    row = collection.item(conn, item_id)
    assert (row["state"], row["storage"]) == ("vendu", "Parti")


def test_a_sold_object_cannot_be_moved_back_out_of_vendu(conn):
    """The other half of the rule: it was one-way, so a unit could be in both.

    Leaving ``vendu`` while the sale stands puts the object back into the held
    totals without taking it out of the realised ones — measured: the same
    display counted as 200 € owned *and* as a 60 € realised gain.
    """
    result = an_order(conn, shipping=0,
                      lines=[{"label": "Display", "unit_price": 200.0}])
    item_id = result.item_ids[0]
    collection.record_sale(
        conn, item_id=item_id, sold_on="2026-08-28", gross=260, rates=RATES, now=NOW,
    )
    for state in ("scellé", "ouvert", "perdu"):
        with pytest.raises(collection.CollectionError, match="porte une vente"):
            collection.update_item(conn, item_id, state=state)

    stats = collection.portfolio(conn, today=TODAY)
    assert stats.n_objets == 0          # not owned…
    assert stats.n_vendus == 1          # …and counted exactly once, as realised
    assert stats.investi_eur == 0.0


def test_undoing_the_sale_is_the_way_back(conn):
    result = an_order(conn, shipping=0,
                      lines=[{"label": "Display", "unit_price": 200.0}])
    item_id = result.item_ids[0]
    collection.update_item(conn, item_id, state="ouvert")
    sale_id = collection.record_sale(
        conn, item_id=item_id, sold_on="2026-08-28", gross=260, rates=RATES, now=NOW,
    )
    collection.delete_sale(conn, sale_id)
    assert collection.item(conn, item_id)["state"] == "ouvert"
    collection.update_item(conn, item_id, state="scellé")
    assert collection.item(conn, item_id)["state"] == "scellé"


@pytest.mark.parametrize(
    "field, value",
    [("fees", -12), ("shipping_paid", -6), ("gross", -1)],
)
def test_no_part_of_a_sale_may_be_negative(conn, field, value):
    """A negative fee *adds* to the net: 260 € with "-12" of commission books 72 €."""
    result = an_order(conn)
    kwargs = {"gross": 260, "fees": 0, "shipping_paid": 0}
    kwargs[field] = value
    with pytest.raises(collection.CollectionError, match="négatif"):
        collection.record_sale(
            conn, item_id=result.item_ids[0], sold_on="2026-08-28",
            rates=RATES, now=NOW, **kwargs,
        )
    assert collection.sales(conn) == []

# --- phase C: what came out of the box ---------------------------------------


def opened(conn, *, grading=0.0, prices=(180.0, 45.0), vrac=8.0, day="2026-08-25"):
    """One display, opened, with two named cards and a bulk line.

    Returns ``(item_id, [card ids], bulk id)``. A price of ``None`` leaves that
    card unvalued, which is the case the "3 des 7 estimées" wording exists for.
    """
    result = an_order(
        conn, shipping=0, lines=[{"label": "Display ME05 FR", "unit_price": 189.0}]
    )
    item_id = result.item_ids[0]
    ids = []
    for index, amount in enumerate(prices):
        card_id = collection.add_card(
            conn, item_id, name=f"Carte {index}", set_code="ME05",
            grading_cost=grading if index == 0 else 0,
            opened_on="2026-08-20", now=NOW,
        )
        ids.append(card_id)
        if amount is not None:
            collection.set_valuation(
                conn, scope="card", target_id=card_id, amount=amount,
                checked_on=day, rates=RATES, now=NOW,
            )
    bulk_id = collection.set_bulk(conn, item_id, quantity=190, now=NOW)
    if vrac is not None:
        collection.set_valuation(
            conn, scope="card", target_id=bulk_id, amount=vrac,
            checked_on=day, rates=RATES, now=NOW,
        )
    return item_id, ids, bulk_id


def test_the_cards_table_arrives_with_a_card_id_on_sales(tmp_path, prices):
    """Migration 3, and the column phase B deliberately left out.

    Phase B's schema comment says a nullable ``card_id`` pointing at a table
    that does not exist is one nobody can check, and promised it with the
    migration that creates ``cards``. This is that promise, tested from a real
    v2 database with rows in it rather than from a fresh file.
    """
    path = tmp_path / "state" / "collection.db"
    original = collection._MIGRATIONS
    original_version = collection.SCHEMA_VERSION
    try:
        collection._MIGRATIONS = [step for step in original if step[0] <= 2]
        collection.SCHEMA_VERSION = 2
        old = collection.connect(path, history_db=prices.path)
        result = an_order(old, shipping=0,
                          lines=[{"label": "Display", "unit_price": 200.0}])
        old.execute(
            "INSERT INTO valuations (scope, item_id, source, amount, currency, "
            "amount_eur, checked_on, created_at) "
            "VALUES ('item', ?, 'manuel', 210, 'EUR', 210, '2026-08-20', ?)",
            (result.item_ids[0], NOW.isoformat()),
        )
        old.commit()
        collection.record_sale(
            old, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
            rates=RATES, now=NOW,
        )
        before = [dict(row) for row in old.execute("SELECT * FROM sales")]
        old.close()
    finally:
        collection._MIGRATIONS = original
        collection.SCHEMA_VERSION = original_version

    now = collection.connect(path, history_db=prices.path)
    try:
        assert now.execute("PRAGMA user_version").fetchone()[0] == original_version
        assert now.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert now.execute("PRAGMA foreign_key_check").fetchall() == []
        # Both rebuilt tables keep every value they had.
        after = [dict(row) for row in now.execute("SELECT * FROM sales")]
        assert len(after) == len(before) == 1
        assert all(after[0][key] == value for key, value in before[0].items())
        assert after[0]["card_id"] is None
        assert len(collection.valuations(now)) == 1
        columns = {row[1] for row in now.execute("PRAGMA table_info(valuations)")}
        assert "card_id" in columns
    finally:
        now.close()


@pytest.mark.parametrize(
    "sql, args",
    [
        ("INSERT INTO cards (item_id, quantity, name, created_at) "
         "VALUES (?, 2, 'x', 'n')", None),
        ("INSERT INTO cards (item_id, created_at) VALUES (?, 'n')", None),
        ("INSERT INTO cards (item_id, is_bulk, quantity, grade, created_at) "
         "VALUES (?, 1, 190, 'PSA 10', 'n')", None),
        ("INSERT INTO cards (item_id, is_bulk, quantity, grading_cost, created_at) "
         "VALUES (?, 1, 190, 12.0, 'n')", None),
    ],
)
def test_the_schema_refuses_a_card_row_that_makes_no_sense(conn, sql, args):
    """The rules that are in the CHECK rather than only in Python.

    A count belongs to the bulk line and to nothing else — ``items`` has no
    quantity column because units diverge, and a notable card diverges the same
    way. A card with no name is a row nobody can act on. And a *bulk* line with
    a grade or a grading cost is a contradiction: it is the undifferentiated
    remainder, so there is no "it" to have been graded.
    """
    result = an_order(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, (result.item_ids[0],))


def test_there_is_one_bulk_line_per_opening(conn):
    """"Le reste" is singular, and two remainders would silently add up."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    first = collection.set_bulk(conn, item_id, quantity=190, now=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO cards (item_id, is_bulk, quantity, created_at) "
            "VALUES (?, 1, 40, 'n')",
            (item_id,),
        )
    # Correcting the count edits the line that is there rather than adding one,
    # which is also what a double-submitted form needs to do.
    again = collection.set_bulk(conn, item_id, quantity=205, note="communes", now=NOW)
    assert again == first
    lignes = [row for row in collection.cards(conn, item_id=item_id) if row["is_bulk"]]
    assert len(lignes) == 1
    assert lignes[0]["quantity"] == 205
    assert lignes[0]["note"] == "communes"


@pytest.mark.parametrize("offset", [-5, 0, 1, 29, 30, 31, 90, 400])
def test_the_freshness_rule_is_the_same_in_python_and_in_sql(conn, offset):
    """One rule, two consumers — and something proving they still agree.

    The cards rung is an aggregate, so its freshness is decided inside the query
    while the other two rungs are decided in Python. That is a vocabulary stated
    twice, and this project's rule for those is that a test walks both. Same
    shape as the ``_CANON_CTE`` / ``resolve_canonical`` agreement above.
    """
    day = (TODAY - timedelta(days=offset)).isoformat()
    item_id, ids, _ = opened(conn, prices=(180.0,), vrac=None, day=day)
    row = collection.item(conn, item_id, today=TODAY)
    assert bool(row["n_cartes_estimees"]) == collection._fresh(day, TODAY)
    assert (row["cartes_perimee_le"] is not None) == (not collection._fresh(day, TODAY))


def test_recording_a_card_opens_the_box_in_the_same_transaction(conn):
    """A ``scellé`` object with four cards on the table is a contradiction."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    assert collection.item(conn, item_id, today=TODAY)["state"] == "scellé"
    collection.add_card(conn, item_id, name="Dracaufeu ex", opened_on="2026-08-20",
                        now=NOW)
    row = collection.item(conn, item_id, today=TODAY)
    assert row["state"] == "ouvert"
    assert row["opened_on"] == "2026-08-20"


def test_the_bulk_line_alone_also_opens_the_box(conn):
    """The realistic entry order: 190 commons typed before any chase is."""
    result = an_order(conn)
    collection.set_bulk(conn, result.item_ids[0], quantity=190, now=NOW)
    assert collection.item(conn, result.item_ids[0], today=TODAY)["state"] == "ouvert"


@pytest.mark.parametrize("state", ["vendu", "perdu", "offert"])
def test_a_box_that_is_gone_cannot_produce_cards(conn, state):
    result = an_order(conn)
    item_id = result.item_ids[0]
    if state == "vendu":
        collection.record_sale(conn, item_id=item_id, sold_on="2026-08-28",
                               gross=200, rates=RATES, now=NOW)
    else:
        collection.update_item(conn, item_id, state=state)
    with pytest.raises(collection.CollectionError, match="ne produit pas de cartes"):
        collection.add_card(conn, item_id, name="Dracaufeu ex", now=NOW)


# --- the §4.4 ladder ---------------------------------------------------------


def test_an_opened_box_is_worth_its_cards_and_not_the_sealed_price(conn, prices):
    """Plan §4.4, and the single reason this phase exists.

    The same display, attached to a group whose market floor is 195,90 €. Sealed
    it is worth that; opened it is worth the 233 € that came out of it. Holding
    an opened box at the sealed price would make opening cost nothing on the
    dashboard, which makes the whole "ouvrir ou garder scellé ?" question
    unanswerable.
    """
    item_id, _, _ = opened(conn)
    collection.attach_item(conn, item_id, prices.canonical_id)
    row = collection.item(conn, item_id, today=TODAY)
    assert row["prix_marche"] == 195.90          # the sealed rung is still there…
    value = collection.choose_value(row, TODAY)
    assert (value.rung, value.amount_eur) == ("cartes", 233.0)   # …and unused
    assert collection.RUNG_MEANING[value.rung] == "revente"


def test_a_group_estimate_does_not_reach_an_opened_box_either(conn, prices):
    """A hand-entered *group* price is about a sealed copy just as much."""
    item_id, _, _ = opened(conn)
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="canonical", target_id=prices.canonical_id, amount=150,
        checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).rung == "cartes"


def test_an_estimate_on_this_very_box_still_wins(conn, prices):
    """A human looking at *this* object is more specific than a sum of parts."""
    item_id, _, _ = opened(conn)
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.set_valuation(
        conn, scope="item", target_id=item_id, amount=300,
        source="vente_comparable", checked_on="2026-08-30", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("item", 300.0)


def test_an_opened_box_with_nothing_priced_falls_to_what_it_cost(conn, prices):
    """Not to the shop price: it is not that product any more.

    "Nobody has valued this" is the honest thing to say about a box somebody
    opened and never wrote down, and ``achat`` is how this module says it.
    """
    item_id, _, _ = opened(conn, prices=(None, None), vrac=None)
    collection.attach_item(conn, item_id, prices.canonical_id)
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("achat", 189.0)
    assert collection.RUNG_MEANING[value.rung] == "aucune"


def test_a_stale_card_price_is_unavailable_and_flagged(conn, prices):
    """The rule the other two rungs already follow, applied one level down."""
    item_id, _, _ = opened(conn, day="2026-01-15")
    collection.attach_item(conn, item_id, prices.canonical_id)
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("achat", 189.0)
    assert value.stale and value.stale_on == "2026-01-15"


def test_one_stale_card_does_not_retire_the_others(conn):
    """The oldest stale line is reported; the fresh ones still count.

    Doing this the cheap way — "the opening is as fresh as its oldest line" —
    would let one forgotten common retire a correct 240 € total.
    """
    item_id, ids, _ = opened(conn, prices=(180.0, None), vrac=None)
    collection.set_valuation(
        conn, scope="card", target_id=ids[1], amount=45,
        checked_on="2026-02-01", rates=RATES, now=NOW,
    )
    value = valued(conn, item_id)
    assert (value.rung, value.amount_eur) == ("cartes", 180.0)
    assert value.stale_on == "2026-02-01"


def test_a_sold_card_leaves_the_box_value(conn):
    """Its money is in the realised figure; both would be the chase twice."""
    item_id, ids, _ = opened(conn)
    assert valued(conn, item_id).amount_eur == 233.0
    collection.record_sale(
        conn, card_id=ids[0], sold_on="2026-08-28", gross=200, fees=10,
        rates=RATES, now=NOW,
    )
    assert valued(conn, item_id).amount_eur == 53.0


# --- selling a card ----------------------------------------------------------


def test_selling_a_card_marks_it_sold_in_the_same_breath(conn):
    item_id, ids, _ = opened(conn)
    sale_id = collection.record_sale(
        conn, card_id=ids[0], sold_on="2026-08-28", gross=200, fees=12,
        shipping_paid=5, channel="Cardmarket", rates=RATES, now=NOW,
    )
    carte = collection.card(conn, ids[0])
    assert carte["state"] == "vendue"
    assert carte["vente_id"] == sale_id
    assert carte["vendu_net_eur"] == 183.0


def test_a_card_sells_once(conn):
    item_id, ids, _ = opened(conn)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           rates=RATES, now=NOW)
    with pytest.raises(collection.CollectionError, match="déjà été vendu"):
        collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-29", gross=210,
                               rates=RATES, now=NOW)


@pytest.mark.parametrize("kwargs", [{}, {"item_id": 1, "card_id": 1}])
def test_a_sale_names_exactly_one_thing(conn, kwargs):
    an_order(conn)
    with pytest.raises(collection.CollectionError, match="un objet ou sur une carte"):
        collection.record_sale(conn, sold_on="2026-08-28", gross=1,
                               rates=RATES, now=NOW, **kwargs)


def test_undoing_a_card_sale_restores_the_state_it_was_sold_from(conn):
    item_id, ids, _ = opened(conn)
    collection.update_card(conn, ids[0], state="offerte")
    sale_id = collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28",
                                     gross=200, rates=RATES, now=NOW)
    collection.delete_sale(conn, sale_id)
    assert collection.card(conn, ids[0])["state"] == "offerte"


def test_a_sold_card_cannot_be_moved_back_out_of_vendue(conn):
    """The symmetric guard, one level down from the one phase B's review found."""
    item_id, ids, _ = opened(conn)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           rates=RATES, now=NOW)
    with pytest.raises(collection.CollectionError, match="porte une vente"):
        collection.update_card(conn, ids[0], state="gardée")
    with pytest.raises(collection.CollectionError, match="s'obtient en enregistrant"):
        collection.update_card(conn, ids[1], state="vendue")


def test_the_cost_of_a_sold_card_is_its_own_and_not_its_box(conn):
    """Plan §4.4 from the other end: the 189 € stays on the display.

    Netting the box's cost against the card's sale would spend it twice — once
    here and once in the box's own latent gain, which still carries it.
    """
    item_id, ids, _ = opened(conn, grading=25.0)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           fees=10, rates=RATES, now=NOW)
    vente = collection.sales(conn)[0]
    assert vente["cout_eur"] == 25.0        # the grading, not 189 €
    assert vente["gain_eur"] == 165.0
    assert vente["carte_de"] == item_id


def test_card_sales_and_object_sales_are_one_listing(conn):
    """The dashboard links to /collection/ventes as "le détail" of one figure."""
    item_id, ids, _ = opened(conn)
    other = an_order(conn, shipping=0,
                     lines=[{"label": "Autre display", "unit_price": 100.0}])
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           rates=RATES, now=NOW)
    collection.record_sale(conn, item_id=other.item_ids[0], sold_on="2026-08-27",
                           gross=120, rates=RATES, now=NOW)
    listed = collection.sales(conn)
    stats = collection.portfolio(conn, today=TODAY)
    assert len(listed) == stats.n_vendus == 2
    assert stats.n_cartes_vendues == 1
    assert stats.ventes_eur == round(sum(r["net_eur"] for r in listed), 2)
    assert stats.realisee_eur == round(sum(r["gain_eur"] for r in listed), 2)


# --- the money adds up -------------------------------------------------------


def test_grading_is_invested_while_held_and_netted_once_sold(conn):
    """Plan §4.9: a PSA submission is an investment, so it is money spent.

    And it is spent exactly once. While the card is held it sits in ``investi``;
    the day the card sells it leaves, and comes back as a subtraction inside
    that sale's own gain — the same journey a display's purchase price makes.
    """
    item_id, ids, _ = opened(conn, grading=25.0)
    before = collection.portfolio(conn, today=TODAY)
    assert before.gradation_eur == 25.0
    assert before.investi_eur == 214.0

    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           rates=RATES, now=NOW)
    after = collection.portfolio(conn, today=TODAY)
    assert after.gradation_eur == 0.0
    assert after.investi_eur == 189.0
    assert after.realisee_eur == 175.0


def test_an_openings_gain_is_its_two_halves_of_the_portfolio(conn, prices):
    """The identity that makes these two screens describe one collection.

    An opening's gain is what it returned less what it cost. The dashboard says
    the same thing in two pieces — a latent part on what is still held, a
    realised part on what was sold — and if the two ever drifted, one of the two
    screens would be lying with no way to tell which.
    """
    item_id, ids, _ = opened(conn, grading=25.0)
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           fees=10, rates=RATES, now=NOW)

    rapport = collection.opening(conn, item_id, today=TODAY)
    row = collection.item(conn, item_id, today=TODAY)
    latente = (collection.choose_value(row, TODAY).amount_eur or 0.0) - (
        float(row["unit_cost_eur"] or 0) + float(row["gradation_eur"])
    )
    realisee = sum(
        float(v["gain_eur"]) for v in collection.sales(conn) if v["carte_de"] == item_id
    )
    assert round(latente + realisee, 2) == rapport.gain_eur


def test_the_opening_report_never_blends_realised_and_estimated(conn):
    item_id, ids, _ = opened(conn, grading=25.0)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-28", gross=200,
                           fees=10, rates=RATES, now=NOW)
    rapport = collection.opening(conn, item_id, today=TODAY)
    assert rapport.achat_eur == 189.0
    assert rapport.gradation_eur == 25.0
    assert rapport.cout_eur == 214.0
    assert rapport.realise_eur == 190.0        # money that arrived
    assert rapport.estime_eur == 53.0          # a guess about what is left
    assert rapport.rendu_eur == 243.0
    assert rapport.gain_eur == 29.0
    assert (rapport.n_cartes, rapport.n_vrac, rapport.n_vendues) == (2, 190, 1)


def test_an_opening_with_nothing_typed_is_not_judged(conn):
    """/boutiques' sample-size rule, on the one screen that gives a verdict.

    A box opened and never written up returns 0 € and would read as the worst
    purchase ever made, dragging down a figure whose whole job is to answer
    "was it worth opening?".
    """
    muet, _, _ = opened(conn, prices=(None,), vrac=None)
    bon, _, _ = opened(conn, prices=(300.0,), vrac=None)
    rapport = collection.openings(conn, today=TODAY)
    assert len(rapport.lignes) == 2
    assert rapport.n_renseignees == 1
    assert rapport.n_rentables == 1
    assert {one.item_id: one.renseignee for one in rapport.lignes} == {
        muet: False, bon: True
    }


def test_a_box_emptied_and_sold_stays_on_the_openings_report(conn):
    """What its cards returned still answers "was it worth opening?"."""
    item_id, ids, _ = opened(conn)
    for card_id in ids:
        collection.record_sale(conn, card_id=card_id, sold_on="2026-08-28",
                               gross=100, rates=RATES, now=NOW)
    collection.record_sale(conn, item_id=item_id, sold_on="2026-08-29", gross=5,
                           rates=RATES, now=NOW)
    assert collection.item(conn, item_id, today=TODAY)["state"] == "vendu"
    lignes = collection.openings(conn, today=TODAY).lignes
    assert [one.item_id for one in lignes] == [item_id]
    # Both what the cards fetched and what the emptied box itself did.
    assert lignes[0].realise_eur == 205.0
    assert lignes[0].estime_eur == 0.0


# --- the guards around an opening --------------------------------------------


def test_a_box_with_cards_cannot_be_re_sealed(conn):
    item_id, _, _ = opened(conn)
    with pytest.raises(collection.CollectionError, match="cartes enregistrées"):
        collection.update_item(conn, item_id, state="scellé")
    # And the way out is the one the message names.
    for row in collection.cards(conn, item_id=item_id):
        prix = collection.valuations(conn, scope="card", target_id=row["id"])
        for estimation in prix:
            collection.delete_valuation(conn, estimation["id"])
        collection.delete_card(conn, row["id"])
    collection.update_item(conn, item_id, state="scellé")
    assert collection.item(conn, item_id, today=TODAY)["opened_on"] is None


def test_deleting_an_order_does_not_swallow_an_opening(conn):
    """The most laborious thing anybody types in here, protected like a sale."""
    item_id, _, _ = opened(conn)
    order_id = collection.item(conn, item_id, today=TODAY)["order_id"]
    with pytest.raises(collection.CollectionError, match="carte"):
        collection.delete_order(conn, order_id)


def test_a_card_that_was_sold_or_priced_is_not_deleted_by_accident(conn):
    item_id, ids, _ = opened(conn)
    with pytest.raises(collection.CollectionError, match="estimation"):
        collection.delete_card(conn, ids[0])
    collection.record_sale(conn, card_id=ids[1], sold_on="2026-08-28", gross=50,
                           rates=RATES, now=NOW)
    with pytest.raises(collection.CollectionError, match="vendue"):
        collection.delete_card(conn, ids[1])


def test_only_the_bulk_line_carries_a_count(conn):
    item_id, ids, bulk_id = opened(conn)
    with pytest.raises(collection.CollectionError, match="ligne de vrac"):
        collection.update_card(conn, ids[0], quantity=4)
    collection.update_card(conn, bulk_id, quantity=205)
    assert collection.card(conn, bulk_id)["quantity"] == 205


@pytest.mark.parametrize("value", [-1, -190])
def test_a_bulk_line_cannot_be_negative(conn, value):
    result = an_order(conn)
    with pytest.raises(collection.CollectionError, match="négatif"):
        collection.set_bulk(conn, result.item_ids[0], quantity=value, now=NOW)


def test_a_card_price_is_a_valuation_row_like_any_other(conn):
    """Plan §4.6: one freshness rule, one badge, one re-check queue.

    A price column on ``cards`` would have meant a second of each, and two
    freshness rules only ever drift apart.
    """
    item_id, ids, _ = opened(conn, prices=(180.0,), vrac=None)
    rows = collection.valuations(conn, scope="card", target_id=ids[0])
    assert len(rows) == 1
    assert rows[0]["amount_eur"] == 180.0
    assert rows[0]["item_id"] is None and rows[0]["canonical_id"] is None
    assert collection.card_value(collection.card(conn, ids[0]), TODAY).rung == "carte"


def test_a_card_valuation_needs_a_card_that_exists(conn):
    an_order(conn)
    with pytest.raises(collection.CollectionError, match="carte introuvable"):
        collection.set_valuation(conn, scope="card", target_id=999, amount=10,
                                 rates=RATES, now=NOW)


def test_the_first_card_dates_an_opening_a_human_left_undated(conn):
    """Moving the state by hand records no date; the first card is when we learn one."""
    result = an_order(conn)
    item_id = result.item_ids[0]
    collection.update_item(conn, item_id, state="ouvert")
    assert collection.item(conn, item_id, today=TODAY)["opened_on"] is None
    collection.add_card(conn, item_id, name="Dracaufeu ex", now=NOW)
    row = collection.item(conn, item_id, today=TODAY)
    assert row["opened_on"] == NOW.date().isoformat()


def test_a_box_sold_with_its_cards_still_carries_their_grading(conn):
    """Grading is spent exactly once — including in the case nobody plans for.

    A graded card left in the display that is then sold whole: its grading left
    ``investi`` with the box, so unless the box's own sale carries it, the money
    is spent zero times and the realised gain is overstated by it.
    """
    item_id, ids, _ = opened(conn, grading=25.0, prices=(None, None), vrac=None)
    collection.record_sale(conn, item_id=item_id, sold_on="2026-08-28", gross=250,
                           rates=RATES, now=NOW)
    vente = collection.sales(conn)[0]
    assert vente["cout_eur"] == 214.0        # 189 € of box + 25 € of grading
    assert vente["gain_eur"] == 36.0
    assert collection.portfolio(conn, today=TODAY).realisee_eur == 36.0


def test_a_card_sold_earlier_does_not_charge_its_grading_to_the_box_as_well(conn):
    """It already netted its own, one row down."""
    item_id, ids, _ = opened(conn, grading=25.0, prices=(None, None), vrac=None)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-27", gross=200,
                           rates=RATES, now=NOW)
    collection.record_sale(conn, item_id=item_id, sold_on="2026-08-28", gross=50,
                           rates=RATES, now=NOW)
    par_cible = {
        (row["item_id"], row["card_id"]): row["cout_eur"]
        for row in collection.sales(conn)
    }
    assert par_cible[(None, ids[0])] == 25.0
    assert par_cible[(item_id, None)] == 189.0
    stats = collection.portfolio(conn, today=TODAY)
    assert stats.realisee_eur == round(200 - 25 + 50 - 189, 2)


def test_a_box_sold_whole_reports_what_it_fetched_not_a_bare_cost(conn):
    """It went with whatever was still inside it, so its net is what it returned."""
    item_id, ids, _ = opened(conn, grading=25.0, prices=(180.0, None), vrac=None)
    collection.record_sale(conn, item_id=item_id, sold_on="2026-08-28", gross=250,
                           rates=RATES, now=NOW)
    rapport = collection.opening(conn, item_id, today=TODAY)
    assert rapport.cout_eur == 214.0
    assert rapport.realise_eur == 250.0
    # The 180 € estimate does not survive the box being sold: that card is gone.
    assert rapport.estime_eur == 0.0
    assert rapport.gain_eur == 36.0
    assert rapport.renseignee


@pytest.mark.parametrize("vendre_la_boite", [False, True])
def test_the_identity_holds_whether_the_box_is_held_or_sold(
    conn, prices, vendre_la_boite
):
    """An opening's gain is its two halves of the dashboard, in both states.

    This is the property that makes ``/collection/ouvertures`` and ``/collection``
    describe one collection rather than two. If it ever broke, one of the two
    would be lying with nothing on either screen to say which.
    """
    item_id, ids, _ = opened(conn, grading=25.0)
    collection.attach_item(conn, item_id, prices.canonical_id)
    collection.record_sale(conn, card_id=ids[0], sold_on="2026-08-27", gross=200,
                           fees=10, rates=RATES, now=NOW)
    if vendre_la_boite:
        collection.record_sale(conn, item_id=item_id, sold_on="2026-08-28", gross=40,
                               rates=RATES, now=NOW)

    rapport = collection.opening(conn, item_id, today=TODAY)
    row = collection.item(conn, item_id, today=TODAY)
    held = row["state"] in collection.HELD_STATES
    latente = 0.0
    if held:
        latente = (collection.choose_value(row, TODAY).amount_eur or 0.0) - (
            float(row["unit_cost_eur"] or 0) + float(row["gradation_eur"])
        )
    realisee = sum(
        float(v["gain_eur"])
        for v in collection.sales(conn)
        if v["carte_de"] == item_id or v["item_id"] == item_id
    )
    assert round(latente + realisee, 2) == rapport.gain_eur


# --- what the phase C review found -------------------------------------------


@pytest.mark.parametrize("status", ["annulé", "remboursé"])
def test_a_card_sale_also_blocks_a_dead_order_status(conn, status):
    """The guard joined only through ``items``, so a card sale slipped past it.

    Measured before the fix: an order could be marked ``annulé`` — asserting
    nothing was ever delivered — while 300 € of realised gain from a chase sold
    out of one of its displays sat on the dashboard. It also broke the property
    :func:`portfolio` leans on, which filters no sale by order status precisely
    because this refusal is supposed to make that state unreachable.
    """
    item_id, ids, _ = opened(conn, prices=(None, None), vrac=None)
    order_id = collection.item(conn, item_id, today=TODAY)["order_id"]
    for card_id in ids:
        collection.delete_card(conn, card_id)
    card_id = collection.add_card(conn, item_id, name="Dracaufeu ex", now=NOW)
    collection.record_sale(conn, card_id=card_id, sold_on="2026-08-28", gross=300,
                           rates=RATES, now=NOW)

    with pytest.raises(collection.CollectionError, match="vente"):
        collection.set_order_status(conn, order_id, status)

    stats = collection.portfolio(conn, today=TODAY)
    assert stats.realisee_eur == 300.0
    assert collection.orders(conn)[0]["status"] == "reçu"


@pytest.mark.parametrize("status", ["annulé", "remboursé"])
def test_an_opened_order_cannot_be_cancelled_either(conn, status):
    """"Never delivered" and "I opened it and wrote down what was inside"."""
    item_id, _, _ = opened(conn, prices=(None,), vrac=None)
    order_id = collection.item(conn, item_id, today=TODAY)["order_id"]
    with pytest.raises(collection.CollectionError, match="carte"):
        collection.set_order_status(conn, order_id, status)


def test_the_bulk_line_refuses_a_grade_in_this_modules_own_words(conn):
    """The schema already said so; a raw IntegrityError is a 500, not a refusal."""
    item_id, _, bulk_id = opened(conn, prices=(None,), vrac=None)
    for field, value in (("grade", "PSA 10"), ("grading_cost", 12.0)):
        with pytest.raises(collection.CollectionError, match="ligne de vrac"):
            collection.update_card(conn, bulk_id, **{field: value})
    # And the same fields are still writable on a real card.
    card_id = collection.add_card(conn, item_id, name="Dracaufeu ex", now=NOW)
    collection.update_card(conn, card_id, grade="PSA 10", grading_cost=25.0)
    assert collection.card(conn, card_id)["grade"] == "PSA 10"


def test_the_openings_totals_cover_the_same_lines_as_the_verdict(conn):
    """Summing every line contradicted the note printed right under it.

    Five displays opened, one written up: the headline read "945,00 € dépensés,
    240,00 € rendus, −705,00 €" above a sentence explaining that a box nobody
    has typed up must not be judged — and it got worse with every opening added.
    """
    juge = None
    for index in range(5):
        item_id, ids, _ = opened(conn, prices=(240.0 if index == 0 else None,),
                                 vrac=None)
        if index == 0:
            juge = item_id
    rapport = collection.openings(conn, today=TODAY)
    assert len(rapport.lignes) == 5
    assert rapport.n_renseignees == 1 and rapport.n_rentables == 1
    # The totals are the judgeable population, and the rest is named separately
    # rather than folded in or hidden.
    assert rapport.achat_eur == 189.0
    assert rapport.rendu_eur == 240.0
    assert rapport.gain_eur == 51.0
    assert rapport.n_en_attente == 4
    assert rapport.cout_en_attente_eur == 756.0
    assert juge in {one.item_id for one in rapport.lignes}


# --- editing an order (update_order / order_lines) ---------------------------


def _edit_lines(conn, order_id):
    """The submission that reproduces the stored order exactly.

    What the edit form posts back when nothing is touched: one line per lot,
    carrying its ``lot_key`` so :func:`update_order` resizes it in place.
    """
    return [
        collection.OrderLine(
            label=line["label"],
            unit_price=line["unit_price"],
            quantity=line["quantity"],
            canonical_id=line["canonical_id"],
            game=line["game"],
            set_code=line["set_code"],
            product_type=line["product_type"],
            language=line["language"],
            lot_key=line["lot_key"],
        )
        for line in collection.order_lines(conn, order_id)
    ]


def test_editing_shipping_reallocates_cost(conn):
    oid = an_order(conn).order_id
    collection.update_order(
        conn, oid, placed_on="2026-08-15", shop_label="Games Avenue",
        shipping=20.0, lines=_edit_lines(conn, oid), rates=RATES, now=NOW,
    )
    order = collection.order(conn, oid)
    assert order["items_total"] == 378.0
    assert order["total"] == 398.0
    items = collection.items(conn)
    assert round(sum(i["unit_cost"] for i in items), 2) == 398.0


def test_adding_a_line_adds_items(conn):
    oid = an_order(conn).order_id
    lines = _edit_lines(conn, oid)
    lines.append(collection.OrderLine(label="ETB ME05", unit_price=50.0, quantity=1))
    collection.update_order(
        conn, oid, placed_on="2026-08-15", shipping=8.90,
        lines=lines, rates=RATES, now=NOW,
    )
    assert len(collection.items(conn)) == 3
    order = collection.order(conn, oid)
    assert order["items_total"] == 428.0
    assert round(sum(i["unit_cost"] for i in collection.items(conn)), 2) == order["total"]


def test_reducing_a_free_line_removes_a_unit(conn):
    oid = an_order(conn).order_id
    lines = _edit_lines(conn, oid)
    lines[0] = lines[0]._replace(quantity=1)
    collection.update_order(
        conn, oid, placed_on="2026-08-15", shipping=8.90,
        lines=lines, rates=RATES, now=NOW,
    )
    assert len(collection.items(conn)) == 1
    order = collection.order(conn, oid)
    assert order["items_total"] == 189.0
    assert order["total"] == 197.90


def test_reducing_keeps_the_encumbered_unit(conn):
    result = an_order(conn)
    oid = result.order_id
    sold_item = result.item_ids[0]
    collection.record_sale(
        conn, item_id=sold_item, sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    lines = _edit_lines(conn, oid)
    lines[0] = lines[0]._replace(quantity=1)
    collection.update_order(
        conn, oid, placed_on="2026-08-15", shipping=8.90,
        lines=lines, rates=RATES, now=NOW,
    )
    items = collection.items(conn)
    assert len(items) == 1
    # Free-first: the sold unit is the one that had to stay.
    assert items[0]["id"] == sold_item


def test_cannot_delete_a_line_with_a_sold_unit(conn):
    result = an_order(conn)
    oid = result.order_id
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    # Omit the sold lot entirely, but keep the order non-empty with a new line.
    lines = [collection.OrderLine(label="Autre", unit_price=10.0, quantity=1)]
    with pytest.raises(collection.CollectionError, match="vendue"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", lines=lines, rates=RATES, now=NOW,
        )


def test_cannot_remove_an_opened_unit(conn):
    result = an_order(conn)
    oid = result.order_id
    collection.add_card(conn, result.item_ids[0], name="Chase", now=NOW)
    lines = [collection.OrderLine(label="Autre", unit_price=10.0, quantity=1)]
    with pytest.raises(collection.CollectionError, match="ouverte"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", lines=lines, rates=RATES, now=NOW,
        )


def test_cannot_shrink_below_valued_units(conn):
    result = an_order(conn)
    oid = result.order_id
    for item_id in result.item_ids:
        collection.set_valuation(
            conn, scope="item", target_id=item_id, amount=95,
            checked_on="2026-08-30", rates=RATES, now=NOW,
        )
    lines = _edit_lines(conn, oid)
    lines[0] = lines[0]._replace(quantity=1)
    with pytest.raises(collection.CollectionError, match="estimée"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", shipping=8.90,
            lines=lines, rates=RATES, now=NOW,
        )


def test_cannot_cancel_an_order_with_a_sale_via_update(conn):
    """The dead-status guard is the one :func:`set_order_status` uses."""
    result = an_order(conn)
    oid = result.order_id
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    with pytest.raises(collection.CollectionError, match="annulée"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", shipping=8.90, status="annulé",
            lines=_edit_lines(conn, oid), rates=RATES, now=NOW,
        )


def test_editing_to_chf_recomputes_eur(conn):
    oid = an_order(conn).order_id
    collection.update_order(
        conn, oid, placed_on="2026-08-15", shipping=8.90, currency="CHF",
        lines=_edit_lines(conn, oid), rates=RATES, now=NOW,
    )
    order = collection.order(conn, oid)
    assert order["currency"] == "CHF"
    assert order["total"] == 386.90
    # ``_eur`` stores a rounded cent, not the raw product: this is money, and a
    # third decimal on a total is a figure no bank statement can be checked against.
    assert order["total_eur"] == pytest.approx(round(386.90 * 1.06, 2))


def test_editing_to_an_unconvertible_currency_is_refused(conn):
    oid = an_order(conn).order_id
    with pytest.raises(collection.CollectionError, match="taux de change"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", shipping=8.90, currency="GBP",
            lines=_edit_lines(conn, oid), rates=RATES, now=NOW,
        )


def test_editing_to_no_lines_is_refused(conn):
    oid = an_order(conn).order_id
    with pytest.raises(collection.CollectionError, match="sans ligne"):
        collection.update_order(
            conn, oid, placed_on="2026-08-15", lines=[], rates=RATES, now=NOW,
        )


def test_a_refused_edit_changes_nothing(conn):
    result = an_order(conn)
    oid = result.order_id
    collection.add_card(conn, result.item_ids[0], name="Chase", now=NOW)
    before_items = [dict(i) for i in collection.items(conn)]
    before_order = dict(collection.order(conn, oid))
    lines = [collection.OrderLine(label="Autre", unit_price=999.0, quantity=1)]
    with pytest.raises(collection.CollectionError):
        collection.update_order(
            conn, oid, placed_on="2027-01-01", shop_label="X", shipping=99.0,
            lines=lines, rates=RATES, now=NOW,
        )
    assert [dict(i) for i in collection.items(conn)] == before_items
    assert dict(collection.order(conn, oid)) == before_order


def test_order_lines_reconstructs_prices_and_counts(conn):
    result = an_order(conn)
    oid = result.order_id
    collection.record_sale(
        conn, item_id=result.item_ids[0], sold_on="2026-08-28", gross=260,
        rates=RATES, now=NOW,
    )
    lines = collection.order_lines(conn, oid)
    assert len(lines) == 1
    line = lines[0]
    assert line["quantity"] == 2
    assert line["unit_price"] == 189.0
    assert line["n_sold"] == 1
    assert line["n_locked"] == 1


def test_order_lines_reconstructs_exactly_without_postage(conn):
    result = collection.record_order(
        conn, placed_on="2026-08-15", shipping=0, rates=RATES, now=NOW,
        lines=[{"label": "A", "unit_price": 24.99, "quantity": 3}],
    )
    line = collection.order_lines(conn, result.order_id)[0]
    assert line["unit_price"] == 24.99
    assert line["quantity"] == 3


def test_a_no_op_save_changes_nothing(conn):
    """Opening the form and pressing Enregistrer must be a true no-op.

    The prefilled prices are *reconstructed* from the allocated costs, so
    re-deriving the order from them used to move the stored total by a cent or
    two on any order carrying postage — a phantom "écart" and a moved cost basis
    for a save that changed nothing.
    """
    result = an_order(conn, shipping=8.90, total=None)
    order_id = result.order_id
    before = dict(collection.order(conn, order_id))
    couts_avant = [row["unit_cost"] for row in collection.items(conn)]

    for _ in range(6):
        collection.update_order(
            conn, order_id, placed_on="2026-08-15", shipping=8.90,
            lines=_edit_lines(conn, order_id), rates=RATES, now=NOW,
        )

    after = dict(collection.order(conn, order_id))
    for champ in ("items_total", "total", "total_eur"):
        assert after[champ] == before[champ], champ
    assert [row["unit_cost"] for row in collection.items(conn)] == couts_avant


@pytest.mark.parametrize("prix, port", [
    (116.19, 7.50), (101.70, 4.99), (24.99, 12.34), (189.00, 8.90),
])
def test_prices_survive_a_round_trip(conn, prix, port):
    """The reconstruction the form prefills must come back as it went in."""
    result = collection.record_order(
        conn, placed_on="2026-08-15", shipping=port, rates=RATES, now=NOW,
        lines=[{"label": "A", "unit_price": prix, "quantity": 3}],
    )
    before = collection.order(conn, result.order_id)["total"]
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=port,
        lines=_edit_lines(conn, result.order_id), rates=RATES, now=NOW,
    )
    assert collection.order(conn, result.order_id)["total"] == before


def test_correcting_only_the_postage_re_splits_exactly(conn):
    """The edit this screen exists for: the parts still sum to the whole."""
    result = an_order(conn, shipping=8.90)
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=20.00,
        lines=_edit_lines(conn, result.order_id), rates=RATES, now=NOW,
    )
    order = collection.order(conn, result.order_id)
    items = collection.items(conn)
    assert order["items_total"] == pytest.approx(378.00)
    assert order["total"] == pytest.approx(398.00)
    assert round(sum(row["unit_cost"] for row in items), 2) == pytest.approx(398.00)


def test_an_opened_unit_with_no_cards_yet_is_not_removed(conn):
    """The hole ``_has_cards`` alone left: opened, not yet written up.

    :func:`openings` counts exactly this as entry work outstanding, so deleting
    it as a side effect of resizing the order destroys the one thing the box was
    opened for — silently, which is what this module refuses everywhere else.
    """
    result = an_order(conn)
    for item_id in result.item_ids:
        collection.update_item(conn, item_id, state="ouvert", opened_on="2026-08-20")
    assert len(collection.openings(conn, today=NOW.date()).lignes) == 2
    lines = _edit_lines(conn, result.order_id)
    with pytest.raises(collection.CollectionError, match="ouverte"):
        collection.update_order(
            conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
            lines=[line._replace(quantity=1) for line in lines],
            rates=RATES, now=NOW,
        )
    assert len(collection.items(conn)) == 2
    assert len(collection.openings(conn, today=NOW.date()).lignes) == 2


def test_the_opened_unit_is_the_one_kept(conn):
    """Free-first, so a reduction that *can* be satisfied takes the untouched unit.

    The reviewer's own case: one of two displays opened, quantity dropped to 1.
    Nothing is refused — and what survives is the opened one.
    """
    result = an_order(conn)
    opened, free = result.item_ids
    collection.update_item(conn, opened, state="ouvert", opened_on="2026-08-20")
    lines = _edit_lines(conn, result.order_id)
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
        lines=[line._replace(quantity=1) for line in lines], rates=RATES, now=NOW,
    )
    assert [row["id"] for row in collection.items(conn)] == [opened]
    assert len(collection.openings(conn, today=NOW.date()).lignes) == 1


@pytest.mark.parametrize("champ, valeur", [
    ("storage", "classeur B"),
    ("note", "coin abîmé"),
    ("state", "offert"),
])
def test_a_unit_a_human_wrote_on_is_not_removed(conn, champ, valeur):
    """Anything typed onto the unit is a judgement the order form cannot undo."""
    result = an_order(conn)
    for item_id in result.item_ids:
        collection.update_item(conn, item_id, **{champ: valeur})
    lines = _edit_lines(conn, result.order_id)
    with pytest.raises(collection.CollectionError, match="annotée"):
        collection.update_order(
            conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
            lines=[line._replace(quantity=1) for line in lines],
            rates=RATES, now=NOW,
        )
    assert len(collection.items(conn)) == 2


def test_an_untouched_unit_is_still_free_to_remove(conn):
    """The other half: the widened guard must not freeze an ordinary order."""
    result = an_order(conn)
    lines = _edit_lines(conn, result.order_id)
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
        lines=[line._replace(quantity=1) for line in lines], rates=RATES, now=NOW,
    )
    assert len(collection.items(conn)) == 1


def test_two_lines_naming_one_lot_are_refused(conn):
    """Both would resize the same lot, and the parts would stop summing to the whole."""
    result = an_order(conn)
    line = _edit_lines(conn, result.order_id)[0]
    with pytest.raises(collection.CollectionError, match="même lot"):
        collection.update_order(
            conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
            lines=[line._replace(quantity=1), line._replace(quantity=3)],
            rates=RATES, now=NOW,
        )
    order = collection.order(conn, result.order_id)
    items = collection.items(conn)
    assert len(items) == 2
    assert round(sum(row["unit_cost"] for row in items), 2) == order["total"]


def test_a_per_unit_rename_survives_an_order_edit(conn):
    """``label`` is prefilled once per *lot*, so writing it back must be opt-in.

    A unit renamed on /objet would otherwise be silently reverted by a save that
    only corrected the postage.
    """
    result = an_order(conn)
    collection.update_item(conn, result.item_ids[0], label="Display ME05 FR (abîmé)")
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=12.00,
        lines=_edit_lines(conn, result.order_id), rates=RATES, now=NOW,
    )
    labels = sorted(row["label"] for row in collection.items(conn))
    assert labels == ["Display ME05 FR", "Display ME05 FR (abîmé)"]


def test_retyping_the_line_label_still_renames_every_unit(conn):
    """…and the opt-in fires when the human actually changed the field."""
    result = an_order(conn)
    collection.update_item(conn, result.item_ids[0], label="Display ME05 FR (abîmé)")
    lines = _edit_lines(conn, result.order_id)
    collection.update_order(
        conn, result.order_id, placed_on="2026-08-15", shipping=8.90,
        lines=[line._replace(label="Display ME05 JP") for line in lines],
        rates=RATES, now=NOW,
    )
    assert {row["label"] for row in collection.items(conn)} == {"Display ME05 JP"}

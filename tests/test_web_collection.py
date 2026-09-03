"""The collection screens — what only the web layer can get wrong.

The rules of money are ``tests/test_collection.py``'s subject and are tested
against :mod:`scraper.collection` directly. What is left for here is the seam:
that the authorisation gate covers every route, that a deployment which does not
mount the router answers 404 rather than 403, that a form posting parallel
arrays turns into the order the store would have been given by hand, and that
the numbers a template prints are the ones the ladder chose.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scraper import classify, collection as store, history
from web import auth, collection as screens
from web.app import create_app

NOW = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
PROJECT = Path(__file__).resolve().parent.parent


# --- fixture -----------------------------------------------------------------


def add_listing(conn, site, name, price, availability="in_stock"):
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
    columns = ", ".join(row)
    conn.execute(
        f"INSERT INTO products ({columns}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )
    product_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    history.map_canonical(conn, product_id, None)
    conn.execute(
        "INSERT INTO observations (product_id, observed_at, price_raw, "
        "price_amount, price_currency, price_eur, availability) "
        "VALUES (?, ?, ?, ?, 'EUR', ?, ?)",
        (product_id, NOW.isoformat(), f"{price} €", price, price, availability),
    )
    return product_id


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state" / "history.db"
    conn = history.connect(path)
    conn.execute("BEGIN IMMEDIATE")
    first = add_listing(conn, "gamesavenue", "Display ME05", 199.00, "in_stock")
    add_listing(conn, "shop-tcg", "Display ME05 bis", 195.90, "preorder")
    conn.execute("COMMIT")
    canonical_id = conn.execute(
        "SELECT canonical_id FROM products WHERE id = ?", (first,)
    ).fetchone()[0]
    conn.close()
    return SimpleNamespace(path=path, canonical_id=canonical_id, dir=tmp_path)


def build(db, **overrides):
    config = SimpleNamespace(
        HISTORY_DB_PATH=str(db.path),
        SETS_REGISTRY_PATH=PROJECT / "data" / "sets.json",
        PRODUCTS_REGISTRY_PATH=PROJECT / "data" / "products.json",
        WEB_ADMIN_ENABLED=True,
        FX_TTL_HOURS=12,
        FX_FALLBACK_RATES={"CHF": 1.06, "USD": 0.86},
    )
    for key, value in overrides.items():
        setattr(config, key, value)
    return TestClient(create_app(config, clock=lambda: NOW))


@pytest.fixture
def client(db):
    return build(db)


def commander(client, db, **overrides):
    """Post the order form the way a browser would, parallel arrays and all."""
    data = {
        "placed_on": "2026-08-15",
        "shop_label": "Games Avenue",
        "currency": "EUR",
        "status": "reçu",
        "shipping": "8,90",
        "fees": "0",
        "discount": "0",
        "total": "",
        "label": ["Display ME05 FR", "Sleeves", "", ""],
        "unit_price": ["189,00", "3,50", "", ""],
        "quantity": ["2", "1", "1", "1"],
        "line_canonical_id": [str(db.canonical_id), "", "", ""],
        "line_game": ["pokemon", "", "", ""],
        "line_set_code": ["ME05", "", "", ""],
        "line_product_type": ["display", "", "", ""],
        "line_language": ["fr", "", "", ""],
    }
    data.update(overrides)
    return client.post("/collection/commandes", data=data, follow_redirects=False)


def flat(text: str) -> str:
    """Page text with its line wrapping collapsed.

    A sentence a template wraps across two lines is one sentence to a reader and
    two to ``in``; asserting on the raw text asserts on where Jinja happened to
    break the line. Entities are decoded for the same reason: every apostrophe
    in French copy comes back as ``&#39;``, so an assertion written the way the
    sentence reads would be an assertion about the escaping.
    """
    return re.sub(r"\s+", " ", html.unescape(text))


def stored(client):
    """Open the app's own collection database and read it back."""
    return store.connect(
        client.app.state.collection_db_path, history_db=client.app.state.db_path
    )


# --- the seam ----------------------------------------------------------------


def collection_routes():
    found = []
    for route in screens.router.routes:
        for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
            path = (
                route.path.replace("{item_id}", "1")
                .replace("{order_id}", "1")
                .replace("{valuation_id}", "1")
                .replace("{card_id}", "1")
                .replace("{sale_id}", "1")
            )
            found.append((method, path))
    return found


def test_the_guard_gates_every_collection_route(client):
    """Refuse in one place and nothing under /collection answers.

    This is what proves the guard is on the *router*: a route carrying its own
    copy would not be reached by this single override. It is the same assertion
    ``tests/test_web_admin.py`` makes about /admin, and it has to be made again
    here because this is a second router — which is precisely the thing
    :mod:`web.admin`'s docstring warns is a second place to forget.
    """
    routes = collection_routes()
    assert len(routes) >= 10, routes

    def refuse():
        raise HTTPException(status_code=401, detail="non authentifié")

    client.app.dependency_overrides[auth.admin_guard] = refuse
    try:
        for method, path in routes:
            response = client.request(method, path, follow_redirects=False)
            assert response.status_code == 401, (method, path, response.status_code)
        assert client.get("/").status_code == 200
    finally:
        client.app.dependency_overrides.clear()

    assert client.get("/collection").status_code == 200


def test_a_host_that_does_not_mount_the_screens_answers_404(db):
    """404 and not 403: on such a host these pages do not exist.

    The same distinction ``/admin`` keeps, and it matters more here — a mirror
    host could not usefully hold a purchase record anyway, since the next
    refresh would destroy it.
    """
    client = build(db, WEB_ADMIN_ENABLED=False)
    for path in ("/collection", "/collection/objets", "/collection/commandes"):
        assert client.get(path).status_code == 404, path
    assert client.post("/collection/commandes", data={}).status_code == 404


def test_the_button_only_appears_where_the_screens_do(db):
    on = build(db)
    off = build(db, WEB_ADMIN_ENABLED=False)
    assert "Ajouter à ma collection" in on.get(f"/p/{db.canonical_id}").text
    assert "Ajouter à ma collection" not in off.get(f"/p/{db.canonical_id}").text


def test_the_collection_database_sits_beside_the_price_one(client, db):
    """They are joined in one statement; a pair from two directories is a bug."""
    assert client.app.state.collection_db_path == db.path.parent / "collection.db"


# --- the empty state ---------------------------------------------------------


def test_an_empty_collection_says_how_to_start(client):
    response = client.get("/collection")
    assert response.status_code == 200
    assert "Rien d'enregistré" in response.text
    assert "/collection/commandes/nouvelle" in response.text


def test_every_screen_answers_before_anything_is_recorded(client):
    for path in ("/collection", "/collection/objets", "/collection/commandes",
                 "/collection/commandes/nouvelle"):
        assert client.get(path).status_code == 200, path


# --- recording an order through the form -------------------------------------


def test_the_form_records_the_order_the_store_would_have_been_given(client, db):
    response = commander(client, db)
    assert response.status_code == 303
    assert response.headers["location"] == "/collection/commandes?message=enregistree"

    conn = stored(client)
    try:
        rows = conn.execute("SELECT * FROM orders").fetchall()
        assert len(rows) == 1
        assert rows[0]["shop_label"] == "Games Avenue"
        assert rows[0]["shipping"] == 8.90
        items = store.items(conn)
        # Two displays (quantity 2) plus one pack of sleeves.
        assert len(items) == 3
        assert round(sum(row["unit_cost"] for row in items), 2) == rows[0]["total"]
    finally:
        conn.close()


def test_a_french_decimal_comma_is_accepted(client, db):
    """The layout on this box types "189,00"; refusing it makes the form hostile."""
    commander(client, db)
    conn = stored(client)
    try:
        assert conn.execute("SELECT items_total FROM orders").fetchone()[0] == 381.50
    finally:
        conn.close()


@pytest.mark.parametrize(
    "typed, expected",
    [
        ("189,00", 189.0),           # the French keyboard on this box
        ("189.00", 189.0),           # a pasted anglophone figure
        ("189,00 €", 189.0),         # copied off a shop page, currency and all
        ("1\u202f189,00 €", 1189.0),  # …with a narrow no-break separator
        ("1\u00a0189,00", 1189.0),    # …and with the ordinary no-break one
        (" 189 ", 189.0),            # sloppy
    ],
)
def test_a_price_is_accepted_as_it_was_pasted(client, db, typed, expected):
    """Plan §4.7: the form has to take ``12,34 €`` as copied, or it goes unused.

    Which of the three no-break spaces a shop's CSS produced is not something
    anybody should have to notice, and noticing is what a rejected form makes
    them do.
    """
    response = commander(
        client, db, unit_price=[typed, "", "", ""], label=["Display", "", "", ""],
        quantity=["1", "1", "1", "1"], shipping="0",
    )
    assert response.status_code == 303, response.text[:400]
    conn = stored(client)
    try:
        assert conn.execute("SELECT items_total FROM orders").fetchone()[0] == expected
    finally:
        conn.close()


def test_blank_rows_of_the_form_are_not_lines(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        assert len(store.items(conn)) == 3
    finally:
        conn.close()


def test_a_form_with_nothing_filled_in_is_refused(client, db):
    response = commander(
        client, db,
        label=["", "", "", ""], unit_price=["", "", "", ""],
        line_canonical_id=["", "", "", ""],
    )
    assert response.status_code == 400
    assert "aucune ligne" in response.text
    conn = stored(client)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    finally:
        conn.close()


def test_an_unreadable_amount_is_refused_as_a_page_not_a_500(client, db):
    response = commander(client, db, unit_price=["beaucoup", "3,50", "", ""])
    assert response.status_code == 400
    assert "illisible" in response.text
    assert "Rien n'a été écrit" in response.text


def test_the_line_carries_its_canonical_link_into_the_item(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        display = [r for r in store.items(conn) if r["label"] == "Display ME05 FR"][0]
        assert display["cid"] == db.canonical_id
        assert display["set_code"] == "ME05"
        # …and the ladder can therefore reach the market floor for it.
        assert store.choose_value(display, NOW.date()).rung == "marche"
    finally:
        conn.close()


# --- the prefill -------------------------------------------------------------


def test_the_product_page_button_prefills_the_form(client, db):
    response = client.get(f"/collection/commandes/nouvelle?canonical_id={db.canonical_id}")
    assert response.status_code == 200
    assert "Pokémon ME05 display [FR]" in response.text
    # Today's cheapest orderable price, not the 199 € one shop is asking.
    assert "195.90" in response.text
    assert f'value="{db.canonical_id}"' in response.text


def test_the_prefill_of_an_unknown_product_is_just_an_empty_form(client):
    response = client.get("/collection/commandes/nouvelle?canonical_id=4242")
    assert response.status_code == 200
    assert "Pré-rempli" not in response.text


def test_the_shop_is_never_prefilled(client, db):
    """A group is a product 27 shops sell; which one it came from is unknowable."""
    response = client.get(
        f"/collection/commandes/nouvelle?canonical_id={db.canonical_id}"
    )
    field = re.search(r'<input[^>]*name="shop_label"[^>]*>', response.text)
    assert field is not None
    assert "value=" not in field.group(0)


# --- the dashboard -----------------------------------------------------------


def test_the_dashboard_prints_all_three_totals(client, db):
    commander(client, db)
    response = client.get("/collection")
    assert response.status_code == 200
    for heading in ("Investi", "Valeur estimée", "Coût de remplacement"):
        assert heading in response.text


def test_the_dashboard_says_what_the_value_is_made_of(client, db):
    """Plan §5's honesty rule: a total without its provenance is not produced."""
    commander(client, db)
    # Unescaped, because Jinja autoescaping turns every apostrophe in these
    # labels into ``&#39;`` — asserting on the raw text would be asserting on
    # the escaping rather than on the page.
    page = html.unescape(client.get("/collection").text)
    assert "De quoi cette valeur est faite" in page
    # The two rungs this fixture actually produces, and what each is an answer
    # to: the linked displays fall to the shop price, the sleeves to what they
    # cost. Printing which is which is the whole point of the section.
    assert "prix boutique" in page
    assert "ce que ça coûterait à racheter" in page
    assert "prix d'achat" in page
    assert "personne ne l'a estimé" in page


def test_the_dashboard_totals_are_the_ladders_own(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        stats = store.portfolio(conn, today=NOW.date())
    finally:
        conn.close()
    response = client.get("/collection")
    # The euro filter renders "395,30 €" with a non-breaking space.
    assert f"{stats.valeur_eur:.2f}".replace(".", ",") in response.text
    assert f"{stats.investi_eur:.2f}".replace(".", ",") in response.text


def test_an_unlinked_object_is_offered_as_work(client, db):
    commander(client, db)
    response = client.get("/collection")
    assert "non lié" in response.text
    assert "/collection/objets?lien=non" in response.text


# --- the inventory -----------------------------------------------------------


def test_the_inventory_lists_one_row_per_physical_unit(client, db):
    commander(client, db)
    response = client.get("/collection/objets")
    assert response.status_code == 200
    assert response.text.count("Display ME05 FR") == 2


@pytest.mark.parametrize(
    "query, expected",
    [("?lien=non", 1), ("?lien=oui", 2), ("?etat=scellé", 3), ("?extension=ME05", 2)],
)
def test_the_inventory_filters(client, db, query, expected):
    commander(client, db)
    response = client.get(f"/collection/objets{query}")
    assert response.status_code == 200
    assert f"{expected} objet" in response.text


def test_a_stale_estimate_is_badged_and_filterable(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
        store.set_valuation(
            conn, scope="item", target_id=item_id, amount=95,
            checked_on="2026-01-05", rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    assert "estimation périmée" in client.get("/collection/objets").text
    assert "1 objet" in client.get("/collection/objets?lien=perime").text


# --- one object --------------------------------------------------------------


def test_an_object_page_names_the_rung_it_was_valued_on(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    response = client.get(f"/collection/objet/{item_id}")
    assert response.status_code == 200
    assert "prix boutique" in response.text
    assert "coût de <em>rachat</em>" in response.text


def test_an_unknown_object_is_a_404(client):
    assert client.get("/collection/objet/999").status_code == 404


def test_editing_an_object_from_the_form(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/objet/{item_id}",
        data={"label": "Display ME05 FR", "state": "ouvert",
              "opened_on": "2026-08-20", "storage": "Étagère B", "note": ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        row = store.item(conn, item_id)
        assert row["state"] == "ouvert"
        assert row["opened_on"] == "2026-08-20"
        assert row["storage"] == "Étagère B"
    finally:
        conn.close()


# --- attaching ---------------------------------------------------------------


def test_the_attach_screen_searches_the_groups(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"] is None][0]["id"]
    finally:
        conn.close()
    response = client.get(f"/collection/objet/{item_id}/lier?q=ME05")
    assert response.status_code == 200
    assert "Pokémon ME05 display [FR]" in response.text


def test_the_attach_screen_swaps_a_fragment_for_htmx(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
    finally:
        conn.close()
    full = client.get(f"/collection/objet/{item_id}/lier")
    fragment = client.get(
        f"/collection/objet/{item_id}/lier", headers={"HX-Request": "true"}
    )
    assert "<html" in full.text
    assert "<html" not in fragment.text


def test_attaching_from_the_screen_links_and_snapshots(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"] is None][0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/objet/{item_id}/lier",
        data={"canonical_id": str(db.canonical_id)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        row = store.item(conn, item_id)
        assert row["cid"] == db.canonical_id
        assert row["set_code"] == "ME05"
    finally:
        conn.close()


def test_detaching_from_the_screen(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    client.post(
        f"/collection/objet/{item_id}/lier", data={"canonical_id": ""},
        follow_redirects=False,
    )
    conn = stored(client)
    try:
        assert store.item(conn, item_id)["canonical_id"] is None
    finally:
        conn.close()


def test_attaching_to_a_group_that_does_not_exist_is_refused(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/objet/{item_id}/lier", data={"canonical_id": "4242"}
    )
    assert response.status_code == 400
    assert "introuvable" in response.text


# --- valuations --------------------------------------------------------------


def test_the_scope_decides_which_id_the_estimate_lands_on(client, db):
    """The two ids are posted separately, and the select chooses.

    One "target_id" field whose meaning depended on the select beside it wrote
    an item valuation against a canonical id the moment the two disagreed —
    unrelated sequences, so the wrong one is a plausible number pointing at a
    different object and nothing downstream can tell.
    """
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    assert item_id != db.canonical_id

    client.post("/collection/estimation", data={
        "scope": "item", "item_id": str(item_id),
        "canonical_id": str(db.canonical_id), "amount": "95",
        "checked_on": "2026-08-30", "retour": f"/collection/objet/{item_id}",
    }, follow_redirects=False)
    client.post("/collection/estimation", data={
        "scope": "canonical", "item_id": str(item_id),
        "canonical_id": str(db.canonical_id), "amount": "150",
        "checked_on": "2026-08-30", "retour": f"/collection/objet/{item_id}",
    }, follow_redirects=False)

    conn = stored(client)
    try:
        by_item = store.valuations(conn, scope="item", target_id=item_id)
        by_group = store.valuations(
            conn, scope="canonical", target_id=db.canonical_id
        )
        assert [row["amount"] for row in by_item] == [95.0]
        assert [row["amount"] for row in by_group] == [150.0]
        # …and the ladder prefers the item's own.
        assert store.choose_value(store.item(conn, item_id), NOW.date()).rung == "item"
    finally:
        conn.close()


def test_an_estimate_shows_up_on_the_object_page(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    client.post("/collection/estimation", data={
        "scope": "item", "item_id": str(item_id), "canonical_id": "",
        "amount": "95,50", "source": "vente_comparable",
        "checked_on": "2026-08-30", "retour": f"/collection/objet/{item_id}",
    }, follow_redirects=False)
    response = client.get(f"/collection/objet/{item_id}")
    assert "estimation sur cet objet" in response.text
    assert "vente_comparable" in response.text


def test_deleting_an_estimate_from_the_screen(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
        valuation_id = store.set_valuation(
            conn, scope="item", target_id=item_id, amount=95,
            checked_on="2026-08-30", rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    response = client.post(
        f"/collection/estimation/{valuation_id}/supprimer",
        data={"retour": f"/collection/objet/{item_id}"}, follow_redirects=False,
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        assert store.valuations(conn, scope="item", target_id=item_id) == []
    finally:
        conn.close()


@pytest.mark.parametrize(
    "retour, expected",
    [
        # Anywhere that is not a path on this site collapses to the dashboard.
        ("//evil.test/x", "/collection?message=estimee"),
        # The WHATWG URL parser reads a backslash after the leading slash as a
        # second slash for http(s), so this resolves to http://evil.test/x in
        # Chrome, Firefox and Safari while sailing past a startswith("//") test.
        ("/\\evil.test/x", "/collection?message=estimee"),
        ("/\\\\evil.test", "/collection?message=estimee"),
        ("https://evil.test", "/collection?message=estimee"),
        ("javascript:alert(1)", "/collection?message=estimee"),
        # A CR or LF in a Location header is header injection, not a redirect.
        ("/collection\r\nX-Injected: 1", "/collection?message=estimee"),
        ("", "/collection?message=estimee"),
        # …and a real one is kept, query string and all.
        ("/collection/objets", "/collection/objets?message=estimee"),
        ("/collection/objets?lien=non", "/collection/objets?lien=non&message=estimee"),
    ],
)
def test_the_return_url_never_leaves_this_site(client, db, retour, expected):
    """A ``retour`` off a form is attacker-controlled; an open redirect is not on."""
    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post("/collection/estimation", data={
        "scope": "item", "item_id": str(item_id), "canonical_id": "",
        "amount": "10", "retour": retour,
    }, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == expected


# --- orders ------------------------------------------------------------------


def test_the_order_list_shows_the_reconciliation_gap(client, db):
    """Plan §3: store both figures and show the divergence rather than absorb it."""
    commander(client, db, total="400,00")
    response = client.get("/collection/commandes")
    assert response.status_code == 200
    assert "écart" in response.text


def test_a_well_entered_order_shows_no_gap(client, db):
    commander(client, db)
    assert "écart" not in client.get("/collection/commandes").text


def test_deleting_a_mistyped_order(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/commandes/{order_id}/supprimer", follow_redirects=False
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        assert store.orders(conn) == []
        assert store.items(conn) == []
    finally:
        conn.close()


def test_an_order_carrying_an_estimate_is_not_deleted_from_the_screen(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
        store.set_valuation(
            conn, scope="item", target_id=store.items(conn)[0]["id"], amount=95,
            checked_on="2026-08-30", rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    response = client.post(f"/collection/commandes/{order_id}/supprimer")
    assert response.status_code == 400
    assert "estimation" in response.text


# --- editing an order --------------------------------------------------------


def order_id_of(client):
    conn = stored(client)
    try:
        return store.orders(conn)[0]["id"]
    finally:
        conn.close()


def editer(client, order_id, lignes=None, **overrides):
    """Post the edit form the way the prefilled page would submit it.

    Built from :func:`scraper.collection.order_lines` so the payload carries the
    real ``lot_key`` per line, exactly as ``modifier.html`` renders it — a test
    that minted its own keys would be testing the minting.
    """
    if lignes is None:
        conn = stored(client)
        try:
            lignes = store.order_lines(conn, order_id)
        finally:
            conn.close()
    data = {
        "placed_on": "2026-08-15",
        "shop_label": "Games Avenue",
        "currency": "EUR",
        "status": "reçu",
        "shipping": "8,90",
        "fees": "0",
        "discount": "0",
        "total": "",
        "label": [ligne["label"] for ligne in lignes],
        "unit_price": [f"{ligne['unit_price']:.2f}" for ligne in lignes],
        "quantity": [str(ligne["quantity"]) for ligne in lignes],
        "lot_key": [ligne["lot_key"] for ligne in lignes],
        "line_canonical_id": [str(ligne["canonical_id"] or "") for ligne in lignes],
        "line_game": [ligne["game"] or "" for ligne in lignes],
        "line_set_code": [ligne["set_code"] or "" for ligne in lignes],
        "line_product_type": [ligne["product_type"] or "" for ligne in lignes],
        "line_language": [ligne["language"] or "" for ligne in lignes],
    }
    data.update(overrides)
    return client.post(
        f"/collection/commandes/{order_id}", data=data, follow_redirects=False
    )


def test_the_order_list_offers_an_edit_link(client, db):
    commander(client, db)
    order_id = order_id_of(client)
    assert f"/collection/commandes/{order_id}/modifier" in client.get(
        "/collection/commandes"
    ).text


def test_the_edit_form_is_prefilled_from_the_order(client, db):
    commander(client, db)
    order_id = order_id_of(client)
    response = client.get(f"/collection/commandes/{order_id}/modifier")
    assert response.status_code == 200
    page = response.text
    assert 'value="Games Avenue"' in page
    assert 'value="2026-08-15"' in page
    assert 'value="Display ME05 FR"' in page
    assert 'value="189.00"' in page
    assert 'value="8.90"' in page
    # One row per lot, carrying the key that says which lot it resizes.
    conn = stored(client)
    try:
        lot_keys = [ligne["lot_key"] for ligne in store.order_lines(conn, order_id)]
    finally:
        conn.close()
    assert len(lot_keys) == 2
    for key in lot_keys:
        assert f'value="{key}"' in page


def test_editing_an_order_round_trips(client, db):
    """The correction lands, and the parts still sum to the whole exactly."""
    commander(client, db)
    order_id = order_id_of(client)
    response = editer(client, order_id, shipping="12,00", shop_label="Games Avenue SA")
    assert response.status_code == 303
    assert response.headers["location"] == "/collection/commandes?message=modifiee"

    conn = stored(client)
    try:
        order = store.order(conn, order_id)
        items = [row for row in store.items(conn) if row["order_id"] == order_id]
    finally:
        conn.close()
    assert order["shop_label"] == "Games Avenue SA"
    assert order["shipping"] == pytest.approx(12.00)
    # 189 × 2 + 3.50 + 12.00 of postage, and the allocation is exact.
    assert order["total"] == pytest.approx(393.50)
    assert round(sum(row["unit_cost"] for row in items), 2) == pytest.approx(393.50)


def test_correcting_the_postage_does_not_open_a_gap(client, db):
    """A total nobody typed must not become one by being prefilled.

    ``orders.total`` is NOT NULL, so an untyped total is stored as the computed
    one; prefilling it regardless would re-allocate a corrected postage onto the
    old total and open the very "écart" the correction closes.
    """
    commander(client, db)
    order_id = order_id_of(client)
    assert "écart" not in client.get("/collection/commandes").text
    assert editer(client, order_id, shipping="12,00").status_code == 303
    assert "écart" not in client.get("/collection/commandes").text


def test_a_total_that_diverges_is_kept_in_the_form(client, db):
    """The other half of that rule: a real bank figure survives the edit."""
    commander(client, db, total="400,00")
    order_id = order_id_of(client)
    assert 'value="400.00"' in client.get(
        f"/collection/commandes/{order_id}/modifier"
    ).text
    assert "écart" in client.get("/collection/commandes").text


def test_adding_a_line_from_the_form(client, db):
    """A filled spare row carries an empty ``lot_key`` and mints a new lot."""
    commander(client, db)
    order_id = order_id_of(client)
    conn = stored(client)
    try:
        lignes = store.order_lines(conn, order_id)
    finally:
        conn.close()
    response = editer(
        client,
        order_id,
        lignes,
        label=[ligne["label"] for ligne in lignes] + ["Classeur"],
        unit_price=[f"{ligne['unit_price']:.2f}" for ligne in lignes] + ["24.00"],
        quantity=[str(ligne["quantity"]) for ligne in lignes] + ["1"],
        lot_key=[ligne["lot_key"] for ligne in lignes] + [""],
        line_canonical_id=[str(li["canonical_id"] or "") for li in lignes] + [""],
        line_game=[li["game"] or "" for li in lignes] + [""],
        line_set_code=[li["set_code"] or "" for li in lignes] + [""],
        line_product_type=[li["product_type"] or "" for li in lignes] + [""],
        line_language=[li["language"] or "" for li in lignes] + [""],
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        items = [row for row in store.items(conn) if row["order_id"] == order_id]
    finally:
        conn.close()
    assert len(items) == 4
    assert "Classeur" in [row["label"] for row in items]


def test_the_edit_form_warns_when_a_unit_is_sold(client, db):
    """The re-cost reaches a sold unit's cost basis, so the realised gain moves."""
    commander(client, db)
    order_id = order_id_of(client)
    page = flat(client.get(f"/collection/commandes/{order_id}/modifier").text)
    assert "la plus-value réalisée bougera" not in page

    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
        store.record_sale(
            conn, item_id=item_id, sold_on="2026-08-28", gross=260,
            rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    page = flat(client.get(f"/collection/commandes/{order_id}/modifier").text)
    assert "la plus-value réalisée bougera" in page
    # …and the line says how far its quantity may be reduced.
    assert "quantité minimale 1" in page


def test_a_refused_edit_comes_back_as_an_error(client, db):
    """A refusal is the store's, rendered as the site's own 400 — not a 500."""
    commander(client, db)
    order_id = order_id_of(client)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
        store.record_sale(
            conn, item_id=item_id, sold_on="2026-08-28", gross=260,
            rates={"EUR": 1.0}, now=NOW,
        )
        lignes = store.order_lines(conn, order_id)
    finally:
        conn.close()
    # Drop the line the sold unit belongs to: emptying a row is how the form
    # removes a line, and a line carrying a sale is exactly what must not go.
    libres = [ligne for ligne in lignes if not ligne["n_locked"]]
    response = editer(client, order_id, libres)
    assert response.status_code == 400
    assert "vendue" in flat(response.text)
    # …and nothing moved: the whole reconcile is one transaction.
    conn = stored(client)
    try:
        assert len([r for r in store.items(conn) if r["order_id"] == order_id]) == 3
    finally:
        conn.close()


def test_the_warning_is_about_a_sale_and_not_any_encumbrance(client, db):
    """It claims the realised gain will move, so it must key on a sale.

    A hand valuation locks the unit against removal — that is ``n_locked``'s
    job, and the per-line note says so — but no money came in, so the banner
    would be making a claim the page cannot support.
    """
    commander(client, db)
    order_id = order_id_of(client)
    conn = stored(client)
    try:
        store.set_valuation(
            conn, scope="item", target_id=store.items(conn)[0]["id"], amount=95,
            checked_on="2026-08-30", rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    page = flat(client.get(f"/collection/commandes/{order_id}/modifier").text)
    assert "la plus-value réalisée bougera" not in page
    # …and the line still says the unit cannot be removed.
    assert "quantité minimale 1" in page


def test_a_refused_edit_keeps_what_was_typed(client, db):
    """The form comes back carrying the submission, not a bare refusal page.

    It arrives prefilled with a whole order, so losing four good corrections to
    one bad fifth means reading them off the list and retyping them.
    """
    commander(client, db)
    order_id = order_id_of(client)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
        store.record_sale(
            conn, item_id=item_id, sold_on="2026-08-28", gross=260,
            rates={"EUR": 1.0}, now=NOW,
        )
        lignes = store.order_lines(conn, order_id)
    finally:
        conn.close()
    response = editer(
        client,
        order_id,
        [ligne for ligne in lignes if not ligne["n_locked"]],
        shop_label="Games Avenue SA",
        note="payé en deux fois",
    )
    assert response.status_code == 400
    page = response.text
    assert "vendue" in flat(page)
    # The corrections that were fine are still in the fields.
    assert 'value="Games Avenue SA"' in page
    assert 'value="payé en deux fois"' in page
    # …and the form still posts back to the same order.
    assert f'action="/collection/commandes/{order_id}"' in page


def test_an_unreadable_amount_comes_back_to_the_form(client, db):
    """A price that will not parse is a refusal like any other, not a 500."""
    commander(client, db)
    order_id = order_id_of(client)
    conn = stored(client)
    try:
        lignes = store.order_lines(conn, order_id)
    finally:
        conn.close()
    response = editer(
        client, order_id, lignes,
        unit_price=["beaucoup"] + [f"{li['unit_price']:.2f}" for li in lignes[1:]],
    )
    assert response.status_code == 400
    # The unparseable string is echoed back rather than crashing the template.
    assert 'value="beaucoup"' in response.text


def test_editing_an_order_that_is_gone(client, db):
    assert client.get("/collection/commandes/4242/modifier").status_code == 404


def test_the_dashboard_says_what_it_left_out(client, db):
    """An object that has left the collection is in no total, and the page says so."""
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    assert "n'est pas détenu" not in flat(client.get("/collection").text)

    response = client.post(f"/collection/objet/{item_id}", data={
        "label": "Display ME05 FR", "state": "perdu", "opened_on": "",
        "storage": "", "note": "",
    }, follow_redirects=False)
    assert response.status_code == 303

    assert "1 objet n'est pas détenu" in flat(client.get("/collection").text)
    conn = stored(client)
    try:
        stats = store.portfolio(conn, today=NOW.date())
    finally:
        conn.close()
    assert stats.n_sortis == 1
    # …and it is still in the inventory, where it belongs.
    assert "Display ME05 FR" in client.get("/collection/objets").text


def test_a_market_floor_from_listings_nobody_has_served_is_badged(client, db):
    """A discontinued product must not sit in the total with nothing to say so.

    Same 48h window the product pages badge "périmée" with, from the same
    ``is_stale`` global — one constant for the whole site.
    """
    commander(client, db)
    assert "annonces périmées" not in client.get("/collection/objets").text

    stale = (NOW - timedelta(days=9)).isoformat()
    conn = history.connect(db.path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE products SET last_seen_at = ?", (stale,))
        conn.execute("COMMIT")
    finally:
        conn.close()

    assert "annonces périmées" in client.get("/collection/objets").text
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
    finally:
        conn.close()
    assert "vues pour la dernière fois" in client.get(
        f"/collection/objet/{item_id}"
    ).text


def test_the_expired_estimate_date_is_the_expired_one(client, db):
    """The page must not print the winning figure's date as the expired one."""
    commander(client, db)
    conn = stored(client)
    try:
        item_id = [r for r in store.items(conn) if r["cid"]][0]["id"]
        store.set_valuation(
            conn, scope="item", target_id=item_id, amount=95,
            checked_on="2026-01-15", rates={"EUR": 1.0}, now=NOW,
        )
        store.set_valuation(
            conn, scope="canonical", target_id=db.canonical_id, amount=150,
            checked_on="2026-08-30", rates={"EUR": 1.0}, now=NOW,
        )
    finally:
        conn.close()
    page = client.get(f"/collection/objet/{item_id}").text
    assert "Relevée le 30/08/2026" in page
    assert "estimation saisie du 15/01/2026" in page


# --- the prices stay untouched ------------------------------------------------


def test_no_collection_write_can_reach_the_price_database(client, db):
    """The whole point of the read-only attach, asserted end to end."""
    before = history.connect(db.path)
    try:
        counts = (
            before.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            before.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
            before.execute("SELECT COUNT(*) FROM canonical_products").fetchone()[0],
        )
    finally:
        before.close()

    commander(client, db)
    conn = stored(client)
    try:
        item_id = store.items(conn)[0]["id"]
    finally:
        conn.close()
    client.post(f"/collection/objet/{item_id}/lier",
                data={"canonical_id": str(db.canonical_id)}, follow_redirects=False)
    client.post("/collection/estimation", data={
        "scope": "canonical", "item_id": "", "canonical_id": str(db.canonical_id),
        "amount": "150", "checked_on": "2026-08-30",
    }, follow_redirects=False)

    after = history.connect(db.path)
    try:
        assert counts == (
            after.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            after.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
            after.execute("SELECT COUNT(*) FROM canonical_products").fetchone()[0],
        )
        # And no override or lock was written either.
        assert after.execute(
            "SELECT COUNT(*) FROM products WHERE canonical_locked = 1"
        ).fetchone()[0] == 0
    finally:
        after.close()


def test_the_rates_never_reach_the_network(client, db, monkeypatch):
    """A form POST must not make an HTTPS call. The conftest guard proves it."""
    commander(client, db, currency="CHF")
    conn = stored(client)
    try:
        row = conn.execute("SELECT currency, total_eur, total FROM orders").fetchone()
        assert row["currency"] == "CHF"
        # No cache and no network ⇒ config.FX_FALLBACK_RATES, 1 CHF = 1,06 €.
        assert row["total_eur"] == pytest.approx(row["total"] * 1.06, abs=0.01)
    finally:
        conn.close()


# --- phase B: selling, and the state of an order -----------------------------


def sell(client, item_id, **overrides):
    data = {
        "sold_on": "2026-08-28", "gross": "260,00", "fees": "12",
        "shipping_paid": "6", "channel": "vinted", "currency": "EUR", "note": "",
    }
    data.update(overrides)
    return client.post(
        f"/collection/objet/{item_id}/vente", data=data, follow_redirects=False
    )


def an_item(client, *, linked=True):
    conn = stored(client)
    try:
        rows = [r for r in store.items(conn) if bool(r["cid"]) is linked]
        return rows[0]["id"]
    finally:
        conn.close()


def test_the_sale_form_records_and_marks_sold(client, db):
    commander(client, db)
    item_id = an_item(client)
    assert sell(client, item_id).status_code == 303

    conn = stored(client)
    try:
        row = store.item(conn, item_id)
        assert row["state"] == "vendu"
        assert row["vendu_net_eur"] == 242.0
    finally:
        conn.close()


def test_the_object_page_shows_the_sale_instead_of_the_form(client, db):
    commander(client, db)
    item_id = an_item(client)
    before = client.get(f"/collection/objet/{item_id}").text
    assert "Enregistrer la vente" in before

    sell(client, item_id)
    after = flat(client.get(f"/collection/objet/{item_id}").text)
    assert "Enregistrer la vente" not in after
    assert "242,00" in after
    assert "Annuler cette vente" in after


def test_selling_is_the_only_way_to_reach_vendu_from_the_edit_form(client, db):
    """The state is a consequence of a sale, never a thing to pick from a list.

    Setting it by hand would take the object out of every total with no record
    of what it brought in — which is the hole phase B exists to close.
    """
    commander(client, db)
    item_id = an_item(client)
    page = client.get(f"/collection/objet/{item_id}").text
    assert '<option value="vendu"' not in page
    # …and once it is sold the option is there, so the form still round-trips.
    sell(client, item_id)
    assert '<option value="vendu"' in client.get(f"/collection/objet/{item_id}").text


def test_an_unreadable_sale_amount_is_refused_as_a_page(client, db):
    commander(client, db)
    item_id = an_item(client)
    response = sell(client, item_id, gross="beaucoup")
    assert response.status_code == 400
    assert "illisible" in response.text
    conn = stored(client)
    try:
        assert store.sales(conn) == []
    finally:
        conn.close()


def test_selling_the_same_object_twice_is_refused(client, db):
    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id)
    response = sell(client, item_id, gross="300")
    assert response.status_code == 400
    assert "déjà" in flat(response.text)


def test_the_sales_page_lists_what_each_one_returned(client, db):
    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id)
    page = flat(client.get("/collection/ventes").text)
    assert "242,00" in page      # net
    assert "vinted" in page
    assert "+48,59" in page                      # 242,00 net − 193,41 of cost


def test_the_sales_page_is_empty_before_anything_sells(client, db):
    commander(client, db)
    assert "Rien de vendu" in client.get("/collection/ventes").text


def test_undoing_a_sale_from_the_screen(client, db):
    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id)
    conn = stored(client)
    try:
        sale_id = store.sale(conn, item_id)["id"]
    finally:
        conn.close()

    response = client.post(
        f"/collection/vente/{sale_id}/supprimer",
        data={"retour": f"/collection/objet/{item_id}"}, follow_redirects=False,
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        assert store.item(conn, item_id)["state"] == "scellé"
        assert store.sales(conn) == []
    finally:
        conn.close()


def test_the_dashboard_keeps_realised_and_latent_apart(client, db):
    commander(client, db)
    sell(client, an_item(client))
    page = flat(client.get("/collection").text)
    assert "Plus-value réalisée" in page
    # The latent one is emphasised in the middle of a sentence, so the words are
    # separated by a tag rather than by a space; assert on the part that is text.
    assert "latente</strong>" in page
    assert "à ne pas additionner" in page
    assert "/collection/ventes" in client.get("/collection").text


def test_the_dashboard_shows_the_three_money_questions(client, db):
    commander(client, db)
    page = flat(client.get("/collection").text)
    for heading in ("Engagé", "Attendu", "Dépensé"):
        assert heading in page
    assert "se recoupent volontairement" in page


def test_the_order_state_can_be_changed_from_the_screen(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/commandes/{order_id}/etat", data={"status": "commandé"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    conn = stored(client)
    try:
        assert store.orders(conn)[0]["status"] == "commandé"
        assert store.portfolio(conn, today=NOW.date()).engage_eur > 0
    finally:
        conn.close()


def test_an_unknown_order_state_is_refused(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/commandes/{order_id}/etat", data={"status": "en route"}
    )
    assert response.status_code == 400


def test_cancelling_an_order_from_the_screen_empties_the_totals(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    client.post(f"/collection/commandes/{order_id}/etat", data={"status": "annulé"},
                follow_redirects=False)

    conn = stored(client)
    try:
        stats = store.portfolio(conn, today=NOW.date())
    finally:
        conn.close()
    assert stats.n_objets == 0
    assert stats.investi_eur == 0.0
    assert stats.depense_eur == 0.0
    # …and the order is still in the history, badged.
    assert "hors totaux" in client.get("/collection/commandes").text


@pytest.mark.parametrize(
    "status, shown", [("commandé", "engage"), ("payé", "attendu"), ("reçu", "depense")]
)
def test_the_order_filters_are_the_three_questions(client, db, status, shown):
    commander(client, db)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    client.post(f"/collection/commandes/{order_id}/etat", data={"status": status},
                follow_redirects=False)

    assert "1 commande" in flat(client.get(f"/collection/commandes?etat={shown}").text)
    for other in ("engage", "attendu", "depense"):
        page = flat(client.get(f"/collection/commandes?etat={other}").text)
        if other != shown and not (status == "payé" and other == "depense"):
            assert "0 commande" in page, (status, other)


def test_an_unknown_order_filter_shows_everything(client, db):
    commander(client, db)
    assert "1 commande" in flat(client.get("/collection/commandes?etat=zzz").text)


def test_no_phase_b_write_reaches_the_price_database(client, db):
    before = history.connect(db.path)
    try:
        counts = (
            before.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            before.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
        )
    finally:
        before.close()

    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id)
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    client.post(f"/collection/commandes/{order_id}/etat", data={"status": "annulé"},
                follow_redirects=False)

    after = history.connect(db.path)
    try:
        assert counts == (
            after.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            after.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
        )
    finally:
        after.close()


def test_a_sold_object_cannot_be_un_sold_from_the_edit_form(client, db):
    """Otherwise one unit sits in the held totals and the realised ones at once."""
    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id)
    response = client.post(f"/collection/objet/{item_id}", data={
        "label": "Display ME05 FR", "state": "scellé", "opened_on": "",
        "storage": "", "note": "",
    })
    assert response.status_code == 400
    assert "porte une vente" in flat(response.text)
    conn = stored(client)
    try:
        assert store.item(conn, item_id)["state"] == "vendu"
    finally:
        conn.close()


def test_cancelling_an_order_with_a_sale_is_refused_by_the_screen(client, db):
    commander(client, db)
    sell(client, an_item(client))
    conn = stored(client)
    try:
        order_id = store.orders(conn)[0]["id"]
    finally:
        conn.close()
    response = client.post(
        f"/collection/commandes/{order_id}/etat", data={"status": "annulé"}
    )
    assert response.status_code == 400
    assert "vendu" in flat(response.text)
    conn = stored(client)
    try:
        stats = store.portfolio(conn, today=NOW.date())
        assert stats.n_vendus == 1
        assert stats.realisee_eur != 0
    finally:
        conn.close()


def test_the_dashboard_and_the_sales_page_report_the_same_money(client, db):
    """The dashboard links to /collection/ventes as "le détail" — one population."""
    commander(client, db)
    sell(client, an_item(client))
    conn = stored(client)
    try:
        stats = store.portfolio(conn, today=NOW.date())
    finally:
        conn.close()
    ventes = flat(client.get("/collection/ventes").text)
    tableau = flat(client.get("/collection").text)
    figure = f"{stats.realisee_eur:.2f}".replace(".", ",")
    assert figure in ventes
    assert figure in tableau


def test_an_empty_filter_does_not_claim_there_are_no_orders(client, db):
    """Reachable in one click from the dashboard's "voir →" links."""
    commander(client, db)
    page = flat(client.get("/collection/commandes?etat=engage").text)
    assert "Aucune commande enregistrée" not in page
    assert "Aucune commande dans cette catégorie" in page
    assert "voir les 1" in page


def test_with_nothing_at_all_the_page_says_so(client):
    assert "Aucune commande enregistrée" in client.get("/collection/commandes").text


def test_a_foreign_currency_sale_names_its_currency(client, db):
    commander(client, db)
    item_id = an_item(client)
    sell(client, item_id, gross="100", fees="0", shipping_paid="0", currency="CHF")
    page = flat(client.get(f"/collection/objet/{item_id}").text)
    # 100 CHF at the fallback rate is 106 €, so the net reads larger than the
    # gross; the page has to say why rather than leave it looking like a bug.
    assert "en CHF" in page
    assert "106,00" in page

# --- phase C: what came out of the box ---------------------------------------


def ouvrir(client, item_id, **overrides):
    """Add one notable card the way the form posts it."""
    data = {
        "name": "Dracaufeu ex", "set_code": "ME05", "number": "234/191",
        "language": "fr", "variant": "alt art", "grade": "", "grading_cost": "0",
        "cardmarket_url": "", "note": "", "opened_on": "2026-08-20",
    }
    data.update(overrides)
    return client.post(
        f"/collection/objet/{item_id}/carte", data=data, follow_redirects=False
    )


def estimer_carte(client, card_id, amount, *, checked_on="2026-08-25"):
    """The card price goes through the same form the boxes use, with scope=card."""
    return client.post("/collection/estimation", data={
        "scope": "card", "card_id": str(card_id), "amount": amount,
        "currency": "EUR", "source": "cardmarket", "checked_on": checked_on,
        "retour": "/collection",
    }, follow_redirects=False)


def card_ids(client, item_id):
    conn = stored(client)
    try:
        return [row["id"] for row in store.cards(conn, item_id=item_id)]
    finally:
        conn.close()


def test_the_opening_form_records_a_card_and_opens_the_box(client, db):
    commander(client, db)
    item_id = an_item(client)
    assert ouvrir(client, item_id).status_code == 303
    conn = stored(client)
    try:
        row = store.item(conn, item_id, today=NOW.date())
        assert row["state"] == "ouvert"
        assert row["opened_on"] == "2026-08-20"
        carte = store.cards(conn, item_id=item_id)[0]
        assert carte["name"] == "Dracaufeu ex"
        assert carte["number"] == "234/191"
        assert carte["variant"] == "alt art"
        assert carte["is_bulk"] == 0 and carte["quantity"] == 1
    finally:
        conn.close()


def test_the_bulk_form_corrects_the_line_rather_than_adding_one(client, db):
    """A double-submitted form must not produce two remainders."""
    commander(client, db)
    item_id = an_item(client)
    for count in ("190", "190", "205"):
        response = client.post(
            f"/collection/objet/{item_id}/vrac",
            data={"quantity": count, "note": "communes", "opened_on": ""},
            follow_redirects=False,
        )
        assert response.status_code == 303
    conn = stored(client)
    try:
        vrac = [r for r in store.cards(conn, item_id=item_id) if r["is_bulk"]]
        assert len(vrac) == 1
        assert vrac[0]["quantity"] == 205
    finally:
        conn.close()


def test_the_opening_page_prints_the_two_halves_of_what_came_back(client, db):
    """Never one number: money that arrived and a guess about what is left."""
    commander(client, db)
    item_id = an_item(client)
    ouvrir(client, item_id, name="Dracaufeu ex", grading_cost="25,00")
    ouvrir(client, item_id, name="Pikachu ex", grading_cost="0", opened_on="")
    client.post(f"/collection/objet/{item_id}/vrac",
                data={"quantity": "190", "note": "", "opened_on": ""},
                follow_redirects=False)
    chase, autre, vrac = card_ids(client, item_id)
    estimer_carte(client, chase, "180,00")
    estimer_carte(client, vrac, "8,00")

    page = flat(client.get(f"/collection/objet/{item_id}/ouverture").text)
    # 193,41 of order share (189 € plus its share of the 8,90 € of postage)
    # plus 25,00 of grading; 188,00 estimated and nothing sold yet.
    assert "218,41" in page
    assert "188,00" in page
    assert "1 ligne sans prix ne compte pas dans ce total" in page
    assert "Dracaufeu ex" in page and "Pikachu ex" in page
    assert "~190 cartes" in page or "190 carte" in page


def test_a_card_sale_is_listed_beside_the_objects_and_points_at_its_box(client, db):
    """One population, and a card has no page of its own to link to."""
    commander(client, db)
    item_id = an_item(client)
    ouvrir(client, item_id)
    chase = card_ids(client, item_id)[0]
    response = client.post(f"/collection/carte/{chase}/vente", data={
        "sold_on": "2026-08-28", "gross": "210,00", "fees": "12", "shipping_paid": "5",
        "channel": "cardmarket", "currency": "EUR", "note": "",
        "retour": f"/collection/objet/{item_id}/ouverture",
    }, follow_redirects=False)
    assert response.status_code == 303

    page = flat(client.get("/collection/ventes").text)
    assert "Dracaufeu ex" in page
    assert "carte, sortie de" in page
    assert f'href="/collection/objet/{item_id}/ouverture"' in flat(
        client.get("/collection/ventes").text
    )
    # And the dashboard counts it in the same realised figure.
    tableau = flat(client.get("/collection").text)
    assert "dont 1 carte" in tableau


def test_the_openings_board_says_how_many_it_is_judging(client, db):
    """The sample-size line, on the one screen that returns a verdict."""
    commander(client, db)
    conn = stored(client)
    try:
        ids = [row["id"] for row in store.items(conn)]
    finally:
        conn.close()
    juge, muet = ids[0], ids[1]
    ouvrir(client, juge, name="Dracaufeu ex")
    ouvrir(client, muet, name="Carte sans prix")
    estimer_carte(client, card_ids(client, juge)[0], "300,00")

    page = flat(client.get("/collection/ouvertures").text)
    assert "1 sur 1" in page
    assert "1 autre n'a ni carte estimée ni carte vendue" in page
    assert "ni dans les totaux ci-dessus" in page
    assert "rien de saisi" in page


def test_an_opened_box_stops_being_priced_as_a_sealed_one(client, db):
    """§4.4 as the reader meets it: the object page says why the figure moved."""
    commander(client, db)
    item_id = an_item(client)          # attached, so the market floor applies
    avant = flat(client.get(f"/collection/objet/{item_id}").text)
    assert "prix boutique" in avant

    ouvrir(client, item_id)
    estimer_carte(client, card_ids(client, item_id)[0], "300,00")
    apres = flat(client.get(f"/collection/objet/{item_id}").text)
    assert "les cartes sorties" in apres
    assert "300,00" in apres
    assert "n'est plus valorisé au prix d'un exemplaire scellé" in apres


def test_the_state_menu_stops_offering_scelle_once_cards_exist(client, db):
    """A form must not offer what the store refuses — and the store refuses."""
    commander(client, db)
    item_id = an_item(client)
    assert 'value="scellé"' in client.get(f"/collection/objet/{item_id}").text
    ouvrir(client, item_id)
    assert 'value="scellé"' not in client.get(f"/collection/objet/{item_id}").text

    refus = client.post(f"/collection/objet/{item_id}", data={
        "label": "Display ME05 FR", "state": "scellé", "storage": "", "note": "",
        "opened_on": "",
    }, follow_redirects=False)
    assert refus.status_code == 400
    assert "cartes enregistrées" in flat(refus.text)


def test_a_refused_card_write_says_so_as_a_page(client, db):
    """The same treatment every other refusal here gets, not a 500."""
    commander(client, db)
    item_id = an_item(client)
    response = ouvrir(client, item_id, name="")
    assert response.status_code == 400
    assert "carte sans nom" in flat(response.text)


def test_the_openings_board_is_empty_before_anything_is_opened(client, db):
    commander(client, db)
    page = flat(client.get("/collection/ouvertures").text)
    assert "Aucun objet ouvert" in page


def test_every_screen_dates_the_cards_rung_by_the_injected_clock(db):
    """The freshness cutoff is bound inside the query, so ``today`` must reach it.

    Four call sites passed it to ``choose_value`` and not to ``items``, so the
    card rung aged against the wall clock while the two other rungs aged against
    ``app.state.clock``. On a day past the window that made ``/collection``,
    ``/collection/objets`` and the object page disagree with the object's own
    opening page about whether the same estimate had expired — and it would have
    turned green tests red on a date nobody was looking at.
    """
    tard = NOW + timedelta(days=120)
    client = build(db)
    commander(client, db)
    item_id = an_item(client)
    ouvrir(client, item_id)
    estimer_carte(client, card_ids(client, item_id)[0], "300,00")

    plus_tard = TestClient(create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=str(db.path),
            SETS_REGISTRY_PATH=PROJECT / "data" / "sets.json",
            PRODUCTS_REGISTRY_PATH=PROJECT / "data" / "products.json",
            WEB_ADMIN_ENABLED=True, FX_TTL_HOURS=12,
            FX_FALLBACK_RATES={"CHF": 1.06, "USD": 0.86},
        ),
        clock=lambda: tard,
    ))
    plus_tard.app.state.collection_db_path = client.app.state.collection_db_path

    # The estimate is four months old, so every screen must agree it has expired
    # and that the box has fallen back to what it cost. The opening page still
    # *lists* the 300 € — that history is what makes it deletable — but must not
    # count it.
    fiche = flat(plus_tard.get(f"/collection/objet/{item_id}").text)
    assert "300,00" not in fiche
    assert "prix d'achat" in fiche          # the rung it fell back to
    assert "ne compte plus" in fiche        # and it says which figure expired

    # Asserted on tag-free copy: `flat` unescapes entities but does not strip
    # tags, and the amounts in that sentence are wrapped in <strong>.
    ouverture = flat(plus_tard.get(f"/collection/objet/{item_id}/ouverture").text)
    assert "a passé les 30 jours et ne compte plus" in ouverture
    assert "estimation périmée" in ouverture


def test_a_card_estimate_can_be_taken_back(client, db):
    """Otherwise deleting the card is a dead end: it refuses while one stands."""
    commander(client, db)
    item_id = an_item(client)
    ouvrir(client, item_id)
    card_id = card_ids(client, item_id)[0]
    estimer_carte(client, card_id, "180,00")

    # Refused while the estimate is there, and the page says how to proceed.
    refus = client.post(f"/collection/carte/{card_id}/supprimer", data={
        "retour": f"/collection/objet/{item_id}/ouverture"}, follow_redirects=False)
    assert refus.status_code == 400
    assert "estimation" in flat(refus.text)

    conn = stored(client)
    try:
        estimation_id = store.valuations(conn, scope="card", target_id=card_id)[0]["id"]
    finally:
        conn.close()
    page = flat(client.get(f"/collection/objet/{item_id}/ouverture").text)
    assert f"/collection/estimation/{estimation_id}/supprimer" in page

    assert client.post(f"/collection/estimation/{estimation_id}/supprimer", data={
        "retour": f"/collection/objet/{item_id}/ouverture"},
        follow_redirects=False).status_code == 303
    assert client.post(f"/collection/carte/{card_id}/supprimer", data={
        "retour": f"/collection/objet/{item_id}/ouverture"},
        follow_redirects=False).status_code == 303
    assert card_ids(client, item_id) == []


def test_the_openings_headline_matches_the_verdict_under_it(client, db):
    commander(client, db)
    conn = stored(client)
    try:
        ids = [row["id"] for row in store.items(conn, today=NOW.date())]
    finally:
        conn.close()
    ouvrir(client, ids[0], name="Chase")
    ouvrir(client, ids[1], name="Rien")
    estimer_carte(client, card_ids(client, ids[0])[0], "300,00")

    page = flat(client.get("/collection/ouvertures").text)
    assert "1 sur 1" in page
    assert "ni dans les totaux ci-dessus" in page
    assert "300,00" in page

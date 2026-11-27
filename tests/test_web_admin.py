"""The review screens — the only part of the site that writes.

Two halves, deliberately. The curation *rules* are tested against
:mod:`scraper.history` directly, with no HTTP anywhere near them, because they
are rules about the database: what an override may contain, that a derived
column is never written, that a human's decision outranks the next ``--remap``.
The *screens* are then tested through ``TestClient``, for the things only the
web layer can get wrong: which rows the queue shows, that a corrected row leaves
it, that a merge posted from a form is the merge ``history`` performs, and that
the authorisation seam actually gates every route.

Offline like the rest of the suite: every test builds its own database in
``tmp_path`` through :func:`scraper.history.connect` — same migrations, same
grouping code as the box — and points an application at it with a
``SimpleNamespace``.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scraper import classify, history, products
from web import admin, auth, db as webdb, queries
from web.app import create_app

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


def iso(offset_hours=0):
    return (NOW + timedelta(hours=offset_hours)).isoformat()


# --- fixture -----------------------------------------------------------------


def add_product(conn, lines=None, **kw):
    """Insert one ``products`` row and group it with the real grouping code.

    Routed through :func:`scraper.history.map_canonical` rather than writing
    ``canonical_id`` by hand, for the same reason ``tests/test_web.py`` does it:
    a fixture that hand-places rows can disagree with Phase 3, and then every
    assertion below is about the fixture instead of about the code.
    """
    row = {
        "site": "alpha", "site_product_id": "x", "name": "Produit",
        "url": "https://exemple.test/x", "game": "pokemon", "category": "",
        "language": None, "image_url": None,
        "first_seen_at": iso(-72), "last_seen_at": iso(),
        "set_code": None, "product_type": "display", "cls_language": "fr",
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
    history.map_canonical(conn, product_id, lines)
    return product_id


def observe(conn, product_id, *, at=None, amount=10.0, availability="in_stock"):
    conn.execute(
        "INSERT INTO observations (product_id, observed_at, price_raw, "
        "price_amount, price_currency, price_eur, availability) "
        "VALUES (?, ?, ?, ?, 'EUR', ?, ?)",
        (product_id, at or iso(-1), f"{amount},00 €", amount, amount, availability),
    )


@pytest.fixture()
def db(tmp_path):
    """A small database holding one of every shape the queue has to handle."""
    path = tmp_path / "history.db"
    conn = history.connect(path)
    ids = {}

    # Two shops selling the same display: the group a merge will keep.
    for site in ("alpha", "beta"):
        ids[f"{site}_me05"] = add_product(
            conn, site=site, site_product_id="me05", name=f"Display ME05 {site}",
            url=f"https://{site}.test/me05", set_code="ME05",
        )
        observe(conn, ids[f"{site}_me05"], amount=200.0)
    # A second observation, so this group wins "more relevés" outright.
    observe(conn, ids["alpha_me05"], at=iso(-1), amount=190.0)

    # The same product filed under a code of its own — one shop, one relevé.
    ids["gamma_ev10"] = add_product(
        conn, site="gamma", site_product_id="ev10", name="Display EV10 gamma",
        url="https://gamma.test/ev10", set_code="EV10",
    )
    observe(conn, ids["gamma_ev10"], amount=210.0)

    # --- the four ways into the review queue --------------------------------
    ids["sans_code"] = add_product(
        conn, site="alpha", site_product_id="mystere", name="Boîte mystère Pokémon",
        # The queue's whole job is telling a mini-tin from a display from a
        # carton of displays, and the photograph answers that faster than the
        # title — which is why one queued row here carries one.
        image_url="https://cdn.shopify.com/s/files/1/1/mystere.png?v=2",
        url="https://alpha.test/mystere", set_code=None, confidence="low",
    )
    observe(conn, ids["sans_code"], amount=49.9)

    ids["case"] = add_product(
        conn, site="alpha", site_product_id="carton", set_code="ME05",
        name="Carton de 12 Displays ME05", product_type="case",
        url="https://alpha.test/carton",
    )
    observe(conn, ids["case"], amount=1200.0)

    # A lot is correctly a singleton (``canonical_key`` refuses it for good), so
    # it is never queued: there is nothing a human could do to it.
    ids["lot"] = add_product(
        conn, site="alpha", site_product_id="lot", set_code="ME05",
        name="Display ME05 + Coffret", is_lot=1, url="https://alpha.test/lot",
    )
    # Out of the owner's scope (sealed product only): never queued either.
    ids["merch"] = add_product(
        conn, site="alpha", site_product_id="peluche", set_code=None,
        name="Peluche Pikachu 20 cm", product_type="merch", confidence="low",
        url="https://alpha.test/peluche",
    )
    ids["accessoire"] = add_product(
        conn, site="alpha", site_product_id="sleeves", set_code=None,
        name="Sleeves Pikachu", product_type="accessory", confidence="low",
        url="https://alpha.test/sleeves",
    )
    ids["carte"] = add_product(
        conn, site="alpha", site_product_id="carte", set_code=None,
        name="Pikachu 025/165", product_type="single", confidence="low",
        url="https://alpha.test/carte",
    )
    # A typeless row with a code: the type is the one thing a human can supply.
    ids["sans_type"] = add_product(
        conn, site="alpha", site_product_id="notype", set_code="ME05",
        name="Pokémon ME05 Nuit Noire", product_type=None,
        url="https://alpha.test/notype",
    )

    ids["langue"] = add_product(
        conn, site="alpha", site_product_id="etb", set_code="ME05",
        name="Coffret Dresseur d'Élite ME05", product_type="etb",
        cls_language=None, language=None, url="https://alpha.test/etb",
    )

    conn.commit()
    canonicals = {
        name: conn.execute(
            "SELECT canonical_id FROM products WHERE id = ?", (pid,)
        ).fetchone()[0]
        for name, pid in ids.items()
    }
    conn.close()
    return SimpleNamespace(path=path, ids=ids, canonicals=canonicals)


@pytest.fixture()
def registry(tmp_path):
    """A two-set registry, so the correction form's ``<select>`` has options."""
    path = tmp_path / "sets.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "sets": [
                    {"game": "pokemon", "code": "ME05", "code_aliases": [],
                     "regional_codes": {}, "names": {"fr": ["nuit noire"]},
                     "year": 2026},
                    {"game": "pokemon", "code": "EV10", "code_aliases": [],
                     "regional_codes": {}, "names": {"fr": ["destinees"]},
                     "year": 2025},
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def client(db, registry):
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db.path, SETS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def open_db(db):
    conn = sqlite3.connect(db.path)
    conn.row_factory = sqlite3.Row
    return conn


def row_of(db, product_id):
    conn = open_db(db)
    try:
        return conn.execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()
    finally:
        conn.close()


def compte(html: str) -> int:
    """The "N annonces à relire" figure the queue prints."""
    match = re.search(r'class="compte">\s*(\d+)', html)
    assert match, html[:600]
    return int(match.group(1))


# --- history.set_overrides ---------------------------------------------------


def test_set_overrides_writes_only_the_override_columns(db):
    """A correction is stored *beside* the classifier's answer, never over it."""
    with history.connect(db.path) as conn:
        history.set_overrides(
            conn, db.ids["sans_code"], set_code="me05", product_type="display",
            language="EN",
        )
    row = row_of(db, db.ids["sans_code"])
    # Normalised on the way in: the key is case-sensitive downstream.
    assert (row["set_code_override"], row["product_type_override"],
            row["language_override"]) == ("ME05", "display", "en")
    # The derived half is untouched — this is what --reclassify relies on.
    assert row["set_code"] is None
    assert row["cls_language"] == "fr"
    assert row["confidence"] == "low"


def test_set_overrides_regroups_the_row_immediately(db):
    """The correction takes effect now, not at the next ``--remap``."""
    before = row_of(db, db.ids["sans_code"])["canonical_id"]
    with history.connect(db.path) as conn:
        target = history.set_overrides(
            conn, db.ids["sans_code"], set_code="ME05", product_type="display",
            language="fr",
        )
    assert before is None
    assert target == db.canonicals["alpha_me05"]
    assert row_of(db, db.ids["sans_code"])["canonical_id"] == target


def test_an_omitted_field_is_not_an_empty_field(db):
    """Saving one field must not wipe a correction made yesterday."""
    with history.connect(db.path) as conn:
        history.set_overrides(conn, db.ids["sans_code"], set_code="ME05")
        history.set_overrides(conn, db.ids["sans_code"], language="jp")
    row = row_of(db, db.ids["sans_code"])
    assert row["set_code_override"] == "ME05"
    assert row["language_override"] == "jp"


def test_an_explicit_none_clears_the_override(db):
    """And taking a correction back is possible, which is not the same thing."""
    with history.connect(db.path) as conn:
        history.set_overrides(conn, db.ids["sans_code"], set_code="ME05")
        assert row_of(db, db.ids["sans_code"])["set_code_override"] == "ME05"
        history.set_overrides(conn, db.ids["sans_code"], set_code=None)
    row = row_of(db, db.ids["sans_code"])
    assert row["set_code_override"] is None
    assert row["canonical_id"] is None


@pytest.mark.parametrize(
    "kwargs",
    [
        # Each pairs one junk value with one good one, so the assertions below
        # also prove the good half was rolled back rather than half-written.
        {"set_code": "ME05", "product_type": "displays"},   # not in the enum
        {"set_code": "ME05", "language": "fra"},            # not a language
        {"set_code": "un titre entier", "product_type": "display"},
        {"set_code": "ME05%", "product_type": "display"},   # junk in a key
    ],
)
def test_a_junk_correction_is_refused_and_writes_nothing(db, kwargs):
    with history.connect(db.path) as conn:
        with pytest.raises(ValueError):
            history.set_overrides(conn, db.ids["sans_code"], **kwargs)
    # Rolled back whole: the valid half of the call must not have landed.
    row = row_of(db, db.ids["sans_code"])
    assert row["set_code_override"] is None
    assert row["product_type_override"] is None


def test_set_overrides_refuses_an_unknown_product(db):
    with history.connect(db.path) as conn:
        with pytest.raises(ValueError):
            history.set_overrides(conn, 999_999, set_code="ME05")


def test_an_override_survives_a_reclassify(db, registry):
    """The whole point of storing curation in its own columns.

    ``--reclassify`` re-derives all 11k rows from the titles; a curated answer
    has to come out the other side unchanged, and still be what
    :func:`scraper.history.effective` reports.
    """
    index = classify.load_registry(registry)
    with history.connect(db.path) as conn:
        history.set_overrides(
            conn, db.ids["sans_code"], set_code="ME05", product_type="etb",
            language="jp",
        )
        seen, updated = history.reclassify(conn, index, lines=None)
    assert seen and updated  # the pass really did rewrite derived columns
    row = row_of(db, db.ids["sans_code"])
    assert (row["set_code_override"], row["product_type_override"],
            row["language_override"]) == ("ME05", "etb", "jp")
    resolved = history.effective(row)
    assert (resolved.set_code, resolved.product_type, resolved.language) == (
        "ME05", "etb", "jp"
    )


def test_set_overrides_does_not_move_a_locked_row(db):
    """A human placed this listing; re-deriving it may not move it."""
    other = db.canonicals["gamma_ev10"]
    with history.connect(db.path) as conn:
        history.attach_canonical(conn, db.ids["sans_code"], other)
        history.set_overrides(
            conn, db.ids["sans_code"], set_code="ME05", product_type="display",
            language="fr",
        )
    row = row_of(db, db.ids["sans_code"])
    assert row["set_code_override"] == "ME05"      # the correction landed
    assert row["canonical_id"] == other            # the placement did not move
    assert row["canonical_locked"] == 1


# --- history.attach_canonical ------------------------------------------------


def test_attach_locks_the_row(db):
    target = db.canonicals["alpha_me05"]
    with history.connect(db.path) as conn:
        assert history.attach_canonical(conn, db.ids["case"], target) == target
    row = row_of(db, db.ids["case"])
    assert (row["canonical_id"], row["canonical_locked"]) == (target, 1)


def test_a_manual_attachment_survives_remap(db):
    """``--remap`` regroups everything and must not undo a human.

    ``case`` is in :data:`scraper.history._UNGROUPABLE_TYPES`, so the derivation
    would put this row straight back into the singletons — which is exactly what
    the lock is for, and what makes this test discriminate: without it,
    ``canonical_id`` comes back ``None``.
    """
    target = db.canonicals["alpha_me05"]
    with history.connect(db.path) as conn:
        history.attach_canonical(conn, db.ids["case"], target)
        seen, grouped, changed = history.remap(conn)
    assert seen  # the pass really walked the table
    row = row_of(db, db.ids["case"])
    assert row["canonical_id"] == target
    assert row["canonical_locked"] == 1


def test_attaching_nothing_releases_the_row(db):
    """The undo: unlock, and hand the decision back to the derivation."""
    target = db.canonicals["alpha_me05"]
    with history.connect(db.path) as conn:
        history.attach_canonical(conn, db.ids["case"], target)
        assert history.attach_canonical(conn, db.ids["case"], None) is None
    row = row_of(db, db.ids["case"])
    assert (row["canonical_id"], row["canonical_locked"]) == (None, 0)


def test_attach_follows_a_tombstone(db):
    """Attaching to a group that was merged away lands on the keeper."""
    keep, drop = db.canonicals["alpha_me05"], db.canonicals["gamma_ev10"]
    with history.connect(db.path) as conn:
        history.merge(conn, keep, drop)
        assert history.attach_canonical(conn, db.ids["case"], drop) == keep
    assert row_of(db, db.ids["case"])["canonical_id"] == keep


def test_attach_refuses_an_unknown_group(db):
    with history.connect(db.path) as conn:
        with pytest.raises(ValueError):
            history.attach_canonical(conn, db.ids["case"], 999_999)
    assert row_of(db, db.ids["case"])["canonical_id"] is None


def test_every_language_the_classifier_can_emit_is_writable():
    """A language the machine derives but a human cannot confirm is a dead end.

    Reaches into ``classify``'s private tables on purpose: they are the
    definition, and this assertion is what stops :data:`history.LANGUAGES` from
    drifting behind them in silence.
    """
    emitted = (
        set(classify._LANG_CODES.values())
        | {lang for _, lang in classify._LANG_WORDS}
        | set(classify._LANG_FLAGS.values())
    )
    assert emitted <= set(history.LANGUAGES)


# --- the auth seam -----------------------------------------------------------


def admin_routes():
    """Every route on the admin router, as ``(method, path)`` with ids filled in.

    Read off :data:`web.admin.router` rather than off ``app.routes``: this
    FastAPI keeps an included router as one nested ``_IncludedRouter`` entry, so
    walking the application's own list finds the four public routes and none of
    these.
    """
    found = []
    for route in admin.router.routes:
        for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
            found.append((method, route.path.replace("{product_id}", "1")))
    return found


def test_the_admin_guard_gates_every_route(client):
    """The seam is real: refuse in one place, and nothing under /admin answers.

    This is the assertion :mod:`web.auth`'s docstring promises. It also proves
    the guard is declared on the *router* — a route that carried its own copy
    would not be reached by this single override.
    """
    routes = admin_routes()
    assert len(routes) >= 7, routes

    def refuse():
        raise HTTPException(status_code=401, detail="non authentifié")

    client.app.dependency_overrides[auth.admin_guard] = refuse
    try:
        for method, path in routes:
            response = client.request(method, path, follow_redirects=False)
            assert response.status_code == 401, (method, path, response.status_code)
        # …while the public pages are untouched by it.
        assert client.get("/").status_code == 200
    finally:
        client.app.dependency_overrides.clear()

    # And with the real guard back, the same routes answer again.
    assert client.get("/admin/verifier").status_code == 200


def test_the_default_guard_identifies_nobody():
    assert auth.admin_guard() == auth.Admin(name="local", source="lan")


# --- the queue ---------------------------------------------------------------


def test_the_queue_lists_what_could_not_be_grouped(client, db):
    response = client.get("/admin/verifier")
    assert response.status_code == 200
    assert compte(response.text) == 4  # sans_code, case, sans_type, langue
    for key in ("sans_code", "case", "sans_type", "langue"):
        assert f'id="ligne-{db.ids[key]}"' in response.text
    for key in ("alpha_me05", "gamma_ev10"):
        assert f'id="ligne-{db.ids[key]}"' not in response.text


def test_out_of_scope_rows_are_not_in_the_default_queue(client, db):
    """A lot, merchandise, an accessory and a single card ask nobody for a code."""
    text = client.get("/admin/verifier").text
    for key in ("lot", "merch", "accessoire", "carte"):
        assert f'id="ligne-{db.ids[key]}"' not in text


def test_out_of_scope_rows_stay_reachable_by_their_chip(client, db):
    """Hidden by default, never unreachable: a sealed box the classifier typed
    ``merch`` or a false lot can only be fixed from its queue row."""
    default = client.get("/admin/verifier").text
    assert "motif=hors_perimetre" in default and "motif=lot" in default
    hidden = client.get("/admin/verifier?motif=hors_perimetre").text
    for key in ("merch", "accessoire", "carte"):
        assert f'id="ligne-{db.ids[key]}"' in hidden
    assert f'id="ligne-{db.ids["sans_code"]}"' not in hidden
    lots = client.get("/admin/verifier?motif=lot").text
    assert f'id="ligne-{db.ids["lot"]}"' in lots
    # A type picked from the dropdown is a request for those rows too.
    assert f'id="ligne-{db.ids["merch"]}"' in client.get("/admin/verifier?type=merch").text


def test_a_grouped_typed_line_row_is_not_called_ungroupable(db):
    """A line that declares ``"type": "tin"`` groups its tins; the chip must
    follow ``canonical_key`` and say "ligne reconnue", not "type jamais
    regroupé" — overriding the type to fix that false chip would un-group it."""
    conn = open_db(db)
    try:
        group = conn.execute(
            "SELECT canonical_id FROM products WHERE id = ?", (db.ids["alpha_me05"],)
        ).fetchone()[0]
        conn.execute(
            "UPDATE products SET product_key = 'OP-TIN-PACK-SET#01', "
            "product_type = 'tin', cls_language = 'en', confidence = 'low', "
            "canonical_id = ? WHERE id = ?", (group, db.ids["sans_code"]))
        conn.commit()
        assert queries.review_row(conn, db.ids["sans_code"])["motif"] == "ligne_auto"
        # The same row *not* grouped is refused by its type, and says so.
        conn.execute("UPDATE products SET canonical_id = NULL WHERE id = ?",
                     (db.ids["sans_code"],))
        conn.commit()
        assert queries.review_row(conn, db.ids["sans_code"])["motif"] == "ingroupable"
    finally:
        conn.close()


def test_each_row_says_why_it_is_here(client, db):
    response = client.get("/admin/verifier")
    for motif in ("extension inconnue", "type jamais regroupé",
                  "type inconnu", "langue supposée"):
        assert motif in response.text


def test_the_motif_chips_count_the_work(client):
    response = client.get("/admin/verifier")
    assert queries.review_motif_counts.__name__  # (documenting the source)
    for motif in ("sans_code", "ingroupable", "sans_type", "langue_supposee"):
        assert f"motif={motif}" in response.text


def test_a_motif_filter_narrows_the_queue(client, db):
    response = client.get("/admin/verifier?motif=ingroupable")
    assert compte(response.text) == 1
    assert f'id="ligne-{db.ids["case"]}"' in response.text
    assert f'id="ligne-{db.ids["sans_code"]}"' not in response.text


def test_the_queue_paginates(client, db):
    """The live queue is 7,752 rows; the pager is not decoration."""
    first = client.get("/admin/verifier?page=1")
    assert "Suivant" not in first.text  # four rows fit on one page here
    conn = webdb.connect(db.path)
    try:
        rows, total = queries.review_queue(conn, {}, "nom", 1, per_page=2)
        assert (len(rows), total) == (2, 4)
        rows, _ = queries.review_queue(conn, {}, "nom", 2, per_page=2)
        assert len(rows) == 2
        # Past the end clamps to the last page rather than showing nothing.
        rows, _ = queries.review_queue(conn, {}, "nom", 99, per_page=2)
        assert len(rows) == 2
    finally:
        conn.close()


def test_the_correction_form_offers_the_registry_sets(client):
    response = client.get("/admin/verifier")
    assert 'value="ME05"' in response.text
    assert "Nuit noire" in response.text
    # …and every type the classifier can produce, so a wrong one is correctable.
    for kind in ("display", "case", "coffret", "etb"):
        assert f'value="{kind}"' in response.text


# --- correcting a row --------------------------------------------------------


def post_correction(client, product_id, **fields):
    data = {"set_code": "", "type": "", "langue": "", **fields}
    return client.post(
        f"/admin/produit/{product_id}", data=data, headers={"HX-Request": "true"}
    )


def test_the_queue_shrinks_when_a_row_is_corrected(client, db):
    assert compte(client.get("/admin/verifier").text) == 4
    response = post_correction(
        client, db.ids["sans_code"], set_code="ME05", type="display", langue="fr"
    )
    assert response.status_code == 200
    assert "Enregistré" in response.text
    assert compte(client.get("/admin/verifier").text) == 3
    assert f'id="ligne-{db.ids["sans_code"]}"' not in client.get("/admin/verifier").text


def test_a_corrected_row_joins_its_group(client, db):
    post_correction(
        client, db.ids["sans_code"], set_code="ME05", type="display", langue="fr"
    )
    assert row_of(db, db.ids["sans_code"])["canonical_id"] == db.canonicals["alpha_me05"]
    # The public product page now lists it among the group's listings.
    page = client.get(f"/p/{db.canonicals['alpha_me05']}")
    assert f'href="/produit/{db.ids["sans_code"]}"' in page.text


def test_a_low_confidence_row_leaves_the_queue_on_a_set_code_alone(client, db):
    """The queue's confidence clause has to be clearable by a human.

    ``confidence`` is derived and overrides never touch a derived column, so a
    row corrected by hand keeps ``confidence = 'low'`` for ever. Were the queue
    to read that column unconditionally, the row a curator just fixed would
    still be there tomorrow — which is what this asserts it is not.
    """
    assert row_of(db, db.ids["sans_code"])["confidence"] == "low"
    post_correction(
        client, db.ids["sans_code"], set_code="ME05", type="display", langue="fr"
    )
    assert row_of(db, db.ids["sans_code"])["confidence"] == "low"
    assert compte(client.get("/admin/verifier").text) == 3


def test_a_correction_that_is_not_enough_leaves_the_row_in_the_queue(client, db):
    """A ``case`` stays ungroupable however good its classification is.

    So the reply is the row again — with a form in it — and not a "corrigé"
    that would send a curator away from work that is still to do.
    """
    response = post_correction(
        client, db.ids["case"], set_code="ME05", type="case", langue="fr"
    )
    assert response.status_code == 200
    assert "Enregistré" in response.text
    assert "<form" in response.text          # still editable
    assert "type jamais regroupé" in response.text
    assert compte(client.get("/admin/verifier").text) == 4


def test_a_language_correction_alone_is_enough_for_a_typed_row(client, db):
    """The ``langue_supposee`` row needs exactly one field."""
    response = post_correction(client, db.ids["langue"], langue="jp")
    assert "Enregistré" in response.text
    assert compte(client.get("/admin/verifier").text) == 3
    assert row_of(db, db.ids["langue"])["canonical_id"] is not None


def test_a_refused_correction_says_so_and_writes_nothing(client, db):
    response = post_correction(client, db.ids["sans_code"], type="displays")
    assert response.status_code == 400
    assert "Refusé" in response.text
    assert row_of(db, db.ids["sans_code"])["product_type_override"] is None


def test_a_correction_without_htmx_redirects_back_to_the_queue(client, db):
    response = client.post(
        f"/admin/produit/{db.ids['langue']}",
        data={"set_code": "", "type": "", "langue": "jp"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/verifier"
    assert row_of(db, db.ids["langue"])["language_override"] == "jp"


def test_a_refused_correction_without_htmx_renders_a_page(client, db):
    response = client.post(
        f"/admin/produit/{db.ids['langue']}",
        data={"set_code": "", "type": "", "langue": "klingon"},
    )
    assert response.status_code == 400
    assert "<html" in response.text.lower()


# --- attaching by hand -------------------------------------------------------


def test_the_attach_screen_lists_the_groups(client, db):
    response = client.get(f"/admin/produit/{db.ids['case']}/rattacher?q=ME05")
    assert response.status_code == 200
    assert "ME05" in response.text
    assert "Rattacher ici" in response.text


def test_the_attach_screen_404s_on_an_unknown_listing(client):
    assert client.get("/admin/produit/999999/rattacher").status_code == 404


def test_attaching_through_the_screen_locks_and_survives_remap(client, db):
    target = db.canonicals["alpha_me05"]
    response = client.post(
        f"/admin/produit/{db.ids['case']}/canonique",
        data={"canonical_id": str(target)},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    row = row_of(db, db.ids["case"])
    assert (row["canonical_id"], row["canonical_locked"]) == (target, 1)

    with history.connect(db.path) as conn:
        history.remap(conn)
    assert row_of(db, db.ids["case"])["canonical_id"] == target
    # And it has left the queue, because a human has ruled on it.
    assert compte(client.get("/admin/verifier").text) == 3


def test_a_hand_placed_row_leaves_the_queue_however_bad_its_classification(client, db):
    """The lock is what retires a listing the classifier will never understand.

    ``sans_code`` has no set code and ``confidence = 'low'``, and attaching it
    changes neither — both are derived columns and curation does not touch
    those. So the only thing that can take it out of the queue is the record of
    a human having ruled on it, which is what ``canonical_locked`` is. Without
    that clause in the queue predicate this row comes back tomorrow, and every
    tomorrow after that.
    """
    target = db.canonicals["alpha_me05"]
    client.post(
        f"/admin/produit/{db.ids['sans_code']}/canonique",
        data={"canonical_id": str(target)}, headers={"HX-Request": "true"},
    )
    row = row_of(db, db.ids["sans_code"])
    assert (row["confidence"], row["set_code"], row["set_code_override"]) == (
        "low", None, None
    )
    assert (row["canonical_id"], row["canonical_locked"]) == (target, 1)
    assert compte(client.get("/admin/verifier").text) == 3


def test_detaching_through_the_screen_gives_the_row_back(client, db):
    target = db.canonicals["alpha_me05"]
    client.post(
        f"/admin/produit/{db.ids['case']}/canonique",
        data={"canonical_id": str(target)}, headers={"HX-Request": "true"},
    )
    client.post(
        f"/admin/produit/{db.ids['case']}/canonique",
        data={"canonical_id": ""}, headers={"HX-Request": "true"},
    )
    row = row_of(db, db.ids["case"])
    assert (row["canonical_id"], row["canonical_locked"]) == (None, 0)
    assert compte(client.get("/admin/verifier").text) == 4


def test_attaching_to_a_group_that_does_not_exist_is_refused(client, db):
    response = client.post(
        f"/admin/produit/{db.ids['case']}/canonique",
        data={"canonical_id": "999999"}, headers={"HX-Request": "true"},
    )
    assert response.status_code == 400
    assert row_of(db, db.ids["case"])["canonical_id"] is None


# --- merging -----------------------------------------------------------------


def test_the_merge_preview_keeps_the_side_with_more_observations(client, db):
    """Whichever way round the pair is picked, the busier group survives."""
    small, big = db.canonicals["gamma_ev10"], db.canonicals["alpha_me05"]
    for a, b in ((small, big), (big, small)):
        page = client.get(f"/admin/fusion?a={a}&b={b}")
        assert page.status_code == 200
        assert f'name="garde" value="{big}"' in page.text
        assert f'name="absorbe" value="{small}"' in page.text


def test_the_merge_preview_can_be_inverted(client, db):
    small, big = db.canonicals["gamma_ev10"], db.canonicals["alpha_me05"]
    page = client.get(f"/admin/fusion?a={small}&b={big}&inverser=1")
    assert f'name="garde" value="{small}"' in page.text
    assert f'name="absorbe" value="{big}"' in page.text


def test_the_merge_preview_shows_both_sides_members(client, db):
    small, big = db.canonicals["gamma_ev10"], db.canonicals["alpha_me05"]
    page = client.get(f"/admin/fusion?a={small}&b={big}")
    assert "Display ME05 alpha" in page.text
    assert "Display EV10 gamma" in page.text


def test_a_merge_posted_from_the_form_tombstones_and_repoints(client, db):
    keep, drop = db.canonicals["alpha_me05"], db.canonicals["gamma_ev10"]
    response = client.post(
        "/admin/fusion", data={"garde": keep, "absorbe": drop},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/admin/fusion?fusionne={keep}"

    conn = open_db(db)
    try:
        # The dropped group is tombstoned, never deleted…
        row = conn.execute(
            "SELECT merged_into FROM canonical_products WHERE id = ?", (drop,)
        ).fetchone()
        assert row["merged_into"] == keep
        # …its listing has been repointed and locked…
        moved = conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE id = ?",
            (db.ids["gamma_ev10"],),
        ).fetchone()
        assert (moved["canonical_id"], moved["canonical_locked"]) == (keep, 1)
        # …and its observations have not moved at all.
        assert conn.execute(
            "SELECT COUNT(*) FROM observations WHERE product_id = ?",
            (db.ids["gamma_ev10"],),
        ).fetchone()[0] == 1
    finally:
        conn.close()

    # The old id still resolves, so no saved link breaks.
    assert client.get(f"/p/{drop}", follow_redirects=False).status_code == 302
    assert "gamma" in client.get(f"/p/{keep}").text


def test_a_merge_is_not_undone_by_remap(client, db):
    keep, drop = db.canonicals["alpha_me05"], db.canonicals["gamma_ev10"]
    client.post("/admin/fusion", data={"garde": keep, "absorbe": drop})
    with history.connect(db.path) as conn:
        history.remap(conn)
    assert row_of(db, db.ids["gamma_ev10"])["canonical_id"] == keep


def test_merging_a_group_with_itself_is_refused_by_the_screen(client, db):
    same = db.canonicals["alpha_me05"]
    page = client.get(f"/admin/fusion?a={same}&b={same}")
    assert "même produit" in page.text
    assert 'name="garde"' not in page.text


def test_a_junk_id_on_the_merge_screen_is_not_a_crash(client):
    for query in ("a=abc&b=1", "a=99999999999999999999&b=1", "a=&b="):
        assert client.get(f"/admin/fusion?{query}").status_code == 200


def test_posting_a_junk_merge_is_refused(client):
    response = client.post("/admin/fusion", data={"garde": "abc", "absorbe": "1"})
    assert response.status_code == 400
    response = client.post("/admin/fusion", data={"garde": "1", "absorbe": "999999"})
    assert response.status_code == 400


def test_the_candidate_search_matches_the_group_name(client, db):
    response = client.get("/admin/fusion/candidats?champ=a&q=EV10")
    assert "EV10" in response.text
    assert "ME05" not in response.text
    assert f'href="/admin/fusion?a={db.canonicals["gamma_ev10"]}"' in response.text


def test_the_candidate_search_keeps_the_other_side(client, db):
    other = db.canonicals["alpha_me05"]
    response = client.get(f"/admin/fusion/candidats?champ=b&q=EV10&autre={other}")
    assert f"b={db.canonicals['gamma_ev10']}&amp;a={other}" in response.text


def test_an_emptied_group_is_hidden_by_default_and_findable_on_request(client, db):
    """``--remap`` leaves shells behind; the merge screen is where they are tidied.

    Two live on the box today. They are kept out of the default candidate list —
    a shell is never the group you are looking for when you are filing something
    — but they remain reachable, because folding one into the real group is the
    only housekeeping anyone can do, and a list that hides them removes it.
    """
    # Emptying a group the way it really happens: its only listing is re-typed
    # into something that never auto-groups.
    with history.connect(db.path) as conn:
        history.set_overrides(conn, db.ids["gamma_ev10"], product_type="coffret")
    emptied = db.canonicals["gamma_ev10"]
    assert row_of(db, db.ids["gamma_ev10"])["canonical_id"] is None

    default = client.get("/admin/fusion/candidats?champ=a&q=EV10")
    assert f"a={emptied}" not in default.text
    with_empties = client.get("/admin/fusion/candidats?champ=a&q=EV10&vides=1")
    assert f"a={emptied}" in with_empties.text
    assert "groupe vide" in with_empties.text


def test_an_empty_group_never_wins_the_default_keep_side(client, db):
    with history.connect(db.path) as conn:
        history.set_overrides(conn, db.ids["gamma_ev10"], product_type="coffret")
    emptied, real = db.canonicals["gamma_ev10"], db.canonicals["alpha_me05"]
    page = client.get(f"/admin/fusion?a={emptied}&b={real}")
    assert f'name="garde" value="{real}"' in page.text


# --- the write path itself ---------------------------------------------------


def test_the_reading_connection_still_cannot_write(db):
    """Phase 4's guarantee, still true now that a writable one exists."""
    conn = webdb.connect(db.path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE products SET name = 'x'")
    finally:
        conn.close()


def test_the_writing_connection_can(db):
    conn = webdb.connect_write(db.path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE products SET set_code_override = 'ME05' WHERE id = ?",
                     (db.ids["sans_code"],))
        conn.execute("COMMIT")
    finally:
        conn.close()
    assert row_of(db, db.ids["sans_code"])["set_code_override"] == "ME05"


def test_the_writing_connection_refuses_to_invent_a_database(tmp_path):
    """A mistyped path must 503, not quietly start a second history.

    ``history.connect`` creates what is missing — right for a scrape on a fresh
    box, and exactly wrong for an admin screen, which would then write curation
    into an empty file next to the real one while every read page went on
    showing the real one.
    """
    with pytest.raises(webdb.DatabaseUnavailable):
        webdb.connect_write(tmp_path / "nowhere" / "history.db")
    assert not (tmp_path / "nowhere").exists()


def test_a_write_route_answers_503_when_the_database_is_gone(db, registry, tmp_path):
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=tmp_path / "absent.db", SETS_REGISTRY_PATH=registry
        ),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        "/admin/produit/1", data={"set_code": "", "type": "", "langue": ""}
    )
    assert response.status_code == 503


def test_admin_lands_on_the_queue(client):
    response = client.get("/admin", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/admin/verifier"


# --- the product-line half of curation ---------------------------------------


@pytest.fixture()
def lignes(tmp_path):
    """A one-line product registry, so a line group has a name to be given."""
    path = tmp_path / "products.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "lines": [
                    {
                        "id": "OP-ILLUSTRATION-BOX",
                        "game": "one_piece",
                        "display_name": "Illustration Box",
                        "aliases": ["illustration box"],
                        "codes": ["IB"],
                        "ordinal": "required",
                        "variants": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def ligne_client(db, registry, lignes):
    """The app as the box builds it: both registries configured."""
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db.path,
            SETS_REGISTRY_PATH=registry,
            PRODUCTS_REGISTRY_PATH=lignes,
        ),
        clock=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def add_line_listing(db, lignes, **kw):
    """One ungrouped One Piece listing, ready to be given a line key by hand."""
    conn = history.connect(db.path)
    index = products.load_registry(lignes)
    try:
        row = {
            "site": "delta", "site_product_id": "ib7",
            "name": "One Piece Illustration Box Vol.7", "game": "one_piece",
            "url": "https://delta.test/ib7", "set_code": None,
            "product_type": "coffret", "cls_language": "en", "confidence": "low",
            # What ``_classification_values`` would have derived: the matcher
            # runs at record time, and this fixture inserts rows directly.
            "product_key": "OP-ILLUSTRATION-BOX#07",
        }
        row.update(kw)
        product_id = add_product(conn, lines=index, **row)
        conn.commit()
        return product_id
    finally:
        conn.close()


def test_a_correction_names_a_new_line_group_instead_of_branding_it_with_its_key(
    db, lignes, ligne_client
):
    """The write path has to carry the registry, or the group is named for ever.

    ``display_name`` is written once, by ``INSERT … ON CONFLICT DO NOTHING``, and
    nothing ever rewrites it. So a curator who mints a line group from this
    screen — clearing an assumed language on the only listing of that volume is
    enough — decides its name, and without the registry that name is the raw key.
    The group then reads "One Piece OP-ILLUSTRATION-BOX#07 [EN]" on every public
    page, and ``search_canonicals`` matches on ``display_name``, so it cannot be
    found by typing the words a human would type.
    """
    product_id = add_line_listing(db, lignes, cls_language=None, language=None)
    assert row_of(db, product_id)["canonical_id"] is None

    response = ligne_client.post(
        f"/admin/produit/{product_id}",
        data={"set_code": "", "type": "", "langue": "en", "ligne": ""},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200

    conn = open_db(db)
    try:
        name = conn.execute(
            "SELECT display_name FROM canonical_products cp "
            "JOIN products p ON p.canonical_id = cp.id WHERE p.id = ?",
            (product_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert name == "One Piece Illustration Box vol. 7 [EN]"
    assert "OP-ILLUSTRATION-BOX" not in name


def test_releasing_a_listing_back_to_the_derivation_also_names_its_group(
    db, lignes, ligne_client
):
    """The same omission, on the other write route.

    ``attach_canonical(…, None)`` is the undo, and it re-derives — which mints
    the group when nothing else has yet. The registry has to reach it too.
    """
    product_id = add_line_listing(db, lignes, cls_language=None, language=None)
    ligne_client.post(
        f"/admin/produit/{product_id}",
        data={"set_code": "", "type": "", "langue": "en", "ligne": ""},
        headers={"HX-Request": "true"},
    )
    # Lock it somewhere else, then release it: the release re-derives.
    ligne_client.post(
        f"/admin/produit/{product_id}/canonique",
        data={"canonical_id": str(db.canonicals["alpha_me05"])},
        headers={"HX-Request": "true"},
    )
    conn = open_db(db)
    try:
        conn.execute("DELETE FROM canonical_products WHERE product_key IS NOT NULL")
        conn.commit()
    finally:
        conn.close()

    ligne_client.post(
        f"/admin/produit/{product_id}/canonique",
        data={"canonical_id": ""},
        headers={"HX-Request": "true"},
    )
    conn = open_db(db)
    try:
        name = conn.execute(
            "SELECT display_name FROM canonical_products cp "
            "JOIN products p ON p.canonical_id = cp.id WHERE p.id = ?",
            (product_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert name == "One Piece Illustration Box vol. 7 [EN]"


def test_a_line_grouped_listing_stays_in_the_queue_until_a_human_confirms_it(
    db, lignes, ligne_client
):
    """Grouped is not reviewed — least of all on the newest derivation here.

    The line matcher's mistakes are the invisible kind: a promo card read as a
    coffret joins that coffret's price board and no page ever says so. Retiring
    these rows the moment they were grouped took 165 of 166 of them off the only
    screen that could catch it.
    """
    product_id = add_line_listing(db, lignes)
    assert row_of(db, product_id)["canonical_id"] is not None

    html = ligne_client.get("/admin/verifier?motif=ligne_auto").text
    assert f"ligne-{product_id}" in html
    assert "ligne reconnue" in html

    # Confirming the key the machine chose is what retires the row.
    response = ligne_client.post(
        f"/admin/produit/{product_id}",
        data={
            "set_code": "", "type": "", "langue": "",
            "ligne": "OP-ILLUSTRATION-BOX#07",
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert row_of(db, product_id)["product_key_override"] == "OP-ILLUSTRATION-BOX#07"
    assert f"ligne-{product_id}" not in ligne_client.get("/admin/verifier").text


def test_a_curator_can_take_back_a_wrong_line_attribution(db, lignes, ligne_client):
    """The half that had no expression at all: "no, that is not that product".

    A wrong key was both invisible (the row had left the queue) and
    uncorrectable (the form posted three fields, none of them this one).
    """
    product_id = add_line_listing(db, lignes)
    assert row_of(db, product_id)["canonical_id"] is not None

    ligne_client.post(
        f"/admin/produit/{product_id}",
        data={"set_code": "", "type": "", "langue": "", "ligne": ""},
        headers={"HX-Request": "true"},
    )
    row = row_of(db, product_id)
    assert row["product_key_override"] is None
    # The derived column is untouched — that is the classifier's answer — but the
    # override is now an explicit empty, and grouping reads through `effective`.
    assert row["product_key"] == "OP-ILLUSTRATION-BOX#07"


def test_the_queue_offers_the_line_keys_the_catalogue_actually_carries(
    db, lignes, ligne_client
):
    """Drawn from the database, not the registry: an option must match something."""
    add_line_listing(db, lignes)
    html = ligne_client.get("/admin/verifier?motif=ligne_auto").text
    assert 'name="ligne"' in html
    assert "OP-ILLUSTRATION-BOX#07" in html
    assert "Illustration Box vol. 7" in html
    assert "aucune ligne" in html


def test_a_line_group_is_readable_in_the_lists_a_human_picks_from(
    db, lignes, ligne_client
):
    """``rattacher`` and ``fusion`` render groups from ``_GROUP_COLUMNS``.

    Without ``cp.product_key`` in that SELECT every line group falls through to
    the set format and prints "One Piece  — [Anglais]" — forty-one candidates as
    forty-one identical rows, on the two screens whose only job is telling groups
    apart.
    """
    add_line_listing(db, lignes)
    other = add_line_listing(
        db, lignes, site_product_id="ib8",
        name="One Piece Illustration Box Vol.8",
        product_key="OP-ILLUSTRATION-BOX#08",
    )
    html = ligne_client.get(f"/admin/produit/{other}/rattacher?q=Illustration").text
    assert "Illustration Box vol. 7" in html
    assert "Illustration Box vol. 8" in html


def test_reclassifying_without_a_product_registry_refuses_instead_of_ungrouping(
    db, registry, lignes
):
    """"Reclassifier maintenant" must not be an un-grouping button.

    ``reclassify`` rewrites every derived column, ``product_key`` among them, so
    a run with no registry does not leave the line groups alone — it empties
    them, on the screen a curator pressed to *improve* the classification.
    """
    product_id = add_line_listing(db, lignes)
    assert row_of(db, product_id)["canonical_id"] is not None

    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db.path, SETS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post("/admin/sets/reclassifier").status_code in (200, 303)
    assert admin.reclassement.join()

    assert admin.reclassement.etat == "échec"
    assert row_of(db, product_id)["product_key"] == "OP-ILLUSTRATION-BOX#07"
    assert row_of(db, product_id)["canonical_id"] is not None


# --- the photograph on the review screen -------------------------------------


def test_the_queue_shows_each_listings_photo(client, db):
    """This is the screen the pictures were added for. Telling a mini-tin from
    a display from a carton of displays is the judgement the queue collects, and
    ``CLAUDE.md`` records that the titles alone have not been enough — a
    ``coffret`` group pooled six different products at five different prices.

    The queue query already returns ``p.image_url``; nothing extra is read.
    """
    page = client.get("/admin/verifier").text
    tiles = re.findall(r'<img class="([^"]*)" src="([^"]+)"', page)
    assert any("mystere.png" in src for _, src in tiles)
    assert any("vignette-relecture" in cls for cls, _ in tiles), \
        "the queue's photographs are the evidence, and are shown larger"
    assert all("width=240" in src for _, src in tiles if "shopify" in src)


def test_the_queue_photos_are_lazy_and_send_no_referrer(client, db):
    for tag in re.findall(r"<img [^>]+>", client.get("/admin/verifier").text):
        assert 'loading="lazy"' in tag and 'referrerpolicy="no-referrer"' in tag


def test_a_queued_row_with_no_photo_keeps_its_cell(client, db):
    page = client.get("/admin/verifier").text
    assert "vignette-vide" in page
    assert page.count("<td") == page.count("</td>")


# --- a swapped-in row has to cover the table it lands in ---------------------


def test_a_swapped_row_spans_the_whole_queue_table(client, db):
    """A one-cell ``<tr>`` swapped over an edited queue row must cover every
    column.

    These fragments carried a literal ``colspan="4"``, written when the queue
    had four columns, and went one short the day it gained a photo one — the
    confirmation then rendered misaligned, with a phantom cell on the end, on a
    screen whose whole job is to be read quickly. Asserted against the header
    the table actually has rather than against a number of its own, so the next
    column cannot break it silently either.
    """
    # ``<th[ >]`` and not ``<th``: the latter counts the ``<thead>`` too.
    colonnes = len(re.findall(r"<th[ >]", client.get("/admin/verifier").text))
    assert colonnes == 5

    reponse = post_correction(
        client, db.ids["sans_code"], set_code="ME05", type="display", langue="fr"
    )
    spans = [int(n) for n in re.findall(r'colspan="(\d+)"', reponse.text)]
    assert spans, "the confirmation row is a single cell and must declare a span"
    assert all(n >= colonnes for n in spans)


def test_a_refused_write_spans_the_table_it_lands_in(client, db):
    """``_erreur.html`` answers for *every* admin write — the queue, the merge
    screen, both registry editors — and those tables do not have the same number
    of columns, which is why it spans rather than counts."""
    reponse = client.post(
        "/admin/fusion", data={"garder": "", "supprimer": ""},
        headers={"HX-Request": "true"},
    )
    spans = [int(n) for n in re.findall(r'colspan="(\d+)"', reponse.text)]
    assert spans, "a refused write renders a single-cell row"
    assert all(n >= 5 for n in spans)

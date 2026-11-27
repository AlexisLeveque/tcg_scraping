"""A product line that declares its type, and provenance for machine curation.

Two independent features, tested together because both are small and both live
in ``scraper/history.py``'s canonical/curation layer.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

import config
from scraper import classify, history, products
from scraper.history import Provenance
from scraper.models import Game, Product
from web import products_editor

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
RATES = {"EUR": 1.0}


@pytest.fixture(scope="module")
def index():
    return classify.load_registry(config.SETS_REGISTRY_PATH)


def _registry(tmp_path, *, type_=None, name="reg.json"):
    entry = {
        "game": "one_piece", "id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "aliases": ["tin pack set"],
        "codes": [], "ordinal": "required", "bare_ordinal": True,
        "variant": "none", "variants": [],
    }
    if type_ is not None:
        entry["type"] = type_
    path = tmp_path / name
    path.write_text(json.dumps({"version": 1, "lines": [entry]}), encoding="utf-8")
    return path


def _record(path, index, lines, site, items):
    saved = {p.id: p.snapshot() for p in items}
    with history.connect(path) as conn:
        history.record_run(conn, site, items, saved, T0, RATES, index, lines)


def _product(pid, title):
    return Product(id=pid, name=title, url=f"http://x/{pid}",
                   game=Game.ONE_PIECE, price="29,90 €")


def _canonical_of(path, site, pid):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(
            "SELECT canonical_id FROM products WHERE site=? AND site_product_id=?",
            (site, pid),
        ).fetchone()[0]
    finally:
        conn.close()


# --- registry ----------------------------------------------------------------


def test_registry_exposes_a_declared_type(tmp_path):
    index = products.load_registry(_registry(tmp_path, type_="tin"))
    assert index.lines["OP-TIN-PACK-SET"].type == "tin"
    assert products.load_registry(_registry(tmp_path, name="b.json")) \
        .lines["OP-TIN-PACK-SET"].type is None


def test_registry_rejects_an_unknown_type(tmp_path):
    with pytest.raises(products.RegistryError, match="unknown product type"):
        products.load_registry(_registry(tmp_path, type_="tinn"))


# --- grouping ----------------------------------------------------------------


def test_a_typed_line_groups_its_own_type_across_shops(tmp_path, index):
    lines = products.load_registry(_registry(tmp_path, type_="tin"))
    db = tmp_path / "h.db"
    _record(db, index, lines, "a", [_product("1", "One Piece Tin Pack Set Vol.1 EN")])
    _record(db, index, lines, "b", [_product("2", "One Piece Tin Pack Set Vol.1 EN")])
    first = _canonical_of(db, "a", "1")
    assert first is not None and _canonical_of(db, "b", "2") == first


def test_a_typed_line_still_refuses_its_other_refused_types(tmp_path, index):
    lines = products.load_registry(_registry(tmp_path, type_="tin"))
    db = tmp_path / "h.db"
    _record(db, index, lines, "a", [
        _product("1", "One Piece Tin Pack Set Vol.1 Tripack EN"),
        _product("2", "One Piece Tin Pack Set Vol.1 Display EN"),
    ])
    assert _canonical_of(db, "a", "1") is None
    assert _canonical_of(db, "a", "2") is None


def test_an_untyped_line_refuses_the_tin_as_before(tmp_path, index):
    lines = products.load_registry(_registry(tmp_path))
    db = tmp_path / "h.db"
    _record(db, index, lines, "a", [_product("1", "One Piece Tin Pack Set Vol.1 EN")])
    assert _canonical_of(db, "a", "1") is None


def test_remap_applies_the_declared_type_and_an_override_follows_it(tmp_path, index):
    untyped = products.load_registry(_registry(tmp_path))
    typed = products.load_registry(_registry(tmp_path, type_="tin", name="t.json"))
    db = tmp_path / "h.db"
    _record(db, index, untyped, "a", [_product("1", "One Piece Tin Pack Set Vol.1 EN")])
    assert _canonical_of(db, "a", "1") is None
    with history.connect(db) as conn:
        history.remap(conn, typed)
    assert _canonical_of(db, "a", "1") is not None


def test_canonical_key_reads_the_type_off_the_lines_argument(tmp_path):
    lines = products.load_registry(_registry(tmp_path, type_="tin"))
    row = {"game": "one_piece", "product_key": "OP-TIN-PACK-SET#01",
           "product_type": "tin", "cls_language": "en", "confidence": "high",
           "is_lot": 0}
    assert history.canonical_key(row, lines) == (
        "one_piece", None, None, "en", "OP-TIN-PACK-SET#01")
    assert history.canonical_key(row) is None
    assert history.canonical_key(row, products.load_registry(
        _registry(tmp_path, name="u.json"))) is None


# --- editor ------------------------------------------------------------------


def test_editor_round_trips_the_type_byte_for_byte(tmp_path):
    path = _registry(tmp_path, type_="tin")
    payload = products_editor.load(path)
    text = products_editor.dumps(payload)
    products_editor.save(path, payload)
    assert path.read_text(encoding="utf-8") == text
    assert '"type": "tin"' in text
    again = products_editor.dumps(products_editor.load(path))
    assert again == text
    assert '"type"' not in products_editor.dumps(
        products_editor.load(_registry(tmp_path, name="n.json")))


def test_editor_validates_type_on_add_line():
    payload = {"version": 1, "lines": []}
    entry = products_editor.add_line(
        payload, game="one_piece", line_id="OP-X-BOX", display_name="X",
        alias="x box deluxe", type="Tin")
    assert entry["type"] == "tin"
    with pytest.raises(products_editor.RegistryError):
        products_editor.add_line(
            payload, game="one_piece", line_id="OP-Y-BOX", display_name="Y",
            alias="y box deluxe", type="nope")


# --- provenance --------------------------------------------------------------


@pytest.fixture
def db(tmp_path, index):
    path = tmp_path / "history.db"
    _record(path, index, None, "a", [
        _product("1", "One Piece Display Foo EN"),
        _product("2", "One Piece Display Bar EN"),
    ])
    return path


def _pid(conn, site_pid):
    return conn.execute(
        "SELECT id FROM products WHERE site_product_id = ?", (site_pid,)
    ).fetchone()[0]


def _override(conn, pid, col="set_code_override"):
    return conn.execute(f"SELECT {col} FROM products WHERE id = ?", (pid,)).fetchone()[0]


def _claims(conn):
    return conn.execute(
        "SELECT product_id, field, value, previous, batch FROM curation_provenance"
    ).fetchall()


PROV = Provenance("llm", "b1")


def test_machine_write_records_provenance(db):
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP05", language="en",
                              provenance=PROV)
        assert _override(conn, pid) == "OP05"
        claims = {c[1]: c for c in _claims(conn)}
        assert set(claims) == {"set_code_override", "language_override"}
        assert claims["set_code_override"][2:] == ("OP05", None, "b1")
        assert history.provenance_report(conn) == [
            ("b1", "llm", "language_override", 1),
            ("b1", "llm", "set_code_override", 1),
        ]


def test_a_human_write_clears_the_machine_claim_on_that_field_only(db):
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP05", language="en",
                              provenance=PROV)
        history.set_overrides(conn, pid, set_code="OP06")
        assert [c[1] for c in _claims(conn)] == ["language_override"]


def test_revert_restores_previous_and_is_idempotent(db):
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP04")  # human, before
        history.set_overrides(conn, pid, set_code="OP05", provenance=PROV)
        report = history.revert_batch(conn, "b1")
        assert (report["reverted"], report["left_alone"]) == (1, 0)
        assert _override(conn, pid) == "OP04"
        assert _claims(conn) == []
        again = history.revert_batch(conn, "b1")
        assert (again["reverted"], again["left_alone"]) == (0, 0)
        assert _override(conn, pid) == "OP04"


def test_revert_leaves_a_human_overwritten_field_alone(db):
    with history.connect(db) as conn:
        a, b = _pid(conn, "1"), _pid(conn, "2")
        history.set_overrides(conn, a, set_code="OP05", provenance=PROV)
        history.set_overrides(conn, b, set_code="OP05", provenance=PROV)
        history.set_overrides(conn, a, set_code="OP09")  # human takes it
        report = history.revert_batch(conn, "b1")
        assert (report["reverted"], report["left_alone"]) == (1, 0)
        assert _override(conn, a) == "OP09"
        assert _override(conn, b) is None


def test_revert_leaves_a_value_changed_by_a_non_provenance_path_alone(db):
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP05", provenance=PROV)
        conn.execute("UPDATE products SET set_code_override = 'OP07' WHERE id = ?",
                     (pid,))
        conn.commit()
        report = history.revert_batch(conn, "b1")
        assert (report["reverted"], report["left_alone"]) == (0, 1)
        assert _override(conn, pid) == "OP07"
        assert _claims(conn) == []


def test_a_second_machine_batch_keeps_the_original_previous(db):
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP05", provenance=PROV)
        history.set_overrides(conn, pid, set_code="OP06",
                              provenance=Provenance("llm", "b2"))
        assert history.revert_batch(conn, "b1")["reverted"] == 0
        history.revert_batch(conn, "b2")
        assert _override(conn, pid) is None


def test_attach_provenance_and_revert(db):
    with history.connect(db) as conn:
        a, b = _pid(conn, "1"), _pid(conn, "2")
        conn.execute(
            "INSERT INTO canonical_products (game, set_code, product_type, "
            "language, display_name, created_by) "
            "VALUES ('one_piece','OP05','display','en','x','auto')")
        conn.commit()
        cid = conn.execute("SELECT id FROM canonical_products").fetchone()[0]
        history.attach_canonical(conn, a, cid, provenance=PROV)
        history.attach_canonical(conn, b, cid, provenance=PROV)
        assert {c[1] for c in _claims(conn)} == {"canonical_id"}
        history.attach_canonical(conn, b, cid)  # human re-attaches: owns it
        assert [c[0] for c in _claims(conn)] == [a]
        report = history.revert_batch(conn, "b1")
        assert (report["reverted"], report["left_alone"]) == (1, 0)
        row = conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE id = ?", (a,)
        ).fetchone()
        assert tuple(row) == (None, 0)
        assert tuple(conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE id = ?", (b,)
        ).fetchone()) == (cid, 1)


def test_a_human_save_that_resends_an_unchanged_field_keeps_the_machine_claim(db):
    """The review form re-sends all four overrides on every save: fixing only
    the language must not make the machine's set code the curator's."""
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        history.set_overrides(conn, pid, set_code="OP05", provenance=PROV)
        history.set_overrides(conn, pid, set_code="OP05", language="fr")  # human
        assert [c[1] for c in _claims(conn)] == ["set_code_override"]
        assert history.revert_batch(conn, "b1")["reverted"] == 1
        assert _override(conn, pid) is None
        assert _override(conn, pid, "language_override") == "fr"


def test_a_second_machine_attach_reverts_to_the_pre_machine_state(db):
    """b2 re-attaching what b1 attached must inherit b1's ``previous``: reverting
    b2 then returns the listing to where it was before any machine touched it,
    not to b1's choice, locked and unclaimed."""
    with history.connect(db) as conn:
        pid = _pid(conn, "1")
        for code in ("OP05", "OP06"):
            conn.execute(
                "INSERT INTO canonical_products (game, set_code, product_type, "
                "language, display_name, created_by) "
                f"VALUES ('one_piece','{code}','display','en','{code}','auto')")
        conn.commit()
        first, second = [r[0] for r in conn.execute(
            "SELECT id FROM canonical_products ORDER BY id")]
        before = tuple(conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE id = ?", (pid,)
        ).fetchone())
        history.attach_canonical(conn, pid, first, provenance=PROV)
        history.attach_canonical(conn, pid, second, provenance=Provenance("llm", "b2"))
        history.revert_batch(conn, "b2")
        assert tuple(conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE id = ?", (pid,)
        ).fetchone()) == before
        assert _claims(conn) == []


def test_revert_batch_cli_reverts_then_remaps(db, tmp_path, capsys):
    with history.connect(db) as conn:
        history.set_overrides(conn, _pid(conn, "1"), set_code="OP05",
                              provenance=PROV)
    state = db.parent
    assert history.main(["--state-dir", str(state), "--revert-batch", "b1",
                         "--products", str(_registry(tmp_path))]) == 0
    assert "1 restored" in capsys.readouterr().out
    assert history.main(["--state-dir", str(state), "--provenance-report"]) == 0
    assert "No machine-written" in capsys.readouterr().out


# --- migration ---------------------------------------------------------------


def test_migration_six_applies_to_a_populated_v5_database(db):
    conn = sqlite3.connect(str(db))
    conn.execute("DROP TABLE curation_provenance")
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    conn.close()
    with history.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == before
        assert conn.execute(
            "SELECT COUNT(*) FROM curation_provenance").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

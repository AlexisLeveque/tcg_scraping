"""Price-history recorder: schema, change-only writes, backfill, runner hook."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
from scraper import history
from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import _REGISTRY, register
from scraper.runner import run
from scraper.state import StateStore

RATES = {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}

T0 = datetime(2026, 8, 21, 10, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(minutes=5)


def _product(**overrides) -> Product:
    fields = dict(
        id="42",
        name="Display Pokémon EV12",
        url="http://stub/42",
        price="149,90 €",
        availability=Availability.IN_STOCK,
        image_url="http://stub/42.jpg",
        language="fr",
    )
    fields.update(overrides)
    return Product(**fields)


def _saved(product: Product, **snapshot_overrides) -> dict:
    """The ``{id: snapshot}`` mapping the runner persists, for one product."""
    return {product.id: {**product.snapshot(), **snapshot_overrides}}


def _observations(db_path) -> list[sqlite3.Row]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM observations ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def _products(db_path) -> list[sqlite3.Row]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM products ORDER BY id").fetchall()
    finally:
        conn.close()


# --- schema ---------------------------------------------------------------


def test_connect_creates_the_schema_at_the_current_version(tmp_path):
    path = tmp_path / "nested" / "history.db"
    with history.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert version == history.SCHEMA_VERSION == 5
    assert {"products", "observations", "canonical_products",
            "dismissed_lines"} <= tables
    assert path.exists()  # the parent directory was created for us


def test_connect_is_idempotent_on_an_existing_database(tmp_path):
    """Re-opening a current database re-runs no migration and loses no data.

    Load-bearing since v2: its ALTERs are not individually replayable, so a
    re-open that re-ran the ladder would raise rather than merely waste work."""
    path = tmp_path / "history.db"
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [_product()], _saved(_product()), T0, RATES)

    with history.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        rows = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    assert (version, rows) == (history.SCHEMA_VERSION, 1)


def test_connection_context_manager_closes(tmp_path):
    conn = history.connect(tmp_path / "history.db")
    with conn:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


class _FlakyWalConnection:
    """Fails the journal-mode switch ``failures`` times, then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def execute(self, sql: str):
        self.calls += 1
        if self.calls <= self.failures:
            raise sqlite3.OperationalError("database is locked")
        return None


def test_the_wal_pragma_is_retried_because_busy_timeout_cannot_cover_it(monkeypatch):
    """SQLite does not run the busy handler for a journal-mode change, so on a
    fresh file the losers of the 8-way open race get an un-retried "database is
    locked" from this one statement — measured at ~6% of opens, and unchanged by
    ordering busy_timeout in front of it. The retry is what actually covers it."""
    monkeypatch.setattr(history, "_WAL_RETRY_DELAY", 0)
    conn = _FlakyWalConnection(history._WAL_RETRIES - 1)
    history._set_wal(conn)
    assert conn.calls == history._WAL_RETRIES


def test_the_wal_pragma_gives_up_rather_than_spinning(monkeypatch):
    """Bounded on purpose: past a handful of attempts the problem is not
    contention, and a caller that never returns is worse than one that raises."""
    monkeypatch.setattr(history, "_WAL_RETRY_DELAY", 0)
    conn = _FlakyWalConnection(history._WAL_RETRIES + 1)
    with pytest.raises(sqlite3.OperationalError):
        history._set_wal(conn)
    assert conn.calls == history._WAL_RETRIES


def test_a_failed_open_leaks_no_connection(tmp_path, monkeypatch):
    """Every pragma and the migration run inside the try that closes the
    connection. A leak here is invisible until the fleet has run for a while:
    ~40 sites x 288 runs a day, one dangling file handle each."""
    opened: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def spy(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    def boom(_conn):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(history.sqlite3, "connect", spy)
    monkeypatch.setattr(history, "_set_wal", boom)
    with pytest.raises(sqlite3.OperationalError):
        history.connect(tmp_path / "history.db")

    assert opened
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


def test_concurrent_first_open_is_safe(tmp_path):
    """On a fresh box the 8 worker threads open this database within
    milliseconds of each other, all seeing user_version 0 — the migration must
    run once, and the writes must queue instead of failing with "database is
    locked"."""
    path = tmp_path / "history.db"
    errors: list[str] = []

    def worker(n: int) -> None:
        try:
            products = [
                _product(id=f"{n}-{i}", name=f"Booster Pokémon {n}-{i}")
                for i in range(10)
            ]
            saved = {p.id: p.snapshot() for p in products}
            with history.connect(path) as conn:
                history.record_run(conn, f"site{n}", products, saved, T0, RATES)
        except Exception as exc:  # noqa: BLE001 — the point of the test
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(_products(path)) == 80
    assert len(_observations(path)) == 80


# --- record_run -----------------------------------------------------------


def test_first_sighting_writes_product_and_observation(tmp_path):
    path = tmp_path / "history.db"
    product = _product()
    with history.connect(path) as conn:
        counts = history.record_run(
            conn, "stub", [product], _saved(product), T0, RATES
        )

    assert counts == (1, 1)
    (row,) = _products(path)
    assert (row["site"], row["site_product_id"]) == ("stub", "42")
    assert row["name"] == "Display Pokémon EV12"
    assert row["url"] == "http://stub/42"
    # language / image_url are dropped by snapshot(), so they can only come from
    # the live Product — that is why kept is passed at all.
    assert (row["language"], row["image_url"]) == ("fr", "http://stub/42.jpg")
    assert row["first_seen_at"] == row["last_seen_at"] == T0.isoformat()

    (obs,) = _observations(path)
    assert obs["price_raw"] == "149,90 €"
    assert (obs["price_amount"], obs["price_currency"]) == (149.90, "EUR")
    assert obs["price_eur"] == pytest.approx(149.90)
    assert obs["availability"] == "in_stock"
    assert obs["observed_at"] == T0.isoformat()


def test_unchanged_product_writes_no_second_observation(tmp_path):
    """The whole point: ~288 runs a day over a few thousand products must not
    append a row each time."""
    path = tmp_path / "history.db"
    product = _product()
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(
            conn, "stub", [product], _saved(product), T1, RATES
        )

    assert counts == (1, 0)
    assert len(_observations(path)) == 1
    # ...but the site did serve it, so last_seen_at moved on.
    assert _products(path)[0]["last_seen_at"] == T1.isoformat()


def test_price_change_writes_one_observation(tmp_path):
    path = tmp_path / "history.db"
    product = _product()
    cheaper = _product(price="129,90 €")
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(
            conn, "stub", [cheaper], _saved(cheaper), T1, RATES
        )

    assert counts == (1, 1)
    rows = _observations(path)
    assert [r["price_amount"] for r in rows] == [149.90, 129.90]


def test_availability_change_writes_one_observation(tmp_path):
    path = tmp_path / "history.db"
    product = _product()
    sold_out = _product(availability=Availability.OUT_OF_STOCK)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(
            conn, "stub", [sold_out], _saved(sold_out), T1, RATES
        )

    assert counts == (1, 1)
    assert [r["availability"] for r in _observations(path)] == [
        "in_stock", "out_of_stock"
    ]


def test_price_reformat_writes_nothing(tmp_path):
    """A shop can reformat its whole catalogue in one afternoon ("29,90 €" ->
    "29.90 €"). Same amount, same currency: no observation."""
    path = tmp_path / "history.db"
    product = _product(price="29,90 €")
    reformatted = _product(price="29.90 €")
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(
            conn, "stub", [reformatted], _saved(reformatted), T1, RATES
        )

    assert counts == (1, 0)
    assert [r["price_raw"] for r in _observations(path)] == ["29,90 €"]


def test_a_new_fx_rate_alone_writes_nothing(tmp_path):
    """price_eur is deliberately NOT part of the change key: the ECB rate moves
    daily, so keying on it would fabricate a fresh row for every CHF/USD product
    every single day."""
    path = tmp_path / "history.db"
    product = _product(price="120.00 CHF")
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(
            conn, "stub", [product], _saved(product), T1, {**RATES, "CHF": 1.25}
        )

    assert counts == (1, 0)
    (obs,) = _observations(path)
    # And the stored value is still what the price was worth *then*.
    assert obs["price_eur"] == pytest.approx(120.00 * 1.06)


def test_foreign_currency_keeps_its_own_amount_and_currency(tmp_path):
    path = tmp_path / "history.db"
    product = _product(price="120.00 CHF")
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)

    (obs,) = _observations(path)
    assert (obs["price_amount"], obs["price_currency"]) == (120.0, "CHF")
    assert obs["price_eur"] == pytest.approx(127.2)


def test_unparseable_price_keeps_the_raw_string(tmp_path):
    path = tmp_path / "history.db"
    product = _product(price="Prix Bientôt Disponible",
                       availability=Availability.COMING_SOON)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)

    (obs,) = _observations(path)
    assert obs["price_raw"] == "Prix Bientôt Disponible"
    assert obs["price_amount"] is None
    assert obs["price_currency"] is None
    assert obs["price_eur"] is None
    assert obs["availability"] == "coming_soon"


def test_carried_entry_records_but_does_not_advance_last_seen(tmp_path):
    """A product missing from this run is *carried* by the runner (and forced to
    OUT_OF_STOCK on a site that hides sold-out items). We record that — it is the
    sell-out — but last_seen_at means "the site served it", so it must not move.
    Its language/image_url, absent from a snapshot, must survive too."""
    path = tmp_path / "history.db"
    product = _product()
    carried = _saved(product, availability=Availability.OUT_OF_STOCK.value)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
        counts = history.record_run(conn, "stub", [], carried, T1, RATES)

    assert counts == (1, 1)
    row = _products(path)[0]
    assert row["last_seen_at"] == T0.isoformat()
    assert (row["language"], row["image_url"]) == ("fr", "http://stub/42.jpg")
    assert [r["availability"] for r in _observations(path)] == [
        "in_stock", "out_of_stock"
    ]


def test_products_are_scoped_per_site(tmp_path):
    """The same product id at two retailers is two products, two series."""
    path = tmp_path / "history.db"
    product = _product()
    with history.connect(path) as conn:
        history.record_run(conn, "one", [product], _saved(product), T0, RATES)
        history.record_run(conn, "two", [product], _saved(product), T0, RATES)

    assert [r["site"] for r in _products(path)] == ["one", "two"]
    assert len(_observations(path)) == 2


def test_naive_timestamps_are_stored_as_aware_utc(tmp_path):
    path = tmp_path / "history.db"
    product = _product()
    naive = datetime(2026, 8, 21, 12, 0)  # local time, as state's last_run is
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], _saved(product), naive, RATES)

    stored = datetime.fromisoformat(_observations(path)[0]["observed_at"])
    assert stored.tzinfo is not None
    assert stored == naive.astimezone(timezone.utc)


# --- backfill -------------------------------------------------------------


def _write_state(state_dir, site, products, last_run="2026-08-20T09:30:00"):
    StateStore(state_dir)  # creates the directory
    (state_dir / f"{site}.json").write_text(
        json.dumps({"last_run": last_run, "products": products}),
        encoding="utf-8",
    )


def test_backfill_seeds_one_observation_per_snapshot(tmp_path):
    state_dir = tmp_path / "state"
    product = _product()
    _write_state(state_dir, "stub", _saved(product))
    # Side-files must be skipped, not read as a site's product state.
    StateStore(state_dir).mark_attempt("stub")

    path = history.db_path(state_dir)
    assert history.backfill_from_state(path, state_dir, RATES) == (1, 1, 1)

    (row,) = _products(path)
    assert row["site"] == "stub"
    # A naive local last_run, converted to aware UTC.
    assert datetime.fromisoformat(row["first_seen_at"]) == datetime(
        2026, 8, 20, 9, 30
    ).astimezone(timezone.utc)
    (obs,) = _observations(path)
    assert obs["price_amount"] == 149.90


def test_backfill_is_idempotent(tmp_path):
    state_dir = tmp_path / "state"
    _write_state(state_dir, "stub", _saved(_product()))
    path = history.db_path(state_dir)

    history.backfill_from_state(path, state_dir, RATES)
    # Second pass: every product already has history, so the site is skipped
    # whole — the counts are what was *seeded*, not what was looked at.
    assert history.backfill_from_state(path, state_dir, RATES) == (0, 0, 0)
    assert len(_products(path)) == 1
    assert len(_observations(path)) == 1


def test_backfill_skips_unreadable_and_empty_state(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "broken.json").write_text("{not json", encoding="utf-8")
    (state_dir / "empty.json").write_text('{"products": {}}', encoding="utf-8")
    _write_state(state_dir, "good", _saved(_product()))

    path = history.db_path(state_dir)
    assert history.backfill_from_state(path, state_dir, RATES) == (1, 1, 1)


# --- the runner hook ------------------------------------------------------

STUB_NAME = "history_stub"


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    _REGISTRY.pop(STUB_NAME, None)


def _register_stub(products):
    @register
    class _StubScraper(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            yield from products

    return _StubScraper


def _run(tmp_path, monkeypatch, **overrides):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    for key, value in overrides.items():
        monkeypatch.setattr(config, key, value)
    return run(config, sites=[STUB_NAME])


def test_runner_records_history_when_enabled(tmp_path, monkeypatch):
    _register_stub([_product(name="Booster Pokémon EV12", price="5,99 €")])
    _run(tmp_path, monkeypatch, HISTORY_ENABLED=True)

    path = history.db_path(tmp_path)
    assert path.exists()
    (row,) = _products(path)
    assert (row["site"], row["site_product_id"]) == (STUB_NAME, "42")
    (obs,) = _observations(path)
    assert obs["price_amount"] == 5.99
    # No FX network in tests: the fallback table still resolves EUR.
    assert obs["price_eur"] == pytest.approx(5.99)


def test_runner_skips_a_site_that_opts_out_of_history(tmp_path, monkeypatch):
    """record_history = False (a site that is not a shop, e.g. pokecop's
    Amazon invitation links) keeps it off the price website entirely."""
    _register_stub([_product(name="Booster Pokémon EV12", price="5,99 €")])
    monkeypatch.setattr(_REGISTRY[STUB_NAME], "record_history", False)
    _run(tmp_path, monkeypatch, HISTORY_ENABLED=True)

    assert not history.db_path(tmp_path).exists()


def test_runner_writes_nothing_on_a_dry_run(tmp_path, monkeypatch):
    """--dry-run writes no state, and history is state."""
    _register_stub([_product(name="Booster Pokémon EV12")])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "HISTORY_ENABLED", True)
    run(config, sites=[STUB_NAME], dry_run=True)

    assert not history.db_path(tmp_path).exists()


def test_runner_records_nothing_without_the_flag(tmp_path, monkeypatch):
    """A config predating the setting (every SimpleNamespace in the engine
    tests) records nothing at all."""
    _register_stub([_product(name="Booster Pokémon EV12")])
    _run(tmp_path, monkeypatch, HISTORY_ENABLED=False)

    assert not history.db_path(tmp_path).exists()
    monkeypatch.delattr(config, "HISTORY_ENABLED")
    _run(tmp_path, monkeypatch)
    assert not history.db_path(tmp_path).exists()


def test_a_broken_history_write_never_fails_the_scrape(tmp_path, monkeypatch):
    """History is a side-channel nothing reads yet; a working scrape must not be
    reported as failed because of it."""
    _register_stub([_product(name="Booster Pokémon EV12")])

    def _explode(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(history, "connect", _explode)
    result = _run(tmp_path, monkeypatch, HISTORY_ENABLED=True)

    assert result.errors == {}
    assert [r.error for r in result.reports] == [None]


# --- backfilling a database that is already recording --------------------------
# Cron starts recording the moment HISTORY_ENABLED ships; a human gets to the
# backfill afterwards. By then a state file can be *older* than the rows already
# in the database, and replaying it would fabricate a price move.


def test_backfill_skips_a_product_that_already_has_history(tmp_path):
    """A stale state file must not rewrite a series that is already running."""
    db = tmp_path / "history.db"
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    # Live recording has already captured today's price.
    product = _product(price="99,00 €")
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)

    # The state file on disk is three weeks older and says something else.
    (state_dir / "stub.json").write_text(
        json.dumps({
            "last_run": "2026-08-01T09:30:00",
            "products": _saved(_product(price="149,90 €")),
        }),
        encoding="utf-8",
    )

    sites, products, observations = history.backfill_from_state(db, state_dir, RATES)

    assert observations == 0
    rows = _observations(db)
    assert [row["price_amount"] for row in rows] == [99.0]


def test_backfill_then_a_live_run_does_not_invent_a_reversal(tmp_path):
    """The end-to-end shape of the bug the skip prevents: 99 -> 149 -> 99."""
    db = tmp_path / "history.db"
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    product = _product(price="99,00 €")
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)
    (state_dir / "stub.json").write_text(
        json.dumps({
            "last_run": "2026-08-01T09:30:00",
            "products": _saved(_product(price="149,90 €")),
        }),
        encoding="utf-8",
    )
    history.backfill_from_state(db, state_dir, RATES)

    # The next live run sees the same 99,00 € it recorded before.
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T1, RATES)

    assert [row["price_amount"] for row in _observations(db)] == [99.0]


def test_backfill_still_seeds_a_product_with_no_observations_yet(tmp_path):
    """The skip is per product, not per site — a new one is still seeded."""
    db = tmp_path / "history.db"
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    known = _product(id="1", price="99,00 €")
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [known], _saved(known), T0, RATES)
    (state_dir / "stub.json").write_text(
        json.dumps({
            "last_run": "2026-08-01T09:30:00",
            "products": {
                **_saved(_product(id="1", price="149,90 €")),
                **_saved(_product(id="2", price="59,90 €")),
            },
        }),
        encoding="utf-8",
    )

    _, _, observations = history.backfill_from_state(db, state_dir, RATES)

    assert observations == 1
    assert sorted(row["site_product_id"] for row in _products(db)) == ["1", "2"]


def test_backfill_ignores_a_dotfile_even_if_it_looks_like_site_state(tmp_path):
    """The run-level side-files are not per-site product state.

    pathlib's glob matches dotfiles where the shell's does not, so `.fx.json`
    and friends land in the same sweep as the real state files. Today none of
    them carries a `products` key, which is why the shape check alone would
    hide a missing dotfile skip — assert the skip itself.
    """
    db = tmp_path / "history.db"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / ".bogus.json").write_text(
        json.dumps({"last_run": "2026-08-01T09:30:00", "products": _saved(_product())}),
        encoding="utf-8",
    )

    sites, products, observations = history.backfill_from_state(db, state_dir, RATES)

    assert (sites, products, observations) == (0, 0, 0)


# --- resilience ---------------------------------------------------------------


def test_a_non_dict_snapshot_entry_is_ignored(tmp_path):
    db = tmp_path / "history.db"
    product = _product()
    saved = {**_saved(product), "junk": "not a dict"}

    with history.connect(db) as conn:
        products, observations = history.record_run(
            conn, "stub", [product], saved, T0, RATES
        )

    assert (products, observations) == (1, 1)


def test_one_unrecordable_entry_does_not_cost_the_site_its_run(tmp_path):
    """A bad row is skipped; its neighbours are still recorded.

    Without the per-entry guard the whole transaction rolls back — and because
    writes are change-only, a *persistently* malformed snapshot would mean this
    site never records anything again.
    """
    db = tmp_path / "history.db"
    good = _product(id="1")
    # parse_price does raw.lower(); a float price raises inside the entry.
    saved = {**_saved(good), "2": {**_product(id="2").snapshot(), "price": 12.5}}

    with history.connect(db) as conn:
        products, observations = history.record_run(
            conn, "stub", [good], saved, T0, RATES
        )

    assert (products, observations) == (2, 1)
    rows = _observations(db)
    assert len(rows) == 1
    assert rows[0]["price_amount"] == 149.9


def test_a_legacy_snapshot_does_not_blank_a_known_name(tmp_path):
    """An old snapshot predating a field must not overwrite a good value.

    state/ultrajeux.json still holds one written before `url`/`game`/`category`
    existed, with an empty `name`.
    """
    db = tmp_path / "history.db"
    product = _product()
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [product], _saved(product), T0, RATES)

    legacy = {product.id: {"name": "", "price": "149,90 €", "availability": "in_stock"}}
    with history.connect(db) as conn:
        history.record_run(conn, "stub", [], legacy, T1, RATES)

    row = _products(db)[0]
    assert row["name"] == "Display Pokémon EV12"
    assert row["url"] == "http://stub/42"
    assert row["game"] == product.snapshot()["game"]


# --- the migration ladder stays safe to extend --------------------------------


def test_a_pending_migration_is_applied_once_under_concurrency(tmp_path, monkeypatch):
    """Eight threads opening a database that needs a NON-idempotent migration.

    The v1 statements are all `IF NOT EXISTS`, which masks whether the ladder
    actually re-reads user_version *while holding the write lock*. It has to:
    SQLite has no `ADD COLUMN IF NOT EXISTS`, so Phase 2's first ALTER would
    blow up on every thread that lost the race. Stub in exactly that shape.
    """
    db = tmp_path / "history.db"
    with history.connect(db):
        pass                                  # bring it to the current version

    monkeypatch.setattr(
        history, "_MIGRATIONS",
        history._MIGRATIONS + [
            (history.SCHEMA_VERSION + 1,
             ("ALTER TABLE products ADD COLUMN notes TEXT",)),
        ],
    )
    monkeypatch.setattr(history, "SCHEMA_VERSION", history.SCHEMA_VERSION + 1)

    barrier = threading.Barrier(8)
    errors: list[Exception] = []

    def _open():
        barrier.wait()
        try:
            with history.connect(db):
                pass
        except Exception as exc:            # pragma: no cover - the failure case
            errors.append(exc)

    threads = [threading.Thread(target=_open) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    conn = sqlite3.connect(str(db))
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(products)")]
        assert columns.count("notes") == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == history.SCHEMA_VERSION
    finally:
        conn.close()


def test_a_persistently_broken_database_logs_one_traceback_per_site(
    tmp_path, monkeypatch, caplog
):
    """A broken history.db must not shred the log of record.

    It fails for every site of every run: 54 sites x 288 runs x a ~600-byte
    traceback is ~9 MB a day into a log that keeps 6 MB in total, so the whole
    scraper log — including whatever actually went wrong — turns over in hours.
    First failure keeps the traceback; the rest are one line.
    """
    from scraper import runner

    monkeypatch.setattr(runner, "_HISTORY_FAILED", set())

    def _boom(*args, **kwargs):
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(runner.history, "connect", _boom)
    cfg = SimpleNamespace(HISTORY_ENABLED=True)

    with caplog.at_level("WARNING"):
        for _ in range(3):
            runner._record_history("stub", [], {}, cfg, RATES, tmp_path)

    assert len(caplog.records) == 3                      # nothing is swallowed
    assert sum(r.exc_info is not None for r in caplog.records) == 1


# --- backups --------------------------------------------------------------


def _seed(path, n=3):
    """A database with *n* product rows, returned **still open**.

    Closing the last connection checkpoints the WAL back into the main file, so
    a caller testing the WAL behaviour keeps this open on purpose.
    """
    conn = history.connect(path)
    for i in range(n):
        conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game,"
            " first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
            (f"shop{i}", str(i), f"Display {i}", f"http://s/{i}", "pokemon",
             "2026-08-26", "2026-08-26"),
        )
    return conn


def _count(path):
    """Products in the database at *path*, or ``None`` if it will not read."""
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    except sqlite3.DatabaseError:
        return None
    finally:
        conn.close()


def test_backup_writes_a_readable_copy_with_the_same_rows(tmp_path):
    db = tmp_path / "history.db"
    _seed(db, 4).close()

    result = history.backup(db, tmp_path / "backups", today="2026-08-26")

    assert result.path == tmp_path / "backups" / "history-2026-08-26.db"
    assert result.size > 0
    assert _count(result.path) == 4
    conn = sqlite3.connect(str(result.path))
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    assert version == history.SCHEMA_VERSION


def test_backup_captures_wal_content_a_file_copy_would_miss(tmp_path):
    """Why this uses SQLite's backup API and never ``cp``.

    While a writer still holds the database open the committed rows live in the
    ``-wal`` sidecar, not in ``history.db`` — so copying the main file alone
    yields a torn database that is missing rows, or the table itself, and says
    so to nobody.
    """
    db = tmp_path / "history.db"
    writer = _seed(db, 5)  # left open on purpose: nothing checkpoints
    try:
        result = history.backup(db, tmp_path / "backups", today="2026-08-26")
        torn = tmp_path / "torn.db"
        torn.write_bytes(db.read_bytes())  # what `cp history.db` gives you

        assert _count(result.path) == 5
        assert _count(torn) != 5
    finally:
        writer.close()


def test_backup_is_one_self_contained_file(tmp_path):
    """Opening a backup must not scatter WAL sidecars the pruner cannot see."""
    db = tmp_path / "history.db"
    _seed(db, 2).close()

    result = history.backup(db, tmp_path / "backups", today="2026-08-26")

    conn = sqlite3.connect(f"file:{result.path}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        conn.execute("SELECT COUNT(*) FROM products").fetchone()
    finally:
        conn.close()
    assert [p.name for p in result.path.parent.iterdir()] == ["history-2026-08-26.db"]


def test_backup_does_not_write_to_the_live_database(tmp_path):
    db = tmp_path / "history.db"
    _seed(db, 2).close()
    before = db.read_bytes()

    history.backup(db, tmp_path / "backups", today="2026-08-26")

    assert db.read_bytes() == before


def test_backup_twice_on_one_day_overwrites_rather_than_accumulates(tmp_path):
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"

    history.backup(db, dest, today="2026-08-26")
    history.backup(db, dest, today="2026-08-26")

    assert [p.name for p in sorted(dest.glob("*.db"))] == ["history-2026-08-26.db"]


def test_backup_that_fails_midway_leaves_nothing_behind(tmp_path):
    """Temp-file-then-rename: a truncated file sitting at today's name is worse
    than no backup, because it looks like one — and the temp copy goes too."""
    db = tmp_path / "history.db"
    db.write_bytes(b"this is not a database")
    dest = tmp_path / "backups"

    with pytest.raises(sqlite3.DatabaseError):
        history.backup(db, dest, today="2026-08-26")

    assert not (dest / "history-2026-08-26.db").exists()
    assert list(dest.glob(".*.tmp")) == []


def test_backup_prunes_only_what_is_older_than_keep_days(tmp_path):
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    for day in ("2026-06-01", "2026-07-26", "2026-08-20"):
        (dest / f"history-{day}.db").write_bytes(b"old")

    result = history.backup(db, dest, keep_days=30, today="2026-08-26")

    assert [p.name for p in sorted(dest.glob("history-*.db"))] == [
        "history-2026-08-20.db",
        "history-2026-08-26.db",
    ]
    assert [p.name for p in result.pruned] == [
        "history-2026-06-01.db",
        "history-2026-07-26.db",
    ]


def test_backup_never_prunes_a_file_it_does_not_recognise(tmp_path):
    """The directory is the owner's. A pruner that deletes what it cannot parse
    eventually deletes something that mattered."""
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "history-before-the-big-merge.db").write_bytes(b"hand-made")
    (dest / "notes.txt").write_text("keep me")

    history.backup(db, dest, keep_days=1, today="2026-08-26")

    assert (dest / "history-before-the-big-merge.db").exists()
    assert (dest / "notes.txt").exists()


def test_backup_never_prunes_the_copy_it_just_wrote(tmp_path):
    """``--keep-days 0`` must not empty the directory right after a success."""
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"

    result = history.backup(db, dest, keep_days=0, today="2026-08-26")

    assert result.path.exists()


def test_cli_backup_writes_a_copy_and_reports(tmp_path, capsys):
    state = tmp_path / "state"
    state.mkdir()
    _seed(state / "history.db", 3).close()
    dest = tmp_path / "backups"

    code = history.main(
        ["--backup", "--state-dir", str(state), "--backup-dir", str(dest)]
    )

    today = datetime.now().date().isoformat()  # local, as cron sees it
    assert code == 0
    assert _count(dest / f"history-{today}.db") == 3
    assert "Backed up" in capsys.readouterr().out


def test_backup_keep_days_zero_keeps_only_today(tmp_path):
    """``0`` reads as "keep today's copy", never as "retain everything".

    It short-circuited into the latter, so the flag an operator reaches for to
    stop multi-MB copies accumulating did the one thing it looked like it could
    not do.
    """
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "history-2026-08-25.db").write_bytes(b"old")

    result = history.backup(db, dest, keep_days=0, today="2026-08-26")

    assert result.path.exists()
    assert not (dest / "history-2026-08-25.db").exists()
    assert [p.name for p in result.pruned] == ["history-2026-08-25.db"]


def test_backup_survives_a_file_it_cannot_prune(tmp_path, monkeypatch):
    """Retention is housekeeping and may never fail a backup that succeeded.

    The copy is already renamed into place by the time pruning runs, so an
    exception here had cron report a traceback for a backup sitting right
    there on disk.
    """
    db = tmp_path / "history.db"
    _seed(db, 2).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "history-2026-01-01.db").write_bytes(b"old")

    real_unlink = Path.unlink

    def refuse(self, *args, **kwargs):
        if self.name == "history-2026-01-01.db":
            raise PermissionError(self.name)
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse)

    result = history.backup(db, dest, keep_days=30, today="2026-08-26")

    assert _count(result.path) == 2
    assert result.pruned == ()
    assert (dest / "history-2026-01-01.db").exists()


def test_backup_reads_a_path_containing_a_uri_delimiter(tmp_path):
    """A "?" in the path must not truncate the database the URI names.

    Built by f-string, ``file:/a/b?c/history.db?mode=ro`` opens ``/a/b`` — a
    *different*, empty database that copies and integrity-checks perfectly, so
    the backup is written, dated and reported for data it does not contain.
    """
    weird = tmp_path / "état ? #1"
    weird.mkdir()
    db = weird / "history.db"
    _seed(db, 5).close()

    result = history.backup(db, tmp_path / "backups", today="2026-08-26")

    assert _count(result.path) == 5


def test_backup_leaves_a_concurrent_invocations_temporary_file_alone(tmp_path):
    """Two backups on one day must not unlink each other's work in progress.

    With a date-only temp name the second run deleted the first's file out from
    under its open descriptor, and the first died at the rename with a
    FileNotFoundError although nothing was wrong with it.
    """
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    # Another live process's half-written copy: same day, different pid.
    other = dest / f".history-2026-08-26.{os.getpid() + 1}.db.tmp"
    other.write_bytes(b"in flight")

    history.backup(db, dest, today="2026-08-26")

    assert other.exists()


def test_backup_sweeps_a_temporary_file_no_process_can_still_own(tmp_path):
    """A SIGKILL leaves a temp behind; it must not accumulate for ever."""
    db = tmp_path / "history.db"
    _seed(db, 1).close()
    dest = tmp_path / "backups"
    dest.mkdir()
    stale = dest / f".history-2026-08-20.{os.getpid() + 1}.db.tmp"
    stale.write_bytes(b"killed midway")
    old = time.time() - 48 * 3600
    os.utime(stale, (old, old))

    history.backup(db, dest, today="2026-08-26")

    assert not stale.exists()


def test_cli_backup_does_not_swallow_the_steps_it_precedes(tmp_path, capsys):
    """``--backup --reclassify --remap`` is the combination the docs recommend.

    ``--backup`` returned early, so it copied the database and then silently
    did nothing else — exit status 0, indistinguishable from having worked.
    """
    state = tmp_path / "state"
    state.mkdir()
    _seed(state / "history.db", 2).close()
    dest = tmp_path / "backups"

    code = history.main(
        [
            "--backup",
            "--reclassify",
            "--remap",
            "--state-dir",
            str(state),
            "--backup-dir",
            str(dest),
        ]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "Backed up" in out
    assert "Reclassified" in out
    assert "Remapped" in out

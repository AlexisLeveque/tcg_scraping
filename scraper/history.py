"""Price history: every price/availability *change* a product goes through.

``state/<site>.json`` keeps only the **latest** snapshot per product — it is a
dedup key, not a record. Everything that made the last run different is thrown
away, so questions like "what did this display cost last month?" or "how often
does this shop restock?" have no data behind them. This module is the recorder
that starts answering them: one SQLite file, ``state/history.db``, written at
the end of every site's run.

**Nothing reads it yet.** It is deliberately a write-only side-channel: a
failure here is logged and never breaks a scrape (see ``runner._record_history``).

Three decisions carry the design:

* **Change-only writes.** An observation is appended only when the parsed
  ``(price_amount, price_currency, availability)`` differs from that product's
  latest one. The fleet runs ~288×/day over ~11k tracked products;
  writing one row per product per run would be ~3.2M rows a day, essentially all
  of them identical. Writing on change alone gives a few hundred, and the table
  then reads as what actually happened.
* **The comparison never includes ``price_eur``.** The ECB rate moves daily, so
  keying on the converted value would fabricate a fresh observation for every
  CHF/USD product every day — noise indistinguishable from a real price move.
  Formatting churn is excluded for the same reason: ``"29,90 €"`` and
  ``"29.90 €"`` parse to the same amount, and a shop can reformat its whole
  catalogue in one afternoon.
* **``price_eur`` is computed once, at write time.** It is a historical record:
  what that price was worth *then*. Recomputing it later from newer rates would
  silently rewrite the past.

The migrations are driven by ``PRAGMA user_version`` and are ordered, because
later phases add versions on top of live databases. The *ladder* is idempotent —
running it twice ends in the same place — but from version 2 on the individual
statements are not (SQLite has no ``ADD COLUMN IF NOT EXISTS``), so the version
check in :func:`_migrate` is load-bearing rather than belt-and-braces.

Since Phase 2 this module also **classifies**: each product row carries what
:mod:`scraper.classify` derived from its title (set, type, language, pack count),
plus three ``*_override`` columns a human curates. Overrides are never written
here and never overwritten here — :func:`effective` is the single place they are
applied, and it is also the only place the "French unless the title says
otherwise" default lives.

Since Phase 3 it also **groups**: listings that are the same product at different
shops share a row in ``canonical_products``, keyed on
``(game, set_code, product_type, language)``. Grouping is derived data and
deliberately timid — see :func:`canonical_key` — while a human's
:func:`merge` is data, recorded as a tombstone and never rewriting history.

Since schema v4 there is a **second identity route**, for the products that have
no expansion to point at: promos and named lines like One Piece's *Illustration
Box* or Pokémon's *Collection Illustration Premiers Partenaires*.
:mod:`scraper.products` reads a ``product_key`` off those titles, and when a row
has one it *is* the identity — ``set_code`` and ``product_type`` go NULL in the
canonical row, because for these the type is not even stable across shops (the
same Illustration Box Vol.7 is ``coffret``, ``other`` and ``booster`` at three
different retailers). The two routes are exclusive per row and share one table,
whose UNIQUE index now spans all five columns.

Like :mod:`scraper.fx`, this module never imports ``config``: the *filename* is
a constant here and the path is derived from whatever state dir the caller uses
(see :func:`db_path`), so a test pointing at ``tmp_path`` moves the database
with it instead of writing into the real one.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from . import classify, fx
from . import products as product_lines
from .deals import parse_price

logger = logging.getLogger(__name__)

# The database lives in the state dir under this name, beside the other
# run-level side-files (.attempts.json, .timings.json, .fx.json). The *path* is
# never a module- or config-level constant: it is derived from the caller's
# state dir at call time — see the module docstring.
DB_FILENAME = "history.db"

#: Schema version this code writes. Bumped by adding a migration below.
SCHEMA_VERSION = 6

# The columns derived from a product's title. Written on insert, refreshed when
# the title changes or the classifier version moves on, and rewritten wholesale
# by ``--reclassify``.
#
# ``product_key`` comes from :mod:`scraper.products` rather than
# :mod:`scraper.classify`, and it is in this tuple — not one of its own — on
# purpose: it is derived from the same title, on the same trigger, into the same
# row, and it is stamped by the same ``classifier_version``. Two counters over
# one trigger can only drift into a state where half a row is stale.
_DERIVED_COLUMNS = (
    "set_code", "product_type", "cls_language", "pack_count_est", "is_lot",
    "confidence", "product_key", "classifier_version",
)

# The columns a human curates in Phase 5. Nothing in this module ever writes
# them — not ``record_run``, not ``--reclassify`` — which is what makes
# re-deriving 11k rows a safe thing to do at any time.
_OVERRIDE_COLUMNS = (
    "set_code_override", "product_type_override", "language_override",
    "product_key_override",
)

# Ordered, idempotent migrations: ``(version, statements)``. A migration runs
# only when the database's user_version is below its number, and stamps that
# number when it completes, so applying the list to a fresh file and to a live
# one both end at SCHEMA_VERSION having run each step exactly once. The whole
# ladder runs inside one write transaction (see :func:`_migrate`).
#
# Version 1's statements are additionally written IF NOT EXISTS, which made them
# individually replayable. Version 2's ALTERs are not, and cannot be — see the
# note on that migration.
_MIGRATIONS: list[tuple[int, tuple[str, ...]]] = [
    (
        1,
        (
            """
            CREATE TABLE IF NOT EXISTS products (
              id INTEGER PRIMARY KEY,
              site TEXT NOT NULL,
              site_product_id TEXT NOT NULL,
              name TEXT NOT NULL,
              url TEXT NOT NULL,
              game TEXT NOT NULL,
              category TEXT NOT NULL DEFAULT '',
              language TEXT,
              image_url TEXT,
              first_seen_at TEXT NOT NULL,
              last_seen_at TEXT NOT NULL,
              UNIQUE (site, site_product_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS observations (
              id INTEGER PRIMARY KEY,
              product_id INTEGER NOT NULL REFERENCES products(id),
              observed_at TEXT NOT NULL,
              price_raw TEXT,
              price_amount REAL,
              price_currency TEXT,
              price_eur REAL,
              availability TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_obs_product "
            "ON observations(product_id, id)",
        ),
    ),
    (
        2,
        (
            # Phase 2: what scraper/classify.py derives from a product's title,
            # so the same display at two shops can be recognised as one thing.
            #
            # **The first non-idempotent step in this ladder.** SQLite has no
            # ADD COLUMN IF NOT EXISTS, so re-running any of these raises
            # "duplicate column name" rather than shrugging. That is precisely
            # what :func:`_migrate` re-reads ``user_version`` under the write
            # lock for: on a fresh box eight worker threads open this file
            # within milliseconds of each other, and the seven that lose the
            # race must see the winner's schema instead of replaying the DDL.
            # Do not "fix" a duplicate-column error by making these tolerant —
            # the tolerance is the version check, and
            # tests/test_history.py::test_a_pending_migration_is_applied_once_under_concurrency
            # is what keeps it honest.
            "ALTER TABLE products ADD COLUMN set_code TEXT",
            "ALTER TABLE products ADD COLUMN product_type TEXT",
            # ``cls_language``, not ``language``: the v1 ``language`` column
            # already holds the scraper's own hint (BaseScraper.language_hint,
            # a whole-collection assumption). This one is what the *title*
            # said. :func:`effective` is where the two are reconciled.
            "ALTER TABLE products ADD COLUMN cls_language TEXT",
            "ALTER TABLE products ADD COLUMN pack_count_est INTEGER",
            "ALTER TABLE products ADD COLUMN is_lot INTEGER",
            "ALTER TABLE products ADD COLUMN confidence TEXT",
            "ALTER TABLE products ADD COLUMN classifier_version INTEGER",
            # Human curation, landing now and written by nobody until Phase 5.
            # The schema arrives early on purpose: a column added later would
            # need its own migration on a database this one is already about to
            # rewrite in bulk.
            "ALTER TABLE products ADD COLUMN set_code_override TEXT",
            "ALTER TABLE products ADD COLUMN product_type_override TEXT",
            "ALTER TABLE products ADD COLUMN language_override TEXT",
            # The join Phase 3's "same product, 55 shops" board will run.
            "CREATE INDEX IF NOT EXISTS idx_products_classification "
            "ON products(game, set_code, product_type)",
        ),
    ),
    (
        3,
        (
            # Phase 3: canonical products — the grouping that turns 55 rows
            # of "the same ME05 display" into one thing with 55 prices.
            #
            # The UNIQUE key *is* the identity: same game, same set, same
            # type, same language. No pack count, on purpose — half_display /
            # case / booster_box are already distinct types, and the count is
            # the least reliable field the classifier produces.
            #
            # ``merged_into`` is how a human's merge is recorded: the dropped
            # row is tombstoned rather than deleted, so the merge is
            # reversible and every id ever written stays resolvable
            # (:func:`resolve_canonical`).
            """
            CREATE TABLE IF NOT EXISTS canonical_products (
              id INTEGER PRIMARY KEY,
              game TEXT NOT NULL,
              set_code TEXT NOT NULL,
              product_type TEXT NOT NULL,
              language TEXT NOT NULL,
              display_name TEXT NOT NULL,
              created_by TEXT NOT NULL,
              merged_into INTEGER REFERENCES canonical_products(id),
              UNIQUE (game, set_code, product_type, language)
            )
            """,
            # Non-idempotent, exactly like v2's ALTERs — see the note there.
            # A column added with a REFERENCES clause must default to NULL,
            # which is what "not grouped yet" means anyway.
            "ALTER TABLE products ADD COLUMN canonical_id INTEGER "
            "REFERENCES canonical_products(id)",
            # "a human put this product in this group": set by :func:`merge`,
            # and the one thing --remap is not allowed to overrule.
            "ALTER TABLE products ADD COLUMN canonical_locked INTEGER "
            "NOT NULL DEFAULT 0",
            # The join every Phase 4/5 board runs: members of a group.
            "CREATE INDEX IF NOT EXISTS idx_products_canonical "
            "ON products(canonical_id)",
        ),
    ),
    (
        4,
        (
            # Phase 3b: the second identity route. A promo or a named line has
            # no expansion to key on, its ordinal *is* its identity, and its
            # type is not stable across shops — see :mod:`scraper.products`.
            #
            # Non-idempotent like v2 and v3; the version check in
            # :func:`_migrate` is what makes that safe.
            "ALTER TABLE products ADD COLUMN product_key TEXT",
            "ALTER TABLE products ADD COLUMN product_key_override TEXT",
            # The identity key widens to five columns, and ``set_code`` /
            # ``product_type`` become nullable — a line-identified group has
            # neither, and storing '' instead would make "no set" and "a set
            # someone typed as empty" the same value.
            #
            # SQLite cannot widen a UNIQUE table constraint in place, so the
            # table is rebuilt. Three details make the rebuild safe and are not
            # optional:
            #
            # * the new table's self-reference names **itself**
            #   (``canonical_products_v4``), so no statement here ever mentions
            #   a table that does not exist; ``ALTER TABLE ... RENAME TO``
            #   rewrites references to the renamed table, self-references
            #   included, so the final schema reads ``REFERENCES
            #   canonical_products(id)`` exactly as v3 did;
            # * ``products.canonical_id`` dangles between the DROP and the
            #   RENAME, which is why :func:`connect` enables ``foreign_keys``
            #   *after* the migration rather than before it;
            # * every column is copied, ``merged_into`` (the merge tombstones)
            #   included, and ``id`` is copied explicitly so the ids products
            #   already point at keep meaning the same group.
            """
            CREATE TABLE canonical_products_v4 (
              id INTEGER PRIMARY KEY,
              game TEXT NOT NULL,
              set_code TEXT,
              product_type TEXT,
              language TEXT NOT NULL,
              product_key TEXT,
              display_name TEXT NOT NULL,
              created_by TEXT NOT NULL,
              merged_into INTEGER REFERENCES canonical_products_v4(id)
            )
            """,
            """
            INSERT INTO canonical_products_v4
              (id, game, set_code, product_type, language, product_key,
               display_name, created_by, merged_into)
            SELECT id, game, set_code, product_type, language, NULL,
                   display_name, created_by, merged_into
            FROM canonical_products
            """,
            "DROP TABLE canonical_products",
            "ALTER TABLE canonical_products_v4 RENAME TO canonical_products",
            # NULL is distinct from NULL in a SQLite UNIQUE index, so a plain
            # five-column constraint would let one line-identified group be
            # inserted again on every single run. COALESCE is what makes the
            # widened key behave like the four-column one it replaces — and the
            # expression is repeated verbatim in :func:`_canonical_for_key`'s
            # ON CONFLICT target, which must match this index exactly.
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_identity "
            "ON canonical_products(game, COALESCE(set_code, ''), "
            "COALESCE(product_type, ''), language, COALESCE(product_key, ''))",
            "CREATE INDEX IF NOT EXISTS idx_products_product_key "
            "ON products(product_key)",
        ),
    ),
    (
        5,
        (
            # Phase 3c: the discovery board's memory.
            #
            # :mod:`web.discovery` mines the ungrouped catalogue for wording
            # that recurs across shops and proposes it as a product line. Most
            # of what it finds is right; some of it is a character name, an
            # accessory brand, or a set code that belongs in the *other*
            # registry. Seeding a candidate removes it from the board on its
            # own — its listings stop being ungrouped — but **refusing** one has
            # no effect at all, so without this table "ultra pro" sits at the
            # top of page one for ever and the board stops being worth opening.
            #
            # Keyed on the phrase rather than on any row id, because a candidate
            # is recomputed from scratch on every request and has no row to
            # point at. That also means a dismissal survives the listings that
            # produced it: the day a new shop lists the same accessory under the
            # same wording, it stays dismissed.
            """
            CREATE TABLE IF NOT EXISTS dismissed_lines (
              game TEXT NOT NULL,
              alias TEXT NOT NULL,
              dismissed_at TEXT NOT NULL,
              PRIMARY KEY (game, alias)
            )
            """,
        ),
    ),
    (
        6,
        (
            # Provenance for machine-written curation.
            #
            # ``--reclassify`` never rewrites an ``*_override`` and nothing
            # rewrites a locked ``canonical_id``, so a value an LLM pass wrote
            # would be as permanent as a human's - and indistinguishable from
            # one. This side table records, per (product, field), the value a
            # *machine* wrote, what it replaced and which batch it belonged to,
            # so :func:`revert_batch` can take a whole batch back while leaving
            # alone every field a human has since touched (a human write through
            # the normal path deletes the row - the field is theirs now).
            #
            # A side table rather than columns on ``products``: five fields
            # would need five more columns on the hottest table, and "which
            # fields has a machine written" is a question about curation, not
            # about a listing. ``field`` is an ``*_override`` column name, or
            # ``canonical_id`` for an attach (``previous`` then being a small
            # JSON object carrying the id *and* the lock it replaced).
            #
            # Additive and idempotent: a new table, nothing existing altered.
            """
            CREATE TABLE IF NOT EXISTS curation_provenance (
              id INTEGER PRIMARY KEY,
              product_id INTEGER NOT NULL REFERENCES products(id),
              field TEXT NOT NULL,
              value TEXT,
              previous TEXT,
              source TEXT NOT NULL,
              batch TEXT NOT NULL,
              written_at TEXT NOT NULL,
              UNIQUE (product_id, field)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_provenance_batch "
            "ON curation_provenance(batch)",
        ),
    ),
]


def db_path(state_dir) -> Path:
    """Where the history database lives for a given state directory."""
    return Path(state_dir) / DB_FILENAME


class HistoryConnection(sqlite3.Connection):
    """A connection whose ``with`` block owns its whole lifetime.

    A plain :class:`sqlite3.Connection` used as a context manager commits or
    rolls back but stays **open**, which is the wrong shape here: the recorder
    opens a short-lived connection on each of the 8 worker threads, once per
    site per run, and every one of them must be closed again. So ``__exit__``
    commits (or rolls back) *and* closes.

    The consequence, and the only trap: inside this module ``with conn:`` is
    **not** a transaction block — it would close the connection. Transactions are
    opened explicitly with ``BEGIN IMMEDIATE`` instead (the connection runs in
    autocommit mode; see :func:`connect`).
    """

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def connect(path) -> HistoryConnection:
    """Open (creating if needed) the history database at ``path``, migrated.

    Applies the pragmas the fleet needs — WAL so the 8 concurrent site writers
    don't lock each other out of a read, a 5s busy timeout so an overlap waits
    instead of raising — then runs any outstanding migration, and only then
    turns foreign keys on. Idempotent: on an already-current database it only
    reads ``user_version``.

    **The pragma order is load-bearing.** Migration 4 rebuilds
    ``canonical_products``, which means dropping a table ``products`` has a
    foreign key into; with enforcement on that DROP raises rather than
    proceeding, and ``PRAGMA foreign_keys`` is a no-op inside the transaction
    the migration runs in, so it cannot be turned off from there. Enforcement is
    off for the DDL — where every statement is written to leave the schema
    consistent — and on for everything the rest of the process does.

    ``isolation_level=None`` puts the connection in autocommit mode so that
    transactions are opened **here**, explicitly, with ``BEGIN IMMEDIATE``. That
    is what makes concurrent writers safe: an immediate transaction takes the
    write lock up front, where ``busy_timeout`` applies, instead of Python's
    implicit deferred one, which asks for the lock halfway through and gets an
    un-retried "database is locked" when a peer got there first.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path), timeout=5.0, isolation_level=None, factory=HistoryConnection
    )
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        _set_wal(conn)
        _migrate(conn)
        conn.execute("PRAGMA foreign_keys=ON")
    except Exception:
        conn.close()
        raise
    return conn


#: Attempts, and the pause between them, for :func:`_set_wal`. Five × 50 ms is
#: two orders of magnitude longer than the journal switch it is waiting on, and
#: still an order of magnitude under the 5 s ``busy_timeout`` every other
#: statement on this connection gets.
_WAL_RETRIES = 5
_WAL_RETRY_DELAY = 0.05


def _set_wal(conn: sqlite3.Connection) -> None:
    """Switch the file to WAL, retrying the one lock ``busy_timeout`` cannot cover.

    Changing the journal mode needs a lock of its own, and **SQLite does not run
    the busy handler for it** — so on a fresh box, where eight worker threads
    open the file within milliseconds of each other, the losers get an
    un-retried ``database is locked`` from this statement no matter how the
    pragmas are ordered. Measured on a fresh file, 8 threads × 300 trials: ~6-7%
    of opens failed here, and moving ``busy_timeout`` in front of it changed
    nothing. Retrying by hand is what actually covers it.

    Bounded on purpose: the contended window is the few milliseconds one thread
    spends switching the journal, so a handful of short retries either wins or
    the problem is not contention.
    """
    for attempt in range(_WAL_RETRIES):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if attempt == _WAL_RETRIES - 1:
                raise
            time.sleep(_WAL_RETRY_DELAY)


def _schema_version(conn) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring the database up to :data:`SCHEMA_VERSION`, one version at a time.

    The common case — an up-to-date database, ~40 sites × 288 runs a day — is a
    single read of ``user_version`` and no lock at all. Only an actually-pending
    migration takes the write lock, and it re-reads the version once it holds
    it: on a fresh box all 8 worker threads open the file within milliseconds of
    each other, so the losers of that race must see the winner's schema rather
    than replay the DDL on top of it.
    """
    if _schema_version(conn) >= SCHEMA_VERSION:
        return

    conn.execute("BEGIN IMMEDIATE")
    try:
        version = _schema_version(conn)
        for target, statements in _MIGRATIONS:
            if version >= target:
                continue
            for statement in statements:
                conn.execute(statement)
            # PRAGMA takes no bound parameters; target is an int literal from
            # the table above, never user input.
            conn.execute(f"PRAGMA user_version = {int(target)}")
            version = target
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _utc(when: datetime) -> str:
    """Aware-UTC ISO-8601 string. A naive value is read as local time.

    Naive-means-local is exactly the convention of ``state/<site>.json``'s
    ``last_run`` (written with ``datetime.now()``), which the backfill reads.
    """
    if when.tzinfo is None:
        when = when.astimezone()
    return when.astimezone(timezone.utc).isoformat()


def _latest_observation(conn, product_id: int) -> tuple | None:
    """The product's most recent ``(amount, currency, availability)``, or None.

    Ordered by ``id`` rather than ``observed_at``: the id is monotonic per
    product (and indexed together with it), while two observations recorded in
    the same second would tie on the timestamp.
    """
    return conn.execute(
        "SELECT price_amount, price_currency, availability FROM observations "
        "WHERE product_id = ? ORDER BY id DESC LIMIT 1",
        (product_id,),
    ).fetchone()


def _classification_values(
    name: str, game: str, category: str, index, lines=None
) -> tuple:
    """The :data:`_DERIVED_COLUMNS` values for one product, in column order.

    ``lines`` is a :class:`scraper.products.LineIndex` or ``None``. ``None``
    derives no ``product_key``, which means a run whose products registry failed
    to load quietly drops the line-identified rows back into the singletons
    until it is fixed — visible in the log, recoverable with ``--reclassify``,
    and the same shape of degradation a missing ``data/sets.json`` already has.
    """
    result = classify.classify(
        {"name": name, "game": game, "category": category}, index
    )
    line = (
        product_lines.identify({"name": name, "game": game}, lines)
        if lines is not None else None
    )
    return (
        result.set_code,
        result.product_type.value,
        result.language,
        result.pack_count,
        int(result.is_lot),
        result.confidence,
        line.key if line else None,
        classify.CLASSIFIER_VERSION,
    )


def _upsert_product(
    conn,
    site: str,
    site_product_id: str,
    snapshot: dict,
    product,
    stamp: str,
    index=None,
    lines=None,
) -> int:
    """Insert or refresh the product row; return its rowid.

    ``index`` is a :class:`scraper.classify.SetIndex` and ``lines`` a
    :class:`scraper.products.LineIndex`, both loaded once by the caller. When
    ``index`` is ``None`` the derived columns are left exactly as they are — an
    engine test with a ``SimpleNamespace`` config records history without a
    registry, and ``--reclassify`` fills the gap afterwards.

    ``product`` is the live :class:`~scraper.models.Product` this run yielded,
    or ``None`` when the entry was merely *carried* from the previous state.
    That distinction is the whole reason both are passed:

    * ``language`` / ``image_url`` exist only on the Product — ``snapshot()``
      drops them — so a carried entry must not overwrite them with NULL;
    * ``last_seen_at`` means "the site actually served this product on this
      run", so a carried entry must not advance it. On the *first* insert there
      is no earlier value to preserve, so it takes ``stamp`` either way.
    """
    row = conn.execute(
        "SELECT id, last_seen_at, name, game, category, classifier_version "
        "FROM products WHERE site = ? AND site_product_id = ?",
        (site, site_product_id),
    ).fetchone()

    name = snapshot.get("name") or (product.name if product else "")
    url = snapshot.get("url") or (product.url if product else "")
    game = snapshot.get("game") or ""
    category = snapshot.get("category") or ""
    language = product.language if product else None
    image_url = product.image_url if product else None

    if row is None:
        columns = ", ".join(_DERIVED_COLUMNS) if index is not None else ""
        derived = (
            _classification_values(name, game, category, index, lines)
            if index is not None else ()
        )
        placeholders = ", ".join("?" * len(derived))
        cursor = conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, "
            "category, language, image_url, first_seen_at, last_seen_at"
            + (f", {columns}" if derived else "")
            + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?"
            + (f", {placeholders}" if derived else "")
            + ")",
            (site, site_product_id, name, url, game, category, language,
             image_url, stamp, stamp, *derived),
        )
        return int(cursor.lastrowid)

    product_id, last_seen_at = int(row[0]), row[1]
    # NULLIF(?, '') on the text fields: an old snapshot can predate a field
    # entirely (state/ultrajeux.json still holds one written before `url`,
    # `game` and `category` existed), and an empty string from it must not
    # overwrite a good value we already recorded. Same reasoning as the
    # COALESCE on language/image_url, which a *carried* entry simply lacks.
    conn.execute(
        "UPDATE products SET "
        "name = COALESCE(NULLIF(?, ''), name), "
        "url = COALESCE(NULLIF(?, ''), url), "
        "game = COALESCE(NULLIF(?, ''), game), "
        "category = COALESCE(NULLIF(?, ''), category), "
        "language = COALESCE(?, language), "
        "image_url = COALESCE(?, image_url), "
        "last_seen_at = ? WHERE id = ?",
        (name, url, game, category, language, image_url,
         stamp if product is not None else last_seen_at,
         product_id),
    )

    # Re-derive only when something could have changed the answer: the title was
    # edited, or the classifier's rules moved on. ~11k products × 288 runs a day
    # would otherwise re-run the whole rule set 3.2M times to write back exactly
    # what is already there — the same reasoning that makes the observations
    # change-only.
    #
    # Deliberately *not* triggered by a `game` or `category` change, both of
    # which also feed the classifier: they move when a shop re-shelves an item,
    # which is common and almost never changes the derived answer. When one of
    # them does matter, `python -m scraper.history --reclassify` is the fix —
    # it re-derives every row from whatever is currently stored.
    if index is not None:
        effective_name = name or (row[2] or "")
        stale = row[5] != classify.CLASSIFIER_VERSION
        if stale or effective_name != (row[2] or ""):
            assignments = ", ".join(f"{column} = ?" for column in _DERIVED_COLUMNS)
            conn.execute(
                f"UPDATE products SET {assignments} WHERE id = ?",
                (*_classification_values(
                    effective_name,
                    game or (row[3] or ""),
                    category or (row[4] or ""),
                    index,
                    lines,
                ), product_id),
            )
    return product_id


def record_run(
    conn, site: str, kept, saved: dict, now: datetime, rates, index=None,
    lines=None,
) -> tuple[int, int]:
    """Record one site's run. Returns ``(n_products, n_observations)``.

    ``saved`` is the exact ``{**carried, **snapshots}`` mapping the runner
    persists, and it — not ``kept`` — is what gets walked, so history inherits
    the ``absence_means_unavailable`` forced-OUT_OF_STOCK semantics for free: a
    shop that hides sold-out items records the sell-out, because the runner has
    already written it into the carried snapshot.

    ``kept`` is this run's live :class:`~scraper.models.Product` objects, keyed
    back by ``Product.id``. It supplies the two fields a snapshot drops
    (``language``, ``image_url``) and marks which entries were genuinely served
    this run — see :func:`_upsert_product`.

    ``n_products`` counts the entries walked (every product the site is tracking
    right now), ``n_observations`` the rows actually appended — normally a
    handful, since only changes are written.

    One site's run is one ``BEGIN IMMEDIATE`` transaction: it takes the write
    lock up front, so a worker thread that arrives while a peer is writing waits
    out ``busy_timeout`` instead of failing halfway through, and a site lands
    all-or-nothing.
    """
    stamp = _utc(now)
    rates = rates or {"EUR": 1.0}
    live = {p.id: p for p in (kept or [])}

    n_products = 0
    n_observations = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for site_product_id, snapshot in (saved or {}).items():
            if not isinstance(snapshot, dict):
                continue
            n_products += 1
            try:
                n_observations += _record_one(
                    conn, site, str(site_product_id), snapshot, live, stamp,
                    rates, index, lines,
                )
            except Exception:
                # One bad entry must not cost the site its whole run. With
                # change-only writes an aborted transaction means this site
                # records *nothing* until the offending row changes — which,
                # for a persistently malformed snapshot, is never.
                logger.warning(
                    "[%s] skipping unrecordable product %r",
                    site, site_product_id, exc_info=True,
                )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return n_products, n_observations


def _record_one(
    conn, site, site_product_id, snapshot, live, stamp, rates, index=None,
    lines=None,
) -> int:
    """Record one entry; return the number of observations written (0 or 1)."""
    product = live.get(site_product_id)
    product_id = _upsert_product(
        conn, site, site_product_id, snapshot, product, stamp, index, lines
    )
    # Grouping runs where classification runs, and reads the *resolved* values,
    # so a corrected title or a fresh override moves the listing into the right
    # canonical product on the very next run. Never touches a locked row.
    map_canonical(conn, product_id, lines)

    price_raw = snapshot.get("price")
    parsed = parse_price(price_raw)
    amount, currency = parsed if parsed else (None, None)
    availability = snapshot.get("availability") or "unknown"

    latest = _latest_observation(conn, product_id)
    # Deliberately excludes price_eur (the daily rate drifts) and price_raw (a
    # catalogue-wide reformat is not a price change).
    if latest is not None and tuple(latest) == (amount, currency, availability):
        return 0

    conn.execute(
        "INSERT INTO observations (product_id, observed_at, price_raw, "
        "price_amount, price_currency, price_eur, availability) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (product_id, stamp, price_raw, amount, currency,
         fx.to_eur(amount, currency, rates), availability),
    )
    return 1


def _field(row, name):
    """``row[name]`` for a mapping or a :class:`sqlite3.Row`, else ``None``.

    A plain tuple from a bare cursor has no column names, so every lookup
    misses and the caller sees an unclassified row rather than an exception —
    which is the right answer for a reader handed a row it cannot interpret.
    """
    try:
        value = row[name]
    except (IndexError, KeyError, TypeError):
        return None
    return value


class Resolved(NamedTuple):
    """What a product row *actually* is, once curation and defaults are applied."""

    set_code: str | None
    product_type: str | None
    language: str
    language_confidence: str
    #: The :mod:`scraper.products` line identity, when the title names one. When
    #: it is set it *replaces* ``set_code``/``product_type`` as the identity —
    #: see :func:`canonical_key`.
    product_key: str | None = None


def effective(row) -> Resolved:
    """Resolve one ``products`` row's classification for a reader.

    Two rules live here and nowhere else.

    **Overrides always win.** ``set_code_override`` / ``product_type_override`` /
    ``language_override`` / ``product_key_override`` are a human's answer, and a
    human beat the classifier to it. Nothing else in this module writes or
    clears them, so ``--reclassify`` can re-derive all 11k rows without touching
    curation.

    **The "French by default" fallback is applied here, not stored.** The fleet
    scrapes French retailers, which tag *imports* and leave French untagged — so
    an untagged title almost certainly means French. That inference must not be
    written into ``cls_language``: baked into the column it becomes
    indistinguishable from a shop that actually wrote "FR", and the review queue
    then has nothing to review. So the ladder is
    ``override -> title -> scraper hint -> 'fr'``, and the last rung is reported
    as ``low`` confidence — it is a convention, not an observation.

    The scraper hint (``products.language``, from ``BaseScraper.language_hint``)
    sits below the title on purpose but above the default: it is a
    whole-collection assumption, right for a store that only sells Japanese
    imports and wrong for the one title in it tagged ``[FR]``.
    """
    language = _field(row, "language_override")
    confidence = "high"
    if not language:
        language = _field(row, "cls_language")
    if not language:
        language, confidence = _field(row, "language"), "medium"
    if not language:
        language, confidence = "fr", "low"

    return Resolved(
        set_code=_field(row, "set_code_override") or _field(row, "set_code"),
        product_type=(
            _field(row, "product_type_override") or _field(row, "product_type")
        ),
        language=language,
        language_confidence=confidence,
        product_key=(
            _field(row, "product_key_override") or _field(row, "product_key")
        ),
    )



# --- canonical products: the same thing, at 55 shops -------------------------

# A canonical product is one *thing* (a French ME05 display); a ``products`` row
# is one *listing* of it (that display, at ultrajeux, at 149,90 €). The identity
# key is exactly the four fields below — and deliberately **not** a pack count:
# ``half_display`` / ``case`` / ``booster_box`` are already distinct types, and
# the count is the least reliable field the classifier produces.

#: Types that never auto-group. ``single`` and ``accessory`` are not the sealed
#: SKUs a price board compares, and ``other`` is the classifier saying "no idea"
#: — grouping on it would pool every unrecognised title of a set into one row.
#:
#: ``coffret`` is here for a different reason, and it is the one worth reading.
#: The other three are *unclassified*; ``coffret`` is classified and still not a
#: SKU: it is French for "box" and the catalogue hangs a whole gift-box shelf off
#: it. ``Pokémon ME02.5 coffret [FR]`` pools 43 listings across 15 shops that are
#: at least five different products — a 13,90 € mini-tin Pokébox, four ~30 €
#: character coffrets, a 32,90 € sticker collection, a 49,90 € Pin's Deluxe, a
#: 94,90 € Premium Poster Collection and a 126 € pack of three. Unlike ``etb`` or
#: ``display``, whose spread is *price*, a coffret group's spread is **identity**:
#: a cheapest-price board would answer "ME02.5 coffret = 13,90 €" to someone
#: looking at the 94,90 € item. Only 4 of 24 coffret groups were trustworthy
#: (median spread 3.43x, 83% at or above 2x), so all 24 go to the Phase 5 review
#: queue instead — the cheap direction. Re-admitting it needs COFFRET split into
#: finer types (mini-tin / pokébox / premium collection), not a finer key.
#:
#: ``case`` is here for exactly that reason, one shelf up. A case is a carton
#: *of something* and the type records the carton, never the contents, so
#: ``Pokémon ME05 case [FR]`` pooled 5 listings across 3 shops that are at least
#: four different products: 168,00 € of 24 blisters, 264,00 € of 12 tripacks,
#: two cartons of ETBs at 649,99 € and 799,90 €, and 1 229,99 € of displays — a
#: 7.3x spread, the widest thing in the live tail. It was the only case group to
#: reach a third shop; the only other multi-shop one (``One Piece PRB02 case
#: [JP]``, 1.2x) is a carton of 20 displays priced against a carton of 12, so
#: even the *narrow* case group is two products. As with ``coffret`` the spread
#: is identity rather than price, and the same asymmetry decides it: those 151
#: listings go to the Phase 5 queue rather than answering "ME05 case = 168 €" to
#: someone looking at the carton of displays. Re-admitting it needs the contents
#: in the key (a case *of displays* vs a case *of ETBs*), not a looser gate.
#:
#: **The coffret split (classifier v8).** ``coffret`` is now the residual and
#: six kinds were carved out of it. Each was re-admitted only if the price
#: dispersion audit passed for it (max/min of the latest ``price_eur`` over its
#: multi-shop groups, simulated on the 2026-11-27 catalogue):
#:
#: * ``poster_collection`` - refused after review, although its spread passed
#:   (6 multi-shop groups, median 1.74x, max 2.29x): ME02.5 has two poster SKUs
#:   (Mega Lucario / Mega Gardevoir) and they are *not* priced alike (outpost:
#:   74,99 vs 79,99 EUR), the group also caught the pair sold together
#:   (144,99-159,99 EUR) and a multi-product "Pack - 1 Coffret Poster + …" the
#:   lot detector misses, and "Prix mini" filters on orderability - so one
#:   character sold out makes the board quote the other. A spread that passes
#:   is necessary, not sufficient: the kind still has several SKUs per set.
#: * ``pokebox`` - refused: median 1.61x but p90 6.8x, max 16.8x. One Pokebox per
#:   character per set (EV04.5 has Roue-de-Fer, Fort-Ivoire and Dracaufeu), plus
#:   multi-packs ("Pack de 6 Pokebox") at 252 EUR against 15 EUR.
#: * ``premium_collection`` - refused: max 3.4x, and the spread is identity - the
#:   kind pools a 115 EUR figurine collection with a 399 EUR Super Premium, and
#:   Mew / Mewtwo / Metamorph collections of one set.
#: * ``ex_box`` - refused: one box per Pokemon per set (24 listings in ME02.5
#:   alone); those are the product-line route's job.
#: * ``pin_collection`` (median 4.4x) and ``illustration_collection`` (3.2x on
#:   its one multi-shop group) - refused: too few groups, and both span
#:   Deluxe/Collector variants and several volumes.
#:
#: All of them stay admissible on the **line** route, where the registry has
#: already named the SKU (``_LINE_UNGROUPABLE_TYPES`` is unchanged).
_UNGROUPABLE_TYPES = frozenset({
    classify.ProductType.SINGLE.value,
    classify.ProductType.ACCESSORY.value,
    classify.ProductType.MERCH.value,
    classify.ProductType.OTHER.value,
    classify.ProductType.COFFRET.value,
    classify.ProductType.CASE.value,
    # The coffret split (CLASSIFIER_VERSION 8). The type now names a *kind* of
    # box, but every one of the six kinds still has several SKUs per set - a
    # Pokebox per character, a premium collection per figurine, an ex box per
    # Pokemon, a poster collection per Mega - and the key carries no slot for
    # which one. See the dispersion note above; the line route is where these
    # group, because there the registry names the SKU.
    classify.ProductType.POSTER_COLLECTION.value,
    classify.ProductType.POKEBOX.value,
    classify.ProductType.PREMIUM_COLLECTION.value,
    classify.ProductType.PIN_COLLECTION.value,
    classify.ProductType.ILLUSTRATION_COLLECTION.value,
    classify.ProductType.EX_BOX.value,
})

#: Types that never auto-group on the **line** route, where ``product_type`` is
#: not part of the key at all.
#:
#: The exclusion list is different because the question is different. On the set
#: route the type *is* the SKU, and the refused types are the ones that are not
#: a SKU. Here the registry has already named the SKU, so the type only has to
#: answer one thing: "is this listing that product, or something else that
#: mentions it?". The types below all say **something else**, and each has a
#: live example:
#:
#: * ``tripack`` — fantasysphere's "Tri-Pack - 3 Boosters - Collection
#:   Illustration Premiers Partenaires - Série 1" is three boosters *out of* the
#:   coffret, at a third of its price. Every other packaging word is here for
#:   the same reason: a ``display``/``etb``/``blister``/``duopack``… of a line is
#:   a different physical object from the line's own box.
#: * ``case`` — a carton of twelve Illustration Boxes is not an Illustration Box.
#:   The Phase 3 decision, unchanged: the type records the carton and the key
#:   says nothing about what is in it.
#: * ``single`` — fantasysphere lists a PSA-graded "Franky ST01-010 - Premium
#:   Card Collection 25th" card. Grouping it would price a single against the box.
#: * ``accessory`` — onepiece-cards' "Premium Card Collection - Uta ENG + 1 Card
#:   case + 70 sleeves" is the box plus two accessories.
#:
#: What is *not* here is the whole point of the route: ``coffret``, ``other``,
#: ``booster`` and ``deck`` stay groupable, because those four are what the
#: **same** listing is typed as at different shops (Illustration Box Vol.7:
#: ``coffret`` at poke_geek, ``other`` at gamesavenue, ``booster`` at play-in;
#: Best Selection Vol.6: ``deck`` at play-in). Excluding them here would refuse
#: exactly the products this route exists for.
#:
#: The cost is visible and accepted: three real coffret listings are refused
#: because a shop's own title or category mistyped them (gamesavenue's "Game
#: Fest 23/24" reads as a card number, konobacards' Best Selection Vol.6 as an
#: accessory). A refused listing is one click for a human; a tripack in the
#: coffret's price group is a wrong answer nobody sees.
_LINE_UNGROUPABLE_TYPES = frozenset({
    classify.ProductType.SINGLE.value,
    classify.ProductType.ACCESSORY.value,
    classify.ProductType.MERCH.value,
    classify.ProductType.CASE.value,
    classify.ProductType.UPC.value,
    classify.ProductType.ETB.value,
    classify.ProductType.DISPLAY.value,
    classify.ProductType.HALF_DISPLAY.value,
    classify.ProductType.BOOSTER_BOX.value,
    classify.ProductType.DUOPACK.value,
    classify.ProductType.TRIPACK.value,
    classify.ProductType.BOOSTER_BUNDLE.value,
    classify.ProductType.TIN.value,
    classify.ProductType.BLISTER.value,
})

#: What :func:`canonical_key` and :func:`map_canonical` read off a product row.
#: Fetched by name into a dict so :func:`effective` — which indexes by column
#: name — works regardless of the connection's ``row_factory``.
_CANONICAL_COLUMNS = (
    "game", "set_code", "set_code_override", "product_type",
    "product_type_override", "cls_language", "language", "language_override",
    "product_key", "product_key_override",
    "is_lot", "canonical_id", "canonical_locked",
)

_GAME_LABELS = {"pokemon": "Pokémon", "one_piece": "One Piece"}


def _declared_line_type(product_key: str, lines) -> str | None:
    """The type the registry says line ``product_key`` *is*, or ``None``.

    ``lines`` is the :class:`~scraper.products.LineIndex` every caller already
    holds (``record_run`` / ``remap`` / the attach paths) — never re-read here.
    """
    if lines is None:
        return None
    line = getattr(lines, "lines", {}).get(product_key.split("#", 1)[0])
    return getattr(line, "type", None)


def canonical_key(
    row, lines=None
) -> tuple[str, str | None, str | None, str, str | None] | None:
    """The row's identity, or ``None`` for a singleton.

    Two shapes, and exactly one of them per row:
    ``(game, set_code, product_type, language, None)`` — the set route — or
    ``(game, None, None, language, product_key)`` — the line route.

    **The conservatism is the design.** A product only joins a group when all
    four fields are confidently known; everything else stays ungrouped and goes
    to the Phase 5 review queue. The asymmetry is total: a missing group costs a
    human one click, while a wrong group silently corrupts every price
    comparison that touches it and nobody ever finds out. When in doubt, do not
    group.

    So five things must hold, and each of them is a real way the catalogue lies:

    * a **game** — the code index is per game (``EB`` is two different sets);
    * a **set code**, from the override or the classifier. Half the catalogue
      has none, and a guessed code is a wrong merge;
    * a **type** outside :data:`_UNGROUPABLE_TYPES`;
    * ``is_lot`` clear — a bundle of two different products is nobody's
      comparable SKU;
    * a language that was **observed**, not assumed. :func:`effective` reports
      its "French unless the title says otherwise" fallback as ``low``
      confidence precisely so this check can refuse it: taking it would price an
      untagged Japanese 30-booster display against a French 36-booster one.

    **The line route takes precedence, and drops the set and the type.** When
    :mod:`scraper.products` recognised the title, the registry has named the SKU
    outright — which volume of which line — and that statement outranks a set
    code the title also happens to carry. destocktcg tags its "Premiers
    Partenaires - Collection Illustration - Série 1" coffret ``[ME01] [ME02]``,
    which are the expansions of the *boosters inside it*; keyed on the set that
    listing would join the ME01 display's price board. The type goes with it
    because for these products it is not stable across shops at all.

    The rest of the gate is unchanged and deliberately still applies: a lot is
    still refused, a language must still have been observed, and a type that
    names a *different physical object* is still refused — a narrower list here
    (:data:`_LINE_UNGROUPABLE_TYPES`) because the registry has already answered
    the question the wider one exists to protect.

    **A line may declare its own type** (``"type"`` in ``data/products.json``,
    surfaced as ``Line.type`` on the ``lines`` index): a row whose effective type
    *is* the declared one is admitted even when that type is on
    :data:`_LINE_UNGROUPABLE_TYPES` — a Tin Pack Set is a ``tin``, and a ``tin``
    of that line is the product, not something else mentioning it. Every other
    refused type stays refused, and a line without ``type`` behaves as before.
    The key keeps its shape; the type is a gate, not part of the identity.

    Everything is read through :func:`effective`, never off the raw derived
    columns, so a human's ``*_override`` moves the product into the right group
    instead of being ignored.
    """
    resolved = effective(row)

    game = str(_field(row, "game") or "").strip().lower()
    if not game:
        return None
    if _field(row, "is_lot"):
        return None
    if resolved.language_confidence == "low":
        return None
    language = resolved.language.strip().lower()
    product_type = str(resolved.product_type or "").strip().lower()

    product_key = str(resolved.product_key or "").strip()
    if product_key:
        if (
            product_type in _LINE_UNGROUPABLE_TYPES
            and product_type != _declared_line_type(product_key, lines)
        ):
            return None
        return (game, None, None, language, product_key)

    set_code = str(resolved.set_code or "").strip().upper()
    if not set_code:
        return None
    if not product_type or product_type in _UNGROUPABLE_TYPES:
        return None
    return (game, set_code, product_type, language, None)


def canonical_display_name(key, lines=None) -> str:
    """A readable label for a canonical product, derived from its key alone.

    Deliberately **not** taken from a member listing's title (they are
    shop-specific and routinely truncated) nor from ``data/sets.json`` (which is
    edited, and a name written once at creation would then drift out of date).
    Derived from the key it is stable for as long as the key is, and the set's
    human name stays joinable at read time through the registry.

    A line key is the one place a registry is consulted, and only to turn ids
    into words ("OP-ILLUSTRATION-BOX#07" -> "Illustration Box vol. 7"). That is
    a lookup, not a name that can drift: the ids are in the key. ``lines=None``
    — every caller that has no registry to hand — falls back to printing the key
    itself, which is ugly and true, and better than the empty cell the set-only
    format would produce.
    """
    game, set_code, product_type, language, product_key = key
    label = _GAME_LABELS.get(game, game)
    if product_key:
        named = product_lines.describe(product_key, lines) or product_key
        return f"{label} {named} [{language.upper()}]"
    return f"{label} {set_code} {product_type} [{language.upper()}]"


def resolve_canonical(conn, canonical_id, limit: int = 64) -> int | None:
    """Follow ``merged_into`` to the canonical that is actually current.

    Merges chain: A folded into B, then B into C, leaves a product still
    pointing at A resolvable to C. Every read goes through here, which is what
    lets :func:`merge` tombstone instead of delete — and therefore what makes it
    reversible.

    Bounded and cycle-guarded. Neither can happen by construction (:func:`merge`
    resolves both ends before writing, so a tombstone always points at a live
    head), but a corrupt row must not spin a run forever.
    """
    if canonical_id is None:
        return None
    current = int(canonical_id)
    seen = {current}
    for _ in range(limit):
        row = conn.execute(
            "SELECT merged_into FROM canonical_products WHERE id = ?", (current,)
        ).fetchone()
        if row is None or row[0] is None:
            return current
        nxt = int(row[0])
        if nxt in seen:
            logger.warning("canonical merge cycle at %d; stopping there", current)
            return current
        seen.add(nxt)
        current = nxt
    logger.warning(
        "canonical merge chain from %s too long; stopping at %d",
        canonical_id, current,
    )
    return current


def _canonical_for_key(conn, key, lines=None) -> int | None:
    """The live canonical id for ``key``, creating the row if it is new.

    ``ON CONFLICT DO NOTHING`` rather than a read-then-insert: eight worker
    threads record concurrently, and two sites yielding the first two listings
    of a set in the same second must not race into a UNIQUE violation. The
    SELECT afterwards is what returns the id in both cases.

    The result is resolved through any tombstone, so a listing that arrives
    *after* a human merged this key away lands in the group the human chose.
    """
    conn.execute(
        "INSERT INTO canonical_products "
        "(game, set_code, product_type, language, product_key, display_name, "
        "created_by) VALUES (?, ?, ?, ?, ?, ?, 'auto') "
        "ON CONFLICT (game, COALESCE(set_code, ''), COALESCE(product_type, ''), "
        "language, COALESCE(product_key, '')) DO NOTHING",
        (*key, canonical_display_name(key, lines)),
    )
    # ``IS``, not ``=``: three of these five columns are NULL on one route or
    # the other, and ``= NULL`` is never true. SQLite's ``IS`` is null-safe
    # equality, so one statement answers both shapes of key.
    row = conn.execute(
        "SELECT id FROM canonical_products WHERE game IS ? AND set_code IS ? "
        "AND product_type IS ? AND language IS ? AND product_key IS ?",
        key,
    ).fetchone()
    if row is None:
        # Unreachable as long as :func:`canonical_key` keeps refusing empty
        # strings, because that is the one way the INSERT's conflict target
        # (``COALESCE(set_code, '')``) and this SELECT (``set_code IS ?``) can
        # disagree: ``''`` collides with NULL there and matches nothing here, so
        # the row exists and is invisible. Guarded rather than trusted because
        # the alternative is a ``TypeError`` thrown from inside ``record_run``
        # — one site's whole history write lost to a subscript on ``None``.
        # Ungrouped is the honest answer and the review queue is where it lands.
        logger.warning("no canonical row for key %r; leaving it ungrouped", key)
        return None
    return resolve_canonical(conn, int(row[0]))


def map_canonical(conn, product_id: int, lines=None) -> int | None:
    """Put one product in its group. Returns the canonical id, or ``None``.

    Called from :func:`_record_one`, so grouping is maintained exactly where
    classification is — a product that gains a set code (a shop fixed its title,
    a human wrote an override) joins its group on the next run, and one that
    loses it leaves. That costs one indexed lookup per product per run, on a
    path already doing three.

    **A locked row is never touched**: ``canonical_locked`` means a human
    assigned this product, and no amount of re-derivation may overrule that.
    """
    fetched = conn.execute(
        f"SELECT {', '.join(_CANONICAL_COLUMNS)} FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()
    if fetched is None:
        return None
    row = dict(zip(_CANONICAL_COLUMNS, fetched))
    if row["canonical_locked"]:
        return resolve_canonical(conn, row["canonical_id"])

    key = canonical_key(row, lines)
    target = _canonical_for_key(conn, key, lines) if key is not None else None
    if target != row["canonical_id"]:
        conn.execute(
            "UPDATE products SET canonical_id = ? "
            "WHERE id = ? AND canonical_locked = 0",
            (target, product_id),
        )
    return target


def _merged_into_subtree(conn, head: int) -> list[int]:
    """``head`` plus every canonical already tombstoned into it, transitively."""
    found = [head]
    frontier = [head]
    while frontier:
        current = frontier.pop()
        children = [
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM canonical_products WHERE merged_into = ?",
                (current,),
            ).fetchall()
            if int(row[0]) not in found
        ]
        found.extend(children)
        frontier.extend(children)
    return found


def merge(conn, keep: int, drop: int) -> int:
    """Fold canonical ``drop`` into ``keep``. Returns the surviving id.

    The manual half of Phase 3: the grouping is timid on purpose, so a human is
    going to look at two groups that are one product and say so. Three things
    happen, and the third is the interesting one.

    * ``drop``'s members are repointed at ``keep`` and **locked**, so the next
      ``--remap`` cannot quietly undo the decision.
    * ``drop`` is **tombstoned**, not deleted: ``merged_into`` keeps its id
      resolvable forever (:func:`resolve_canonical`), so a stale reference and a
      listing that arrives later carrying ``drop``'s key both land on ``keep``.
    * **Observations do not move.** They hang off ``(site, site_product_id)``,
      which no merge can change, so a merge rewrites no history and is undone by
      clearing ``merged_into`` and the members' locks.

    Both ends are resolved through their own chains first, so merging into an
    already-merged group means what it says and no cycle can be written.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Read *inside* the write transaction, not before it: the existence
        # checks, both chain resolutions and the subtree are what the two
        # UPDATEs below are computed from, and a concurrent writer merging the
        # same groups between the read and the write would leave this one
        # repointing members at a canonical that is itself a tombstone by then.
        # BEGIN IMMEDIATE takes the write lock up front, so the whole
        # read-decide-write is one serialisable unit.
        for canonical_id in (keep, drop):
            if conn.execute(
                "SELECT 1 FROM canonical_products WHERE id = ?", (canonical_id,)
            ).fetchone() is None:
                raise ValueError(f"no canonical product with id {canonical_id}")
        keep_head = resolve_canonical(conn, keep)
        drop_head = resolve_canonical(conn, drop)
        if keep_head == drop_head:
            conn.execute("ROLLBACK")
            return keep_head

        members = _merged_into_subtree(conn, drop_head)
        placeholders = ", ".join("?" * len(members))
        # A human merge decides where these members live: any machine
        # attachment on them is no longer the thing in force.
        conn.execute(
            "DELETE FROM curation_provenance WHERE field = 'canonical_id' AND "
            "product_id IN (SELECT id FROM products "
            f"WHERE canonical_id IN ({placeholders}))",
            tuple(members),
        )
        conn.execute(
            "UPDATE products SET canonical_id = ?, canonical_locked = 1 "
            f"WHERE canonical_id IN ({placeholders})",
            (keep_head, *members),
        )
        conn.execute(
            "UPDATE canonical_products SET merged_into = ? WHERE id = ?",
            (keep_head, drop_head),
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return keep_head


# --- human curation: the write side of the review queue -----------------------
#
# Everything below is what the Phase 5 admin screens call. It lives here, and
# not in ``web/``, for one reason: a mutation that only exists behind an HTTP
# route can only be tested through an HTTP route, and the rules it enforces —
# what a valid set code is, that overrides never touch a derived column, that a
# human's decision outranks the next ``--remap`` — are rules about the database,
# not about the web.

#: The language codes a human may write into ``language_override``.
#:
#: A superset of everything :mod:`scraper.classify` can emit — its ``_LANG_CODES``
#: and ``_LANG_WORDS`` tables produce ``fr/en/jp/kr/cn`` and its flag table adds
#: ``de/it/es`` — because an override that could not express what the classifier
#: already derived would be a curation tool unable to *confirm* a value, and
#: because ``language`` is a quarter of the canonical key: a free-text field
#: there splits one product in two the first time someone types "FR " or "fra".
#: ``tests/test_web_admin.py`` asserts the superset relation, so a language added
#: to the classifier and not here fails CI rather than becoming unwritable.
LANGUAGES = ("fr", "en", "jp", "kr", "cn", "de", "it", "es")

#: The shape a set code may have. Not a membership test against
#: ``data/sets.json``: a human curating a listing routinely knows a set the
#: registry has not been taught yet, and refusing it would make the registry —
#: which is edited by hand — a gate on curation. This only keeps the *key* clean,
#: since whatever is written here becomes a quarter of a ``canonical_products``
#: identity: no spaces, no punctuation beyond the ``.``/``-`` real codes use
#: (``ME02.5``, ``OP15-EB04``), and nothing long enough to be a title someone
#: pasted into the wrong box.
_SET_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,15}$")

#: Distinguishes "leave this override alone" from "clear it". Both are real
#: requests from the same form: a human who fixes only the language must not
#: have their earlier set-code correction wiped by the two empty fields sitting
#: next to it, and a human who mis-typed a code must be able to take it back.
_UNSET = object()


def _clean_set_code(value):
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if not _SET_CODE_RE.match(text):
        raise ValueError(f"code d'extension invalide : {value!r}")
    return text


def _clean_product_type(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text not in {kind.value for kind in classify.ProductType}:
        raise ValueError(f"type de produit inconnu : {value!r}")
    return text


def _clean_language(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text not in LANGUAGES:
        raise ValueError(f"langue inconnue : {value!r}")
    return text


#: The shape a ``product_key`` may have. Like :data:`_SET_CODE_RE` this is a
#: *shape* check and not a membership test against ``data/products.json``: a
#: curator can know a line the registry has not been taught yet, and making the
#: registry a gate on curation is how both stop being edited. What it does
#: enforce is that the string stays a key — the ``#`` separators, no spaces, and
#: nothing long enough to be a pasted title — since it becomes a fifth of a
#: ``canonical_products`` identity.
_PRODUCT_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(#[A-Za-z0-9._-]+){0,3}$")


def _clean_product_key(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > 96 or not _PRODUCT_KEY_RE.match(text):
        raise ValueError(f"clé produit invalide : {value!r}")
    return text


_OVERRIDE_CLEANERS = {
    "set_code_override": _clean_set_code,
    "product_type_override": _clean_product_type,
    "language_override": _clean_language,
    "product_key_override": _clean_product_key,
}


class Provenance(NamedTuple):
    """Who wrote a machine curation, and in which revertible batch."""

    source: str
    batch: str


def _record_provenance(conn, product_id, field, value, previous, provenance,
                       *, holds=_UNSET) -> None:
    """Upsert the one live machine claim on ``(product_id, field)``.

    If a machine claim already stands and the field still holds its value, the
    new claim inherits *its* ``previous``: the state worth restoring is the one
    from before any machine touched the field, not the earlier batch's output.

    ``holds`` is what the field holds right now, in the claim's ``value``
    encoding, when that differs from ``previous``'s — an attach stores ``value``
    as the bare id but ``previous`` as a JSON id+lock pair, so comparing the two
    never matched and a second batch's revert restored the first batch's
    attachment, locked and unclaimed, i.e. permanent.
    """
    existing = conn.execute(
        "SELECT value, previous FROM curation_provenance "
        "WHERE product_id = ? AND field = ?",
        (product_id, field),
    ).fetchone()
    now = previous if holds is _UNSET else holds
    if existing is not None and existing[0] == now:
        previous = existing[1]
    conn.execute(
        "INSERT INTO curation_provenance "
        "(product_id, field, value, previous, source, batch, written_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (product_id, field) DO UPDATE SET value = excluded.value, "
        "previous = excluded.previous, source = excluded.source, "
        "batch = excluded.batch, written_at = excluded.written_at",
        (product_id, field, value, previous, provenance.source,
         provenance.batch, _utc(datetime.now(timezone.utc))),
    )


def _clear_provenance(conn, product_id, fields) -> None:
    """A human wrote these fields: the machine claim on them is void."""
    conn.execute(
        "DELETE FROM curation_provenance WHERE product_id = ? AND field IN "
        f"({', '.join('?' * len(fields))})",
        (product_id, *fields),
    )


def set_overrides(
    conn,
    product_id: int,
    *,
    set_code=_UNSET,
    product_type=_UNSET,
    language=_UNSET,
    product_key=_UNSET,
    lines=None,
    provenance: "Provenance | None" = None,
) -> int | None:
    """Write a human's corrections onto one listing, then regroup it.

    ``provenance`` marks the write as **machine-written** (an LLM-proposed
    override): a ``curation_provenance`` row per field records the value, the
    value it replaced and the batch, so :func:`revert_batch` can undo it. Left
    ``None`` - every human caller - the write *clears* any machine provenance
    on those fields: the human now owns them.

    Returns the canonical id the product ends up in, or ``None`` if it is still
    a singleton — which is the answer the review screen renders, and the reason
    the regrouping happens *here* rather than being left to the next
    ``--remap``: a correction that does not take effect until someone runs a
    command by hand is a correction a curator cannot see the result of.

    Three rules, and each is a way this could quietly go wrong.

    **Only the four ``*_override`` columns are written.** The derived columns
    stay exactly as :mod:`scraper.classify` left them, which is what keeps
    ``--reclassify`` safe to run over a curated database: it rewrites the
    derived half and cannot touch this one. It also keeps the two answers
    distinguishable forever — what the machine thought, and what the human said.

    **An omitted field is not an empty field.** ``set_code=None`` clears the
    override; not passing ``set_code`` leaves it alone. The admin form sends all
    four every time, so without that distinction a curator fixing the language
    would silently erase the set code they wrote yesterday.

    **A locked product keeps its group.** ``canonical_locked`` means a human
    already placed this listing by hand (:func:`merge`, :func:`attach_canonical`),
    and :func:`map_canonical` refuses to move it — so an override here updates
    what the listing *is* without undoing where a human decided it *goes*. Use
    :func:`attach_canonical` with ``None`` to hand it back to the derivation.

    The whole thing is one ``BEGIN IMMEDIATE`` transaction, like :func:`merge`:
    the write and the regrouping it implies must not be visible apart, and cron
    is writing this same file every five minutes.
    """
    values = {
        "set_code_override": set_code,
        "product_type_override": product_type,
        "language_override": language,
        "product_key_override": product_key,
    }
    assignments = {
        column: _OVERRIDE_CLEANERS[column](value)
        for column, value in values.items()
        if value is not _UNSET
    }

    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
            "SELECT 1 FROM products WHERE id = ?", (product_id,)
        ).fetchone() is None:
            raise ValueError(f"no product with id {product_id}")
        if assignments:
            current = conn.execute(
                f"SELECT {', '.join(assignments)} FROM products WHERE id = ?",
                (product_id,),
            ).fetchone()
            if provenance is not None:
                for column, before in zip(assignments, current):
                    _record_provenance(
                        conn, product_id, column, assignments[column], before,
                        provenance,
                    )
            else:
                # Only the fields the human actually *changed* become theirs.
                # The review form re-sends all four overrides on every save, so
                # clearing every field it names would void a machine claim the
                # curator never touched — and make that batch unrevertable.
                changed = tuple(
                    column for column, before in zip(assignments, current)
                    if assignments[column] != before
                )
                if changed:
                    _clear_provenance(conn, product_id, changed)
            columns = ", ".join(f"{name} = ?" for name in assignments)
            conn.execute(
                f"UPDATE products SET {columns} WHERE id = ?",
                (*assignments.values(), product_id),
            )
        target = map_canonical(conn, product_id, lines)
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return target


def attach_canonical(
    conn, product_id: int, canonical_id, lines=None,
    provenance: Provenance | None = None,
) -> int | None:
    """Put one listing in a group by hand — or hand it back to the derivation.

    The manual counterpart of :func:`map_canonical`, and the escape hatch for
    everything :func:`canonical_key` refuses to guess at: a ``case`` or a
    ``coffret`` whose type never auto-groups, a title with no code in it that a
    human recognises anyway, an import nobody tagged. Returns the canonical id
    the listing now belongs to.

    **Attaching locks.** ``canonical_locked`` is set, so the next ``--remap``
    counts the row and skips it instead of pulling it back out into the
    singletons — which it otherwise would on the very next pass, since the
    reason it was ungrouped (no code, an ungroupable type) is still true.

    ``canonical_id=None`` is the undo: it clears the lock and re-derives, which
    is also how a listing locked by a :func:`merge` is released.

    The target is resolved through its tombstone chain first, so attaching to a
    group that was merged away lands on the keeper rather than on a row nothing
    reads.

    ``provenance`` marks a **machine** attachment: a ``canonical_id`` row in
    ``curation_provenance`` keeps the id and lock it replaced, for
    :func:`revert_batch`. Any call without it (a human's attach, or the ``None``
    undo) clears that claim.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
            "SELECT 1 FROM products WHERE id = ?", (product_id,)
        ).fetchone() is None:
            raise ValueError(f"no product with id {product_id}")

        if canonical_id is None:
            conn.execute(
                "UPDATE products SET canonical_locked = 0 WHERE id = ?",
                (product_id,),
            )
            target = map_canonical(conn, product_id, lines)
        else:
            if conn.execute(
                "SELECT 1 FROM canonical_products WHERE id = ?", (canonical_id,)
            ).fetchone() is None:
                raise ValueError(f"no canonical product with id {canonical_id}")
            target = resolve_canonical(conn, canonical_id)
            if provenance is not None:
                before = conn.execute(
                    "SELECT canonical_id, canonical_locked FROM products "
                    "WHERE id = ?", (product_id,),
                ).fetchone()
                _record_provenance(
                    conn, product_id, "canonical_id", str(target),
                    json.dumps({"canonical_id": before[0], "locked": before[1]}),
                    provenance,
                    # A machine attach always locks, so an unlocked row cannot
                    # still be holding an earlier machine claim's value.
                    holds=str(before[0]) if before[1] else None,
                )
            conn.execute(
                "UPDATE products SET canonical_id = ?, canonical_locked = 1 "
                "WHERE id = ?",
                (target, product_id),
            )
        if provenance is None:
            _clear_provenance(conn, product_id, ("canonical_id",))
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return target


def revert_batch(conn, batch: str) -> dict:
    """Take back everything one machine batch wrote. Returns a report dict.

    For each ``curation_provenance`` row of ``batch``: if the field **still
    holds the machine's value**, restore ``previous``; if anything else is there
    (a human or another writer got to it since) leave it alone. Either way the
    provenance row is deleted - the claim is spent. A ``canonical_id`` row
    restores the id *and* the lock it replaced, so a listing a human had locked
    before the machine attached it goes back to that lock rather than to none.

    One ``BEGIN IMMEDIATE`` transaction; idempotent (a second call finds no
    rows). It does **not** regroup - a reverted override changes which group a
    listing belongs in, so the caller runs :func:`remap` afterwards, exactly as
    after ``--reclassify`` (the CLI does).

    The report: ``{"batch", "reverted", "left_alone", "by_field": {field:
    [reverted, left_alone]}, "product_ids": [...reverted...]}``.
    """
    report = {"batch": batch, "reverted": 0, "left_alone": 0,
              "by_field": {}, "product_ids": []}
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            "SELECT id, product_id, field, value, previous "
            "FROM curation_provenance WHERE batch = ? ORDER BY id", (batch,),
        ).fetchall()
        for row_id, product_id, field, value, previous in rows:
            if field == "canonical_id":
                current = conn.execute(
                    "SELECT canonical_id, canonical_locked FROM products "
                    "WHERE id = ?", (product_id,),
                ).fetchone()
                holds = bool(
                    current is not None and current[1]
                    and str(current[0]) == value
                )
                if holds:
                    before = json.loads(previous) if previous else {}
                    conn.execute(
                        "UPDATE products SET canonical_id = ?, "
                        "canonical_locked = ? WHERE id = ?",
                        (before.get("canonical_id"),
                         int(bool(before.get("locked"))), product_id),
                    )
            elif field in _OVERRIDE_COLUMNS:
                cursor = conn.execute(
                    f"UPDATE products SET {field} = ? "
                    f"WHERE id = ? AND {field} IS ?",
                    (previous, product_id, value),
                )
                holds = cursor.rowcount > 0
            else:  # a field this code does not know: never guess a restore
                holds = False
            counts = report["by_field"].setdefault(field, [0, 0])
            if holds:
                report["reverted"] += 1
                counts[0] += 1
                report["product_ids"].append(product_id)
            else:
                report["left_alone"] += 1
                counts[1] += 1
            conn.execute("DELETE FROM curation_provenance WHERE id = ?", (row_id,))
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return report


def provenance_report(conn) -> list[tuple[str, str, str, int]]:
    """Live machine claims as ``(batch, source, field, count)`` rows."""
    return [
        tuple(r) for r in conn.execute(
            "SELECT batch, source, field, COUNT(*) FROM curation_provenance "
            "GROUP BY batch, source, field ORDER BY batch, field"
        ).fetchall()
    ]


# --- the discovery board's memory --------------------------------------------


def dismiss_line(conn, game: str, alias: str, now) -> None:
    """Record that a human has ruled a discovery candidate out. Idempotent.

    The counterpart of seeding: a candidate that *is* a product line leaves the
    board by being added to ``data/products.json`` (its listings stop being
    ungrouped), but one that is a character name or an accessory brand has no
    other way out, and would otherwise head the board for ever.

    ``ON CONFLICT DO NOTHING`` keeps the first ruling's timestamp: dismissing
    twice is the same statement made twice, not a new decision.
    """
    game = str(game or "").strip().lower()
    alias = str(alias or "").strip()
    if not game or not alias:
        raise ValueError("dismiss_line needs a game and an alias")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO dismissed_lines (game, alias, dismissed_at) "
            "VALUES (?, ?, ?) ON CONFLICT (game, alias) DO NOTHING",
            (game, alias, _utc(now)),
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def restore_line(conn, game: str, alias: str) -> bool:
    """Undo one dismissal. ``True`` when a row was actually removed.

    Every refusal on this board is a judgement call made from three example
    titles, so it has to be reversible — the same reason :func:`merge`
    tombstones instead of deleting.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        cursor = conn.execute(
            "DELETE FROM dismissed_lines WHERE game = ? AND alias = ?",
            (str(game or "").strip().lower(), str(alias or "").strip()),
        )
        removed = cursor.rowcount
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return bool(removed)


def dismissed_lines(conn) -> list[tuple[str, str]]:
    """Every ``(game, alias)`` a human has ruled out, oldest first."""
    return [
        (str(row[0]), str(row[1]))
        for row in conn.execute(
            "SELECT game, alias FROM dismissed_lines ORDER BY dismissed_at, alias"
        )
    ]


def remap(conn, lines=None, batch: int = 500) -> tuple[int, int, int]:
    """Regroup every unlocked product. Returns ``(seen, grouped, changed)``.

    The counterpart of :func:`reclassify`, and the escape hatch for the same
    reason: a rule change, a registry edit or a batch of new overrides moves
    which group a row belongs in, and ``record_run`` only revisits the sites it
    scrapes. Idempotent — a second pass reports ``0`` changed.

    **Locked products are counted and skipped**, never rewritten: ``--remap`` is
    derived data catching up, and a human's merge outranks it.
    """
    columns = ", ".join(_CANONICAL_COLUMNS)
    rows = conn.execute(
        f"SELECT id, {columns} FROM products ORDER BY id"
    ).fetchall()

    seen = grouped = changed = 0
    pending: list[tuple] = []
    # A few hundred distinct keys across ~11k rows: resolving each one once
    # keeps the insert-or-get off the per-product path.
    keys: dict[tuple, int] = {}

    def flush():
        if pending:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.executemany(
                    "UPDATE products SET canonical_id = ? "
                    "WHERE id = ? AND canonical_locked = 0",
                    pending,
                )
            except Exception:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            pending.clear()

    for fetched in rows:
        seen += 1
        row = dict(zip(_CANONICAL_COLUMNS, fetched[1:]))
        if row["canonical_locked"]:
            grouped += row["canonical_id"] is not None
            continue
        key = canonical_key(row, lines)
        if key is None:
            target = None
        else:
            if key not in keys:
                keys[key] = _canonical_for_key(conn, key, lines)
            target = keys[key]
        grouped += target is not None
        if target != row["canonical_id"]:
            changed += 1
            pending.append((target, fetched[0]))
            if len(pending) >= batch:
                flush()
    flush()
    return seen, grouped, changed


#: Distinguishes "no product-line registry, and I mean it" from "I forgot".
#: :func:`reclassify` rewrites every derived column, ``product_key`` among them,
#: so a caller that omits the registry does not skip that column — it blanks it,
#: and every line-identified group silently empties on the next
#: :func:`remap`. There is no safe default: ``None`` is a real answer (a box with
#: no ``data/products.json``) and so is a loaded index, and guessing between them
#: is what turned "Reclassifier maintenant" into an un-grouping button.
_LINES_REQUIRED = object()


def reclassify(
    conn, index, lines=_LINES_REQUIRED, batch: int = 500
) -> tuple[int, int]:
    """Re-derive every product's classification. Returns ``(seen, updated)``.

    ``lines`` is **mandatory**, and passing ``None`` is a deliberate statement
    that no product-line registry exists — see :data:`_LINES_REQUIRED`.

    The escape hatch for a rule change: ``record_run`` only re-derives a row
    whose title moved or whose ``classifier_version`` is stale, so a fix to a
    keyword table reaches the 11k rows already recorded only through here (or by
    bumping :data:`scraper.classify.CLASSIFIER_VERSION`, which makes the next
    run do it a site at a time).

    **Idempotent, and it never destroys curation.** Only the derived columns are
    written, and only where a value actually changed, so a second pass reports
    ``0`` updated and the ``*_override`` columns are not so much as named in the
    UPDATE.
    """
    if lines is _LINES_REQUIRED:
        raise ValueError(
            "reclassify() needs an explicit `lines`: omitting it rewrites every "
            "product_key to NULL and un-groups the line products. Pass the "
            "loaded registry, or lines=None to say that is what you mean."
        )
    assignments = ", ".join(f"{column} = ?" for column in _DERIVED_COLUMNS)
    selected = ", ".join(_DERIVED_COLUMNS)
    rows = conn.execute(
        f"SELECT id, name, game, category, {selected} FROM products ORDER BY id"
    ).fetchall()

    seen = updated = 0
    pending: list[tuple] = []

    def flush():
        if pending:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.executemany(
                    f"UPDATE products SET {assignments} WHERE id = ?", pending
                )
            except Exception:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            pending.clear()

    for row in rows:
        seen += 1
        values = _classification_values(
            row[1] or "", row[2] or "", row[3] or "", index, lines
        )
        if tuple(row[4:]) == values:
            continue
        updated += 1
        pending.append((*values, row[0]))
        if len(pending) >= batch:
            flush()
    flush()
    return seen, updated


def _products_with_history(conn, site: str) -> set[str]:
    """Ids of this site's products that already have at least one observation."""
    rows = conn.execute(
        "SELECT p.site_product_id FROM products p WHERE p.site = ? AND EXISTS "
        "(SELECT 1 FROM observations o WHERE o.product_id = p.id)",
        (site,),
    ).fetchall()
    return {str(row[0]) for row in rows}


def backfill_from_state(db_path_, state_dir, rates) -> tuple[int, int, int]:
    """Seed the database from the existing ``state/<site>.json`` files.

    Each snapshot becomes that product's **first** observation, stamped with the
    state file's ``last_run`` (a *naive local* timestamp — converted to aware
    UTC here). Note that makes ``first_seen_at`` an *upper bound* on the first
    sighting, not the sighting itself: it is where that product's series starts,
    not when the shop first listed it.

    Idempotent by construction: it goes through :func:`record_run` with an empty
    ``kept``, so every entry is treated as carried (no ``last_seen_at`` advance)
    and the change-only rule makes a second pass write nothing.

    **A product that already has observations is skipped entirely**, which is
    what makes the backfill safe to run late. Recording starts with cron, and a
    human gets to the backfill afterwards; by then a state file can easily be
    older than the rows already in the database (``philibert`` runs on a 25-35
    min interval and sleeps nights and weekends, a failing site keeps its last
    good file for days). Inserting that snapshot anyway would append a row that
    sorts *last* by id but carries an *older* timestamp — and since the
    change-only comparison reads the newest row by id, the next live run would
    see the stale price, disagree, and append a third row: a "99 → 149 → 99"
    reversal that never happened.

    Returns ``(n_sites, n_products, n_observations)``.
    """
    state_dir = Path(state_dir)
    n_sites = n_products = n_observations = 0
    with connect(db_path_) as conn:
        for path in sorted(state_dir.glob("*.json")):
            # The run-level side-files (.attempts.json, .timings.json, .fx.json)
            # are dotfiles and are not per-site product state. pathlib's glob
            # DOES match them, unlike the shell's.
            if path.name.startswith("."):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                logger.warning("Skipping unreadable state file %s", path)
                continue
            if not isinstance(data, dict):
                continue
            snapshots = data.get("products")
            if not isinstance(snapshots, dict) or not snapshots:
                continue

            recorded = _products_with_history(conn, path.stem)
            snapshots = {
                key: value
                for key, value in snapshots.items()
                if str(key) not in recorded
            }
            if not snapshots:
                continue

            try:
                when = datetime.fromisoformat(str(data.get("last_run")))
            except (TypeError, ValueError):
                # No usable stamp: "now" is the honest answer, and the row is
                # only the starting point of that product's series anyway.
                when = datetime.now(timezone.utc)

            products, observations = record_run(
                conn, path.stem, [], snapshots, when, rates
            )
            n_sites += 1
            n_products += products
            n_observations += observations
    return n_sites, n_products, n_observations


def _lines_registry(override, config):
    """The :class:`scraper.products.LineIndex` for a CLI run, or ``None``.

    ``None`` only when no path is configured at all. A path that is configured
    and unreadable raises, because the alternative is a command that quietly
    blanks every ``product_key`` it touches.
    """
    path = override or getattr(config, "PRODUCTS_REGISTRY_PATH", None)
    return product_lines.load_registry(path) if path else None


# --- keeping a copy ----------------------------------------------------------

#: How long a dated backup is kept. Chosen against what this database holds that
#: is *irreplaceable* — the ``*_override`` columns, ``canonical_locked``, the
#: ``merged_into`` tombstones and the dismissed lines, all of them curated by
#: hand and recorded nowhere else (``state/`` is gitignored). Everything else
#: regenerates from the next scrape, so the window only has to outlast the gap
#: between a mistake and someone noticing it.
BACKUP_KEEP_DAYS = 30

#: The default name stem. A second database backs up through this same function
#: under its own stem (``scraper/collection.py``), which is why every name below
#: is built from a parameter rather than written out: the three things this
#: function gets right — the online-backup API, the read-only source, the
#: verify-then-rename — are exactly the three a copy-pasted second copy would
#: eventually get wrong in only one of them.
BACKUP_PREFIX = "history"


def _backup_re(prefix: str) -> re.Pattern:
    """``<prefix>-YYYY-MM-DD.db``.

    The date is in the *name* rather than left to the file's mtime so that
    pruning reads what a backup **is** instead of when it was last touched — a
    restore that copies a file around must not make it look young. The prefix is
    escaped because it names a file: it is a caller's constant today, and a
    pruner whose pattern can be widened by its own argument is not one to leave
    lying around beside an ``unlink``.
    """
    return re.compile(rf"^{re.escape(prefix)}-(\d{{4}}-\d{{2}}-\d{{2}})\.db$")


class BackupResult(NamedTuple):
    """What :func:`backup` did: where it wrote, how big, and what it removed."""

    path: Path
    size: int
    pruned: tuple[Path, ...]


def backup(
    db: Path,
    dest_dir: Path,
    *,
    keep_days: int = BACKUP_KEEP_DAYS,
    today: str | None = None,
    prefix: str = BACKUP_PREFIX,
) -> BackupResult:
    """Write a consistent copy of *db* into *dest_dir* and prune old ones.

    Three things here are the whole point, and each is a way the obvious version
    is wrong:

    * **SQLite's own online-backup API, never a file copy.** The database runs in
      WAL mode, so the committed state is spread across ``history.db`` and its
      ``-wal`` sidecar; a plain ``cp`` of the first captures a *torn* database
      missing everything since the last checkpoint, and does it silently. The
      backup API takes the same read lock a query does, so it is safe to run
      against the live file while cron is writing to it every five minutes.
    * **The source is opened read-only.** A backup that can write to the thing it
      is backing up is a way to lose data, not a way to keep it. This is the same
      ``mode=ro`` URI :mod:`web.db` uses, and it works for the same reason: a
      read-only connection still writes the ``-shm`` wal-index, which is why
      ``state/`` has to stay writable and is not a contradiction.
    * **The copy is written under a temporary name and renamed into place only
      after it verifies.** A crash midway through otherwise leaves a truncated
      file sitting at today's name, which is worse than no backup at all: it
      looks like one. ``PRAGMA integrity_check`` on the finished copy is what
      turns "we wrote some bytes" into "we wrote a database that opens".

    Re-running on the same day overwrites that day's file rather than adding to
    it, so this is safe to run by hand, from cron, or twice in a row.
    """
    # Local date, not UTC. Everything *inside* the database is UTC and stays
    # that way, but this names a file for the operator's day, and cron runs on
    # the box's clock (Europe/Paris) — the same reasoning as SITE_ACTIVE_HOURS.
    # Under UTC a backup taken at 00:30 local carries yesterday's name and
    # overwrites yesterday's copy, quietly costing a day of retention.
    day = today or datetime.now().date().isoformat()
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / f"{prefix}-{day}.db"
    # The temp name carries the pid, so two invocations on the same day cannot
    # unlink each other's half-written copy out from under an open descriptor —
    # which a date-only name did, killing the *first* run with a bewildering
    # FileNotFoundError at the rename even though nothing was actually wrong.
    tmp = dest_dir / f".{prefix}-{day}.{os.getpid()}.db.tmp"
    _sweep_stale_temps(dest_dir, prefix=prefix)

    try:
        # as_uri() percent-encodes, for the reason web.db spells out: a bare "?"
        # or "#" in the path would otherwise start the URI's query or fragment,
        # and SQLite would happily *create* the truncated name instead. That
        # failure is silent all the way through — the wrong file opens, the copy
        # verifies, and a backup is reported for a database it does not contain.
        source = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
        try:
            target = sqlite3.connect(str(tmp))
            try:
                source.backup(target)
                # The copy inherits WAL mode from the source, which makes it a
                # *three*-file database: anything that later opens it — a
                # verification, a look at last month's prices — leaves `-shm`
                # and `-wal` beside it, and the pruner deliberately only
                # recognises `history-*.db`, so those sidecars would outlive the
                # backup they belong to. A backup wants to be one portable file.
                target.execute("PRAGMA journal_mode=DELETE")
                problem = target.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                target.close()
        finally:
            source.close()
        if problem != "ok":
            raise sqlite3.DatabaseError(
                f"backup of {db} failed integrity_check: {problem}"
            )
    except BaseException:
        # Anything at all — a corrupt source, a full disk, a Ctrl-C — takes the
        # half-written copy with it. Leaving it costs the next run nothing (it
        # clears a stale temp first) but it would accumulate one file per
        # failure in a directory whose whole job is to be trustworthy.
        tmp.unlink(missing_ok=True)
        raise

    tmp.replace(final)
    # Deliberately after the rename *and* outside the failure path above: from
    # here on the backup exists and has verified, so nothing retention does may
    # turn that into a traceback. A root-owned leftover from a restore, or a
    # read-only mount, would otherwise have cron report a successful backup as
    # a failure and an operator go looking for a copy sitting right there.
    return BackupResult(
        final,
        final.stat().st_size,
        _prune_backups(dest_dir, keep_days, day, prefix=prefix),
    )


def _sweep_stale_temps(
    dest_dir: Path, *, older_than_hours: int = 6, prefix: str = BACKUP_PREFIX
) -> None:
    """Remove half-written copies no live invocation can still own.

    ``backup`` unlinks its own temp on any exception, so the only way one
    survives is a kill the process never sees (SIGKILL, power loss) — and those
    would otherwise accumulate one multi-MB file per crash in the directory
    whose whole job is to be trustworthy. The age floor is what keeps this from
    being the very bug the pid suffix fixes: a concurrent backup's temp is
    seconds old (7 MiB copies take well under a second), never hours.
    """
    cutoff = time.time() - older_than_hours * 3600
    for path in dest_dir.glob(f".{prefix}-*.db.tmp"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def _prune_backups(
    dest_dir: Path, keep_days: int, today: str, *, prefix: str = BACKUP_PREFIX
) -> tuple[Path, ...]:
    """Delete dated backups older than *keep_days*, oldest first.

    Two refusals, both in the safe direction. A file whose name this does not
    recognise is **never** deleted — the directory belongs to the owner, and a
    pruner that removes what it cannot parse is a pruner that eventually removes
    something that mattered. And today's copy is never a candidate, whatever
    ``keep_days`` says: that is the only thing standing between a misconfigured
    negative value and a directory emptied the moment after a successful
    backup, which is why it is a separate condition rather than trusting the
    arithmetic to keep today on the right side of the cutoff.

    ``keep_days = 0`` therefore means *keep only today's copy*, which is what
    the flag reads like. It used to short-circuit into "retain everything for
    ever" — the exact opposite — and unbounded growth of multi-MB files is not
    something anyone notices until the disk fills.

    ``prefix`` is the second reason the unrecognised-name refusal matters rather
    than merely being tidy: ``backups/`` holds two databases' copies side by
    side (``history-…`` and ``collection-…``), and each pruner must be blind to
    the other's files. They keep different retentions for different reasons —
    the price history regenerates, a collection does not.
    """
    cutoff = (
        datetime.fromisoformat(today).replace(tzinfo=timezone.utc)
        - timedelta(days=keep_days)
    ).date().isoformat()
    pruned = []
    pattern = _backup_re(prefix)
    for path in sorted(dest_dir.glob(f"{prefix}-*.db")):
        match = pattern.match(path.name)
        if not match or match.group(1) >= cutoff or match.group(1) == today:
            continue
        try:
            path.unlink()
        except OSError as exc:
            logger.warning("could not prune old backup %s: %s", path, exc)
            continue
        pruned.append(path)
    return tuple(pruned)


def main(argv=None) -> int:
    """``python -m scraper.history [--backfill|--reclassify|--remap|--backup]``."""
    import argparse

    import config

    parser = argparse.ArgumentParser(description="Price history database.")
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="seed the database from the existing state/<site>.json snapshots",
    )
    parser.add_argument(
        "--reclassify",
        action="store_true",
        help="re-derive every product's set/type/language (leaves overrides alone)",
    )
    parser.add_argument(
        "--remap",
        action="store_true",
        help="regroup every unlocked product under its canonical product",
    )
    parser.add_argument(
        "--revert-batch",
        metavar="NAME",
        default=None,
        help="undo one machine-curation batch (fields a human has since "
        "touched are left alone), then regroup",
    )
    parser.add_argument(
        "--provenance-report",
        action="store_true",
        help="print the live machine-written curation, counted per batch",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="write a dated copy into --backup-dir and prune old ones",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="where backups live (default: <project>/backups)",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=BACKUP_KEEP_DAYS,
        help=f"prune backups older than this many days (default: {BACKUP_KEEP_DAYS})",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="state directory to use (default: config.STATE_DIR)",
    )
    parser.add_argument(
        "--sets",
        default=None,
        help="set registry to classify against (default: config.SETS_REGISTRY_PATH)",
    )
    parser.add_argument(
        "--products",
        default=None,
        help="product-line registry (default: config.PRODUCTS_REGISTRY_PATH)",
    )
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir) if args.state_dir else Path(config.STATE_DIR)
    path = db_path(state_dir)

    # The three steps run in pipeline order — seed, then derive, then group —
    # and each falls through to the next, so *any* combination of the flags does
    # everything it names. The order is not a preference: backfill_from_state
    # goes through record_run with no set registry, so the rows it writes start
    # unclassified and ungrouped, and --reclassify --remap is what finishes
    # them. Returning early from any one step is what made --backfill --remap
    # regroup an empty database and exit.
    if args.backup:
        # First in the pipeline, and it falls through like every other step. A
        # backup is what you want *before* --reclassify or --remap rewrites 11k
        # rows, and this is where that ordering is expressed — the steps run in
        # the order written here, not the order typed, so there is nothing for a
        # flag order to make ambiguous. It returned early once, which made the
        # one combination the docs recommend, --backup --reclassify --remap,
        # copy the database and then silently do nothing else, exit status 0.
        dest = (
            Path(args.backup_dir)
            if args.backup_dir
            else Path(__file__).resolve().parent.parent / "backups"
        )
        result = backup(path, dest, keep_days=args.keep_days)
        pruned = (
            f", pruned {len(result.pruned)}" if result.pruned else ""
        )
        print(
            f"Backed up {path} -> {result.path} "
            f"({result.size / 1_048_576:.1f} MiB{pruned})"
        )

    if args.backfill:
        rates = fx.get_rates(
            fx.cache_path(state_dir),
            ttl_hours=getattr(config, "FX_TTL_HOURS", 12),
            fallback=getattr(config, "FX_FALLBACK_RATES", None),
        )
        sites, products, observations = backfill_from_state(path, state_dir, rates)
        print(
            f"Backfilled {path}: {sites} site(s), {products} product(s), "
            f"{observations} new observation(s)"
        )

    if args.revert_batch:
        with connect(path) as conn:
            result = revert_batch(conn, args.revert_batch)
        detail = ", ".join(
            f"{field}: {done} reverted/{kept} kept"
            for field, (done, kept) in sorted(result["by_field"].items())
        )
        print(
            f"Reverted batch {args.revert_batch!r}: {result['reverted']} "
            f"restored, {result['left_alone']} left alone"
            + (f" ({detail})" if detail else "")
        )

    if args.provenance_report:
        with connect(path) as conn:
            claims = provenance_report(conn)
        for batch_name, source, field, count in claims:
            print(f"{batch_name}\t{source}\t{field}\t{count}")
        if not claims:
            print("No machine-written curation on record.")

    if args.reclassify:
        registry = args.sets or getattr(config, "SETS_REGISTRY_PATH", None)
        if registry is None:
            print("No set registry configured (config.SETS_REGISTRY_PATH).")
            return 2
        index = classify.load_registry(registry)
        # Both halves are fatal here, and for the same reason: this command
        # rewrites every derived column of every row, so a products.json that is
        # missing *or* unreadable does not leave ``product_key`` alone — it
        # blanks it, and the next --remap empties every line group. Under cron
        # that degradation is recoverable and logged; from a command a human
        # typed it should stop and say so. Symmetrical with the set registry
        # two lines up, which has always refused to run without one.
        products_path = args.products or getattr(
            config, "PRODUCTS_REGISTRY_PATH", None
        )
        if products_path is None:
            print(
                "No product-line registry configured "
                "(config.PRODUCTS_REGISTRY_PATH). Reclassifying without one "
                "would blank every product_key; pass --products to choose it."
            )
            return 2
        lines = _lines_registry(products_path, config)
        with connect(path) as conn:
            seen, updated = reclassify(conn, index, lines)
            histogram = conn.execute(
                "SELECT COALESCE(confidence, 'unclassified'), COUNT(*) "
                "FROM products GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
        breakdown = ", ".join(f"{count} {label}" for label, count in histogram)
        print(
            f"Reclassified {path} (v{classify.CLASSIFIER_VERSION}): "
            f"{seen} product(s) read, {updated} updated — {breakdown}"
        )
        if updated and not args.remap:
            # A changed set code or type changes which canonical product a row
            # belongs to, and nothing here regroups. Say so rather than leaving
            # the grouping quietly a version behind the classification.
            print("Run --remap to regroup the rows whose classification moved.")

    # A reverted batch moves rows between groups, so it always regroups.
    if args.remap or args.revert_batch:
        lines = _lines_registry(args.products, config)
        with connect(path) as conn:
            seen, grouped, changed = remap(conn, lines)
            groups = conn.execute(
                "SELECT COUNT(*) FROM canonical_products WHERE merged_into IS NULL"
            ).fetchone()[0]
            spread = conn.execute(
                "SELECT COUNT(*) FROM (SELECT canonical_id FROM products "
                "WHERE canonical_id IS NOT NULL GROUP BY canonical_id "
                "HAVING COUNT(DISTINCT site) > 1)"
            ).fetchone()[0]
        print(
            f"Remapped {path}: {seen} product(s) read, {grouped} grouped, "
            f"{seen - grouped} singleton(s), {changed} reassigned — "
            f"{groups} canonical product(s), {spread} of them at >1 shop"
        )

    if (args.backup or args.backfill or args.reclassify or args.remap
            or args.revert_batch or args.provenance_report):
        return 0

    with connect(path) as conn:
        products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        observations = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        groups = conn.execute(
            "SELECT COUNT(*) FROM canonical_products WHERE merged_into IS NULL"
        ).fetchone()[0]
    print(
        f"{path}: schema v{version}, {products} product(s), "
        f"{observations} observation(s), {groups} canonical product(s)"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

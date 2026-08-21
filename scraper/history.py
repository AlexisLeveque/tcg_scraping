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

The migrations are driven by ``PRAGMA user_version`` and are idempotent and
ordered, because later phases will add versions 2 and 3 on top of live
databases.

Like :mod:`scraper.fx`, this module never imports ``config``: the *filename* is
a constant here and the path is derived from whatever state dir the caller uses
(see :func:`db_path`), so a test pointing at ``tmp_path`` moves the database
with it instead of writing into the real one.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import fx
from .deals import parse_price

logger = logging.getLogger(__name__)

# The database lives in the state dir under this name, beside the other
# run-level side-files (.attempts.json, .timings.json, .fx.json). The *path* is
# never a module- or config-level constant: it is derived from the caller's
# state dir at call time — see the module docstring.
DB_FILENAME = "history.db"

#: Schema version this code writes. Bumped by adding a migration below.
SCHEMA_VERSION = 1

# Ordered, idempotent migrations: ``(version, statements)``. A migration runs
# only when the database's user_version is below its number, and stamps that
# number when it completes, so applying the list to a fresh file and to a live
# one both end at SCHEMA_VERSION having run each step exactly once. The whole
# ladder runs inside one write transaction (see :func:`_migrate`), and every
# statement is additionally written IF NOT EXISTS: eight worker threads open
# this database at once, and on a fresh box they all arrive at version 0
# together.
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
    instead of raising, foreign keys on — then runs any outstanding migration.
    Idempotent: on an already-current database it only reads ``user_version``.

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
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        _migrate(conn)
    except Exception:
        conn.close()
        raise
    return conn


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


def _upsert_product(
    conn,
    site: str,
    site_product_id: str,
    snapshot: dict,
    product,
    stamp: str,
) -> int:
    """Insert or refresh the product row; return its rowid.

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
        "SELECT id, last_seen_at FROM products "
        "WHERE site = ? AND site_product_id = ?",
        (site, site_product_id),
    ).fetchone()

    name = snapshot.get("name") or (product.name if product else "")
    url = snapshot.get("url") or (product.url if product else "")
    game = snapshot.get("game") or ""
    category = snapshot.get("category") or ""
    language = product.language if product else None
    image_url = product.image_url if product else None

    if row is None:
        cursor = conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, "
            "category, language, image_url, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (site, site_product_id, name, url, game, category, language,
             image_url, stamp, stamp),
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
    return product_id


def record_run(conn, site: str, kept, saved: dict, now: datetime, rates) -> tuple[int, int]:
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
                    conn, site, str(site_product_id), snapshot, live, stamp, rates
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


def _record_one(conn, site, site_product_id, snapshot, live, stamp, rates) -> int:
    """Record one entry; return the number of observations written (0 or 1)."""
    product = live.get(site_product_id)
    product_id = _upsert_product(conn, site, site_product_id, snapshot, product, stamp)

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


def main(argv=None) -> int:
    """``python -m scraper.history [--backfill]`` — seed or inspect the database."""
    import argparse

    import config

    parser = argparse.ArgumentParser(description="Price history database.")
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="seed the database from the existing state/<site>.json snapshots",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="state directory to use (default: config.STATE_DIR)",
    )
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir) if args.state_dir else Path(config.STATE_DIR)
    path = db_path(state_dir)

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
        return 0

    with connect(path) as conn:
        products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        observations = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    print(f"{path}: schema v{version}, {products} product(s), {observations} observation(s)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

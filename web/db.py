"""One read-only SQLite connection per request.

The cron fleet writes ``state/history.db`` every five minutes from eight worker
threads. This app reads the same file at the same time, from a different
process, and must never be the reason a scrape loses an observation. Two things
make that safe, and both live here:

* **The connection is opened read-only**, via SQLite's URI form
  ``file:…?mode=ro``. Not "we promise not to write" — the engine refuses the
  write. A stray ``UPDATE`` in a template helper raises
  ``sqlite3.OperationalError: attempt to write a readonly database`` in
  development rather than corrupting the record months later. (Phase 5's admin
  writes will need their own read-write connection; that is deliberately not
  this one.)
* **WAL is what makes the concurrency free.** :func:`scraper.history.connect`
  put the file in WAL mode, so a reader never blocks the writer and a writer
  never blocks the reader. We still set ``busy_timeout``: WAL removes the
  contention on the data, not the brief exclusive lock a checkpoint takes.

Note that a read-only WAL connection still needs *write permission on the
directory and the ``-shm`` file* — SQLite must map the shared wal-index even to
read. Same user as cron, so this is a non-issue on the box; it is the reason
``immutable=1`` is **not** used, which would let us read a snapshot with no
permissions at all but would also make us blind to everything cron writes after
the connection opens.

The connection is closed at the end of the request. Not pooled: a request costs
a handful of queries measured in tens of milliseconds, and a pool of
long-lived read connections would pin old WAL frames and stop the writer's
checkpoints from ever completing.

**This module owns the *open*, not the whole lifetime.** :func:`connect` turns
every way opening can fail into :class:`DatabaseUnavailable`, and that is as far
as a connection factory can see: a ``sqlite3.Error`` raised later, by a query
inside a route — corruption living in a page deeper than ``sqlite_schema``, or a
``SQLITE_BUSY`` outliving :data:`BUSY_TIMEOUT_MS` while a checkpoint holds the
file — happens after :func:`connect` has returned and cannot be caught here.
That half is covered by an app-wide ``sqlite3.Error`` handler in
:mod:`web.app`, which renders the same 503 page. The two together are what makes
"every way it can fail is a 503" true; either one alone leaves a bare 500.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from scraper import history

#: How long a query waits for a lock before giving up. Same value the recorder
#: uses (:func:`scraper.history.connect`); the only lock a reader can meet in
#: WAL mode is a checkpoint, which is milliseconds.
#:
#: Set twice on purpose, and the second one is redundant: ``sqlite3.connect``'s
#: ``timeout=`` already issues this pragma (measured — ``timeout=5.0`` leaves
#: ``PRAGMA busy_timeout`` reading 5000). The explicit statement stays because
#: it is the one a reader of this file can see, and because it survives someone
#: later dropping the ``timeout=`` keyword. Tests assert the *value*, not the
#: line.
BUSY_TIMEOUT_MS = 5000


class DatabaseUnavailable(RuntimeError):
    """The history database is missing, corrupt, or impossible to open.

    Distinct from "the database is empty": an empty database renders empty
    pages (that is a supported state — before the first backfill the fleet has
    nothing to show), whereas a *missing* file means the app is pointed
    somewhere wrong and should say so instead of pretending there are no
    products.

    "Impossible to open" is not a theoretical third case. A read-only WAL
    connection still has to write the ``-shm`` wal-index, so a state directory
    the server cannot write to fails with "attempt to write a readonly
    database" — which is exactly what a hardened systemd unit
    (``ProtectSystem=strict`` with no ``ReadWritePaths``) produces. That is an
    operator misconfiguration and deserves the 503 page that names it, not a
    stack trace.
    """


def connect(path) -> sqlite3.Connection:
    """Open ``path`` read-only, with the pragmas a reader needs.

    Raises :class:`DatabaseUnavailable` for every way *opening* can fail — the
    file is absent, it is not a database, or the wal-index cannot be mapped — so
    all of them render the 503 page instead of a 500. A query that fails later
    is :mod:`web.app`'s ``sqlite3.Error`` handler's job; see the module
    docstring.

    The missing-file check stays explicit because "pointed at the wrong path"
    deserves its own wording: SQLite in ``mode=ro`` will not create the file,
    which is what we want, since an empty database created next to a mistyped
    path is how a monitoring page ends up cheerfully reporting zero products
    forever.

    **The guard has to cover more than ``sqlite3.connect``.** That call is
    lazy: it allocates a handle and touches no bytes, so a corrupt file and an
    unwritable directory both sail through it and raise on the *first
    statement* instead. So the first statement is issued here, inside the same
    guard, and the connection is closed again when it fails — otherwise a
    broken deployment leaks a file descriptor per request while serving 500s.
    """
    path = Path(path).resolve()
    if not path.exists():
        raise DatabaseUnavailable(f"base de données introuvable : {path}")
    # as_uri() percent-encodes, which matters: a bare "?" or "#" in a path would
    # otherwise be read as the start of the URI's query or fragment.
    uri = f"{path.as_uri()}?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        # Forces the real open: reads the header (a non-SQLite file fails here)
        # and maps the wal-index (an unwritable directory fails here).
        conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise DatabaseUnavailable(f"base de données illisible : {exc}") from exc
    return conn


def connect_write(path):
    """Open ``path`` **read-write**, for the admin screens' one short write.

    Deliberately a second, differently-named function rather than a flag on
    :func:`connect`: the read path must stay impossible to write through, and a
    ``connect(path, write=True)`` is one defaulted argument away from turning
    every page's connection into a writable one.

    This is :func:`scraper.history.connect` — the same opener the fleet uses,
    with the same WAL/busy-timeout/foreign-key pragmas and the same migration
    ladder — and that is the point: the writer and the recorder must not have
    two ideas of what this file is. It returns a
    :class:`scraper.history.HistoryConnection`, whose ``with`` block closes the
    connection as well as committing, and which is in **autocommit** mode: the
    transaction is opened by the ``history`` function being called
    (``BEGIN IMMEDIATE``), so one POST is one short transaction taken at the
    moment of the write, never a lock held open across a template render.

    The existence check is not redundant with :func:`connect`'s. ``history.connect``
    *creates* the file, which is right for a scrape starting on a fresh box and
    exactly wrong here: a mistyped path would otherwise leave the admin happily
    writing overrides into a brand-new empty database beside the real one, and
    the read pages — which refuse to create anything — would go on rendering the
    real one. Same 503 as every other way the database is unavailable.
    """
    resolved = Path(path).resolve()
    if not resolved.exists():
        raise DatabaseUnavailable(f"base de données introuvable : {resolved}")
    try:
        conn = history.connect(resolved)
    except sqlite3.Error as exc:
        raise DatabaseUnavailable(f"base de données illisible : {exc}") from exc
    # The same row factory the read connection uses. A write route reads the
    # edited row back to re-render it, and a bare tuple has no column names —
    # every ``row["id"]`` in a template silently became empty text rather than
    # raising, which is how a confirmation banner ends up saying "annonce  —
    # rattachée au produit 51" with the name and the id missing.
    conn.row_factory = sqlite3.Row
    return conn

"""What I own, what it cost, and what it is worth — ``state/collection.db``.

The fleet answers *"what is for sale, and at what price"*. This module owns the
other half: **what was bought, where the money went, what is still sealed, and
what it is worth today**. The design note it implements is
``docs/collection-plan.md``; this docstring records only what a reader of the
code has to know, and points at the plan for the arguments.

**A database of its own, beside ``history.db`` and not inside it.** The four
reasons are §2 of the plan. The first is the one that shapes this file: every
other durable thing the project keeps regenerates — ``--backfill`` re-seeds the
price history from ``state/*.json``, ``--reclassify`` and ``--remap`` rewrite
whole columns of it — while a collection reconstructs from nothing at all. It is
the only irreplaceable file here, which is why :func:`backup` exists before the
first screen does and why ``docs/collection.md`` asks for a copy off the box.

**Prices are read across a read-only ATTACH, so the writes here are
structurally unable to touch them.** :func:`connect` attaches ``history.db`` as
``h`` with ``?mode=ro``, which is the same trick :mod:`web.db` plays on the read
side and it holds for the same reason: it is not a promise, it is the engine
refusing. Measured on this box (SQLite 3.40.1): a connection whose main database
is writable reads ``h.products`` fine and answers ``attempt to write a readonly
database`` to any ``UPDATE h.…``. That is what lets the valuation ladder below be
one SQL statement spanning both files instead of a hand-rolled join in Python,
without the collection screens ever gaining the ability to corrupt a price.

**The cost: foreign keys do not cross databases.** ``items.canonical_id`` is
therefore an *unconstrained* reference into ``h.canonical_products``, resolved at
read time through :func:`scraper.history.resolve_canonical`'s rule — which every
existing read already does anyway, because :func:`scraper.history.merge`
tombstones instead of deleting. An item pointing at a merged-away group follows
the chain to the keeper; an item pointing at nothing at all is "non lié", a
state the screens are built to show rather than an error.

**Nothing here is derived from a title.** Unlike :mod:`scraper.classify`, which
answers questions about the catalogue and may be re-derived at will, every row in
this file is a fact somebody typed about their own money. Nothing in this module
rewrites one: there is no ``--reclassify`` for a purchase price, and the
denormalised classification columns on ``items`` are a *snapshot taken at attach
time* precisely so a later ``--remap`` moving a canonical group can never rewrite
an accounting record.
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from . import fx, history, models

logger = logging.getLogger(__name__)

#: Beside ``history.db`` in the same state directory. Like there, the *path* is
#: derived from the caller's state dir at call time and is never a module-level
#: constant — see :func:`db_path`.
DB_FILENAME = "collection.db"

#: Schema version this code writes. Bumped by adding a migration below.
SCHEMA_VERSION = 3

#: The name ``history.db`` is attached under. Every cross-database reference in
#: this file is qualified with it, so a query that forgot the attach fails
#: loudly ("no such table: h.products") instead of quietly reading a table of
#: the same name in the collection database.
H = "h"

#: What an owned unit can be. ``vendu`` and ``gradé`` are here in phase A
#: although the screens that produce them are not: the column is a string with
#: no CHECK across a version boundary, and a vocabulary that grows by a
#: migration later is a vocabulary two releases can disagree about.
ITEM_STATES = ("scellé", "ouvert", "vendu", "gradé", "offert", "perdu")

#: Of those, the ones that mean **it is still mine**. Everything else has left
#: the collection, and counting it would have the dashboard claim you own a
#: display you sold last month — in all three columns at once, since it would be
#: money invested, value held *and* replacement cost.
#:
#: The edit form offers all six states from phase A, so this is not a
#: hypothetical: what phase A cannot yet do is say what a sale *brought back*
#: (``sales``, plan §4.3 — phase B). Until it can, the honest thing is to leave
#: the object out of the totals and say how many were left out, rather than to
#: pretend it is still on the shelf.
HELD_STATES = ("scellé", "ouvert", "gradé")

#: Where an order is in its life. The three groupings below are what plan §4.2
#: asks the dashboard to keep apart, and they are **not a partition** — they are
#: three different questions, and one order legitimately answers two of them.
#: What can become of a card that came out of a box. Deliberately shorter than
#: :data:`ITEM_STATES`: a card is never "scellé" or "ouvert" — being out of the
#: wrapper is the only reason it exists as a row — and there is **no "gradée"**,
#: because ``cards.grade`` already says so and two columns that can disagree
#: about the same fact is how a screen comes to show a PSA 10 that is not graded.
CARD_STATES = ("gardée", "vendue", "offerte", "perdue")

#: The card states that still count as owned, and therefore as value. Same rule
#: as :data:`HELD_STATES` one level up, and the same trap it exists to avoid: a
#: card sold out of an opened display must leave the box's value on the day its
#: money enters the realised figure, or the display is worth its chase twice.
HELD_CARD_STATES = ("gardée",)

ORDER_STATUSES = ("commandé", "payé", "expédié", "reçu", "annulé", "remboursé")

#: **Engagé** — ordered and not yet charged. This whole project exists because
#: pre-orders sell out in minutes, and most French shops only take the money at
#: dispatch: an order placed in August for a November release is a commitment,
#: not a purchase, and adding it to "spent" makes a bank statement disagree with
#: the dashboard for three months.
COMMITTED_STATUSES = ("commandé",)

#: **Attendu** — paid for and not yet in the house. Also the list worth opening
#: every week ("what am I still waiting for?"), which is why it is a status
#: grouping rather than a screen-local filter.
AWAITED_STATUSES = ("payé", "expédié")

#: **Dépensé** — the money that actually left, whether the parcel has arrived or
#: not. Overlaps :data:`AWAITED_STATUSES` on purpose: "paid but not received" is
#: both spent *and* awaited, and forcing the two into a partition is how a
#: dashboard ends up under-reporting one of them.
CHARGED_STATUSES = ("payé", "expédié", "reçu")

#: An order that was called off. The money is not spent, not committed and not
#: awaited, and — the part that is easy to miss — **its items never arrived**,
#: so they are not owned either. A cancelled pre-order is a common event rather
#: than an edge case (plan §4.2); without these two, the money stays counted as
#: spent for ever and the dashboard claims a display that never shipped.
DEAD_ORDER_STATUSES = ("annulé", "remboursé")

#: Where a hand-entered price came from. Not free text: the ladder treats all
#: three identically, but "which of these is this number" is the first thing
#: asked of a figure that disagrees with the shop price.
VALUATION_SOURCES = ("cardmarket", "vente_comparable", "manuel")

#: A valuation attaches to a *canonical product* by default and to a single
#: *item* by exception — a damaged box, a graded copy. See plan §3.
VALUATION_SCOPES = ("canonical", "item", "card")

#: How long a hand-entered price counts, and it is deliberately **one** number.
#: It decides three things that must never disagree: whether the valuation ladder
#: uses that rung at all (plan §5, "si ``checked_on`` est plus récent que N
#: jours"), whether ``/collection/objets`` badges the item "prix périmé", and
#: which rows the re-check queue will show. Two constants here is how a total
#: silently made of stale numbers gets a badge saying it is fresh — the same
#: argument that made ``insights.COMPARABLE_WINDOW`` *be* ``app.STALE_AFTER``.
VALUATION_FRESH = timedelta(days=30)

#: How long a dated collection backup is kept, and why it is not
#: :data:`scraper.history.BACKUP_KEEP_DAYS`. That window only has to outlast the
#: gap between a curation mistake and someone noticing it, because everything
#: else in that file regenerates. Nothing in *this* file regenerates, so the
#: window is a year: the failure it has to survive is not a bad edit, it is a
#: disk dying between two off-box copies.
BACKUP_KEEP_DAYS = 365

#: Name stem for :func:`backup`, passed to :func:`scraper.history.backup`. Both
#: databases back up into one ``backups/`` directory and each pruner is blind to
#: the other's files, which is what the stem is for.
BACKUP_PREFIX = "collection"

#: Units one order line may create. A line is one *physical unit* per row (no
#: ``quantity`` column — plan §3), so the form takes a quantity and unfolds it,
#: and a fat-fingered "1000" would otherwise write a thousand rows into the one
#: database that cannot be regenerated. Well above any real carton.
MAX_UNITS_PER_LINE = 200

#: Availability values that make a listing count towards the market floor.
#: **Derived** from the site's single vocabulary, never restated: the floor has
#: to be the same number ``/p/{id}`` prints as "prix mini", or the collection
#: says a display is worth 195,90 € while the product page says 199,00 € and
#: neither page is wrong on its own terms. See CLAUDE.md → "The two price
#: columns are different questions".
ORDERABLE = tuple(sorted(state.value for state in models.ORDERABLE))

_SQL_ORDERABLE = "(" + ", ".join(f"'{value}'" for value in ORDERABLE) + ")"

#: :data:`HELD_CARD_STATES` as a SQL tuple, derived and never restated — the
#: same discipline as ``_SQL_ORDERABLE`` above, for the same reason: widening one
#: copy of a vocabulary is how two screens come to disagree about one number.
_SQL_HELD_CARDS = "(" + ", ".join(f"'{value}'" for value in HELD_CARD_STATES) + ")"


class CollectionError(ValueError):
    """A write this module refused, with a message meant for the person typing.

    Distinct from a ``sqlite3`` error on purpose: everything raised as this is a
    statement about the *data* — an unknown currency, a quantity of zero, a
    valuation with no date — and the screens render it back into the form the
    human is looking at. A ``sqlite3.Error`` is the database being wrong and
    goes to the 503 page instead.
    """


def db_path(state_dir) -> Path:
    """Where the collection database lives for a given state directory."""
    return Path(state_dir) / DB_FILENAME


# --- schema ------------------------------------------------------------------

# Ordered, idempotent migrations, in the shape :mod:`scraper.history` uses and
# for the same reasons: ``PRAGMA user_version``, one write transaction, each step
# stamping its number. Copied rather than a bare ``CREATE TABLE IF NOT EXISTS``
# at startup because the *second* migration is the one that has to be right, and
# a ladder that starts existing at version 2 has no version-1 rung to have been
# tested against. Three rungs now, and migration 3 is why: it rebuilds two tables
# holding real money to widen their CHECKs, which is not something to attempt on
# a schema whose history was never exercised.
#
# Only steps 2 and 3 are non-idempotent (SQLite has no ADD COLUMN IF NOT EXISTS,
# and a rebuild is a DROP), which is exactly what ``_migrate``'s re-read of
# ``user_version`` under the write lock is for. Do not make them "tolerant".
_MIGRATIONS: list[tuple[int, tuple[str, ...]]] = [
    (
        1,
        (
            # --- the money that leaves ------------------------------------
            """
            CREATE TABLE IF NOT EXISTS orders (
              id INTEGER PRIMARY KEY,
              placed_on TEXT NOT NULL,
              site TEXT,
              shop_label TEXT NOT NULL DEFAULT '',
              external_ref TEXT,
              currency TEXT NOT NULL DEFAULT 'EUR',
              items_total REAL,
              shipping REAL NOT NULL DEFAULT 0,
              fees REAL NOT NULL DEFAULT 0,
              discount REAL NOT NULL DEFAULT 0,
              total REAL NOT NULL,
              total_eur REAL,
              status TEXT NOT NULL DEFAULT 'reçu',
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            )
            """,
            # --- one physical unit ----------------------------------------
            #
            # No ``quantity`` column, and that is the plan's §3 decision rather
            # than an oversight: four displays bought together diverge — one is
            # opened, one is sold, two are kept — and every design that starts
            # with a count ends up implementing a split. ``lot_key`` is what
            # keeps them recognisable as one purchase afterwards.
            #
            # game/set_code/product_type/language are **denormalised on
            # purpose**. An item that is not attached to a canonical group is
            # then still filterable and groupable ("how much do I hold in
            # ME05?"), and a ``--remap`` that moves a group can never rewrite an
            # accounting row.
            """
            CREATE TABLE IF NOT EXISTS items (
              id INTEGER PRIMARY KEY,
              order_id INTEGER REFERENCES orders(id),
              lot_key TEXT NOT NULL,
              label TEXT NOT NULL,
              canonical_id INTEGER,
              listing_id INTEGER,
              game TEXT,
              set_code TEXT,
              product_type TEXT,
              language TEXT,
              currency TEXT NOT NULL DEFAULT 'EUR',
              unit_cost REAL,
              unit_cost_eur REAL,
              state TEXT NOT NULL DEFAULT 'scellé',
              acquired_on TEXT,
              opened_on TEXT,
              storage TEXT NOT NULL DEFAULT '',
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            )
            """,
            # --- a price somebody typed -----------------------------------
            #
            # The CHECK is what keeps the two scopes from ever both being set,
            # which would make "which valuation applies to this item" a question
            # with two answers. Market valuations are **never** stored here:
            # they are a query over observations, computed on demand, for the
            # reason /boutiques materialises nothing.
            """
            CREATE TABLE IF NOT EXISTS valuations (
              id INTEGER PRIMARY KEY,
              scope TEXT NOT NULL,
              canonical_id INTEGER,
              item_id INTEGER REFERENCES items(id),
              source TEXT NOT NULL,
              amount REAL NOT NULL,
              currency TEXT NOT NULL,
              amount_eur REAL,
              checked_on TEXT NOT NULL,
              url TEXT,
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              CHECK (
                (scope = 'canonical'
                   AND canonical_id IS NOT NULL AND item_id IS NULL)
                OR (scope = 'item'
                   AND item_id IS NOT NULL AND canonical_id IS NULL)
              )
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_items_order ON items(order_id)",
            "CREATE INDEX IF NOT EXISTS idx_items_lot ON items(lot_key)",
            "CREATE INDEX IF NOT EXISTS idx_items_canonical "
            "ON items(canonical_id)",
            # The ladder reads the newest valuation per target, so both indexes
            # carry the ordering columns: one row per item per screen render,
            # and this is the join that runs for every one of them.
            "CREATE INDEX IF NOT EXISTS idx_val_item "
            "ON valuations(item_id, checked_on DESC, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_val_canonical "
            "ON valuations(canonical_id, checked_on DESC, id DESC)",
        ),
    ),
    (
        2,
        (
            # --- the money that comes back --------------------------------
            #
            # Phase B. Without this table the portfolio total goes wrong on the
            # day of the first sale: phase A already drops a ``vendu`` object
            # out of every column (it is not owned any more), so the cost of it
            # left the books with nothing recording what came in exchange.
            #
            # **One sale per unit, enforced.** ``items`` is one row per physical
            # object, so selling one twice is not a thing that can happen; a
            # UNIQUE index says so rather than a comment, and it is also what
            # makes a double-submitted form harmless.
            #
            # ``state_before`` is what makes deleting a mistyped sale safe.
            # Recording one flips the item to ``vendu``, and without remembering
            # what it was — sealed? already opened? — the undo has to guess, and
            # would quietly turn every un-sold object into a sealed one.
            #
            # No ``card_id`` yet. Plan §3 shapes this row as ``item_id|card_id``,
            # but ``cards`` is phase C and will need a migration of its own to
            # create; a nullable column referencing a table that does not exist
            # is not a schema landed early, it is one that cannot be checked.
            """
            CREATE TABLE IF NOT EXISTS sales (
              id INTEGER PRIMARY KEY,
              item_id INTEGER NOT NULL REFERENCES items(id),
              sold_on TEXT NOT NULL,
              channel TEXT NOT NULL DEFAULT '',
              currency TEXT NOT NULL DEFAULT 'EUR',
              gross REAL NOT NULL,
              fees REAL NOT NULL DEFAULT 0,
              shipping_paid REAL NOT NULL DEFAULT 0,
              net REAL NOT NULL,
              net_eur REAL,
              state_before TEXT NOT NULL DEFAULT '',
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_item ON sales(item_id)",
            "CREATE INDEX IF NOT EXISTS idx_sales_sold_on ON sales(sold_on DESC)",
        ),
    ),
    (
        3,
        (
            # --- what came out of the box ---------------------------------
            #
            # Phase C, and plan §4.4's whole point: **the cost of a container
            # does not get spread over its cards.** The display stays the unit
            # of cost and the cards are its *product*, so an opened box is worth
            # what came out of it rather than what a sealed one sells for. That
            # is the report the plan says the request describes without naming —
            # "this display cost 189 €, it returned 240 € of cards", repeated
            # over ten displays, which answers *open it or keep it sealed?* with
            # its owner's own data instead of a forum's opinion.
            #
            # **The bulk line lives in this table, not beside it**, and it is
            # what decides whether the feature is used for three years or three
            # weeks: nobody types 200 cards after every display, and everybody
            # will type the four chases and "the rest: ~190 cards, about 8 €".
            # One table means the opening report is one query over one
            # population rather than a sum of two things that can disagree.
            #
            # ``quantity`` exists **only** for that line, and the CHECK says so.
            # ``items`` has no quantity column because physical units diverge —
            # one opened, one sold, two kept — and a notable card diverges the
            # same way, so it is one row apiece. The bulk line is the one thing
            # here that by definition cannot diverge: it is the undifferentiated
            # remainder, valued as a lump. Enforcing the split in the schema is
            # what keeps ``quantity`` from quietly becoming a second way to
            # record cards, which is the design ``items`` already refused.
            #
            # And **one bulk line per item**, by unique index: "the rest" is
            # singular. Two remainders on one opening is two answers to "what
            # else came out", and they would silently double-count. Splitting it
            # later is a dropped index; un-double-counting a year of openings is
            # not.
            """
            CREATE TABLE IF NOT EXISTS cards (
              id INTEGER PRIMARY KEY,
              item_id INTEGER NOT NULL REFERENCES items(id),
              is_bulk INTEGER NOT NULL DEFAULT 0,
              quantity INTEGER NOT NULL DEFAULT 1,
              name TEXT NOT NULL DEFAULT '',
              set_code TEXT,
              number TEXT,
              language TEXT,
              variant TEXT NOT NULL DEFAULT '',
              grade TEXT,
              grading_cost REAL NOT NULL DEFAULT 0,
              state TEXT NOT NULL DEFAULT 'gardée',
              cardmarket_url TEXT,
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              CHECK (is_bulk IN (0, 1)),
              CHECK (quantity >= 0),
              CHECK (grading_cost >= 0),
              CHECK (
                (is_bulk = 0 AND quantity = 1 AND name <> '')
                OR (is_bulk = 1 AND grade IS NULL AND grading_cost = 0)
              )
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_cards_item ON cards(item_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_bulk "
            "ON cards(item_id) WHERE is_bulk = 1",
            # --- a card is a third thing a price can be typed about --------
            #
            # Rebuilt rather than ALTERed, because the widening this needs is to
            # the CHECK — SQLite cannot alter one, and adding ``card_id`` alone
            # would leave every ``scope = 'card'`` row failing a constraint that
            # names only two scopes.
            #
            # A card price is a ``valuations`` row and **not** a column on
            # ``cards``, for the reason the rest of this project keeps one
            # vocabulary in one place. Plan §4.5 says card valuation is 100%
            # manual and §4.6 says a manual price rots; putting card prices in
            # their own column would mean a second freshness rule, a second
            # ``checked_on``, and a re-check queue that has to union two tables
            # and will one day union them differently. Here a card price is the
            # same kind of fact as a box price, ages by the same constant, and
            # carries the same ``source``/``url`` — which is exactly what plan
            # §4.7 asks for, a Cardmarket link found once and typed back.
            """
            CREATE TABLE IF NOT EXISTS valuations_v3 (
              id INTEGER PRIMARY KEY,
              scope TEXT NOT NULL,
              canonical_id INTEGER,
              item_id INTEGER REFERENCES items(id),
              card_id INTEGER REFERENCES cards(id),
              source TEXT NOT NULL,
              amount REAL NOT NULL,
              currency TEXT NOT NULL,
              amount_eur REAL,
              checked_on TEXT NOT NULL,
              url TEXT,
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              CHECK (
                (scope = 'canonical'
                   AND canonical_id IS NOT NULL
                   AND item_id IS NULL AND card_id IS NULL)
                OR (scope = 'item'
                   AND item_id IS NOT NULL
                   AND canonical_id IS NULL AND card_id IS NULL)
                OR (scope = 'card'
                   AND card_id IS NOT NULL
                   AND canonical_id IS NULL AND item_id IS NULL)
              )
            )
            """,
            """
            INSERT INTO valuations_v3
              (id, scope, canonical_id, item_id, card_id, source, amount,
               currency, amount_eur, checked_on, url, note, created_at)
            SELECT id, scope, canonical_id, item_id, NULL, source, amount,
                   currency, amount_eur, checked_on, url, note, created_at
            FROM valuations
            """,
            "DROP TABLE valuations",
            "ALTER TABLE valuations_v3 RENAME TO valuations",
            "CREATE INDEX IF NOT EXISTS idx_val_item "
            "ON valuations(item_id, checked_on DESC, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_val_canonical "
            "ON valuations(canonical_id, checked_on DESC, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_val_card "
            "ON valuations(card_id, checked_on DESC, id DESC)",
            # --- and a third thing that can be sold ------------------------
            #
            # The column migration 2 deliberately did not write. Plan §3 shapes
            # a sale as ``item_id|card_id`` and phase B left it at ``item_id``,
            # on the grounds that a nullable column pointing at a table that
            # does not exist is a schema nobody can check. ``cards`` exists two
            # statements up, so it arrives here, as promised.
            #
            # Selling the chase card out of an opened display is the obvious
            # thing to do with it, and without this column the money it returned
            # would have nowhere to land — the same hole phase B opened and
            # closed one level up.
            #
            # ``item_id`` stops being NOT NULL, so the one-sale-per-thing rule
            # becomes two **partial** unique indexes rather than one plain
            # index. A plain UNIQUE would have worked by accident (SQLite counts
            # NULLs as distinct) and would have said something untrue about what
            # is being enforced.
            """
            CREATE TABLE IF NOT EXISTS sales_v3 (
              id INTEGER PRIMARY KEY,
              item_id INTEGER REFERENCES items(id),
              card_id INTEGER REFERENCES cards(id),
              sold_on TEXT NOT NULL,
              channel TEXT NOT NULL DEFAULT '',
              currency TEXT NOT NULL DEFAULT 'EUR',
              gross REAL NOT NULL,
              fees REAL NOT NULL DEFAULT 0,
              shipping_paid REAL NOT NULL DEFAULT 0,
              net REAL NOT NULL,
              net_eur REAL,
              state_before TEXT NOT NULL DEFAULT '',
              note TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              CHECK (
                (item_id IS NOT NULL AND card_id IS NULL)
                OR (card_id IS NOT NULL AND item_id IS NULL)
              )
            )
            """,
            """
            INSERT INTO sales_v3
              (id, item_id, card_id, sold_on, channel, currency, gross, fees,
               shipping_paid, net, net_eur, state_before, note, created_at)
            SELECT id, item_id, NULL, sold_on, channel, currency, gross, fees,
                   shipping_paid, net, net_eur, state_before, note, created_at
            FROM sales
            """,
            "DROP TABLE sales",
            "ALTER TABLE sales_v3 RENAME TO sales",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_item "
            "ON sales(item_id) WHERE item_id IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_card "
            "ON sales(card_id) WHERE card_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_sales_sold_on ON sales(sold_on DESC)",
        ),
    ),
]


class CollectionConnection(sqlite3.Connection):
    """A connection whose ``with`` block owns its whole lifetime.

    Same shape, and the same trap, as
    :class:`scraper.history.HistoryConnection`: ``__exit__`` commits *and*
    closes, so inside this module ``with conn:`` is never a transaction block.
    Transactions are opened explicitly with ``BEGIN IMMEDIATE``.
    """

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def connect(path, *, history_db=None) -> CollectionConnection:
    """Open (creating if needed) the collection database, migrated.

    ``history_db`` is attached as ``h``, **read-only**, when given — which is
    every caller that needs a price and no caller that does not. See the module
    docstring for what that buys and what it costs.

    The attach is deliberately not silent about a missing file: a collection
    database opened next to an absent ``history.db`` would answer every
    valuation query with "no such table", which reads as a code bug at the point
    of use rather than as the configuration mistake it is. So a missing history
    file raises here, at the open, where the message can name the path.

    ``uri=True`` on the main open is belt and braces. Measured on this box, the
    ``?mode=ro`` on the ATTACH is honoured either way (SQLite parses a ``file:``
    filename in ATTACH regardless); passing it makes that independent of how the
    interpreter was compiled, and the whole read-only guarantee rests on it.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        timeout=5.0,
        isolation_level=None,
        uri=True,
        factory=CollectionConnection,
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        _migrate(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        if history_db is not None:
            attach_history(conn, history_db)
    except Exception:
        conn.close()
        raise
    return conn


def attach_history(conn, history_db) -> None:
    """Attach ``history_db`` as ``h``, read-only."""
    history_db = Path(history_db)
    if not history_db.exists():
        raise CollectionError(f"base de prix introuvable : {history_db}")
    conn.execute(
        f"ATTACH DATABASE '{history_db.resolve().as_uri()}?mode=ro' AS {H}"
    )


def _schema_version(conn) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring the database up to :data:`SCHEMA_VERSION`, one version at a time."""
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
            conn.execute(f"PRAGMA user_version = {int(target)}")
            version = target
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


# --- money -------------------------------------------------------------------


def _cents(value) -> int:
    """A monetary amount as whole cents, refusing what is not one.

    Every arithmetic decision in this file is made in integer cents and only the
    stored column is a float. That is not fastidiousness: the one property the
    allocation below has to have is that the unit costs *sum to what the bank
    saw*, and repeated float division does not have it.
    """
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise CollectionError(f"montant illisible : {value!r}") from None
    if amount != amount or amount in (float("inf"), float("-inf")):
        raise CollectionError(f"montant illisible : {value!r}")
    return int(round(amount * 100))


def order_total(items_total, shipping=0, fees=0, discount=0) -> float:
    """``items_total + shipping + fees - discount``, in euros-as-float.

    Kept as a function rather than inlined so the screens, the writer and the
    tests all state the arithmetic once. Plan §3 asks for both this and the
    typed-in ``total`` to be stored, so a divergence can be shown; computing it
    in two places is how the warning ends up comparing a number to itself.
    """
    total = _cents(items_total) + _cents(shipping) + _cents(fees) - _cents(discount)
    return total / 100


def sale_net(gross, fees=0, shipping_paid=0) -> float:
    """``gross - fees - shipping_paid``, in euros-as-float.

    ``shipping_paid`` is postage **the seller paid**, which on Vinted and at a
    fair is a real cost of the sale and on eBay usually is not. Subtracting it
    is the whole reason the field exists: a 60 € sale that cost 5 € of platform
    fee and 6 € of postage returned 49 €, and calling it 60 € overstates every
    realised gain by the price of a parcel.
    """
    return (_cents(gross) - _cents(fees) - _cents(shipping_paid)) / 100


def allocate(unit_prices, total) -> tuple[float, ...]:
    """Split ``total`` across the units, in proportion to their prices.

    This is the plan's §3 shipping allocation, and the reason it exists is that
    without it a cost of goods is systematically *under*-stated: "this display
    cost me 189 €" is wrong by the eight euros of postage that came with it, and
    wrong in the flattering direction every time.

    Two properties, both of which the obvious version lacks:

    * **The parts sum to the whole, exactly.** Worked in integer cents and
      settled with a largest-remainder pass, so three units splitting 100,00 €
      get 33,34 / 33,33 / 33,33 and never 99,99. What is being divided is a
      figure that appeared on a bank statement; a rounding residue in it is a
      discrepancy somebody will one day go looking for.
    * **A free lot splits evenly.** Weighting by price divides by zero when every
      price is zero (a gift, a prize, an order recorded before its lines were
      priced), so the fallback is an equal split — which is also the only
      defensible answer, since nothing distinguishes the units.

    ``total`` is what the *money* was, not the sum of the prices: when the two
    disagree — a typo, a line nobody itemised — the amount that actually left the
    account is what gets divided, and the divergence stays visible against the
    stored ``items_total`` rather than being quietly absorbed somewhere else.
    """
    prices = [_cents(price) for price in unit_prices]
    if not prices:
        return ()
    if any(price < 0 for price in prices):
        raise CollectionError("un prix unitaire ne peut pas être négatif")
    target = _cents(total)
    if target < 0:
        raise CollectionError("un total de commande ne peut pas être négatif")

    weights = prices if sum(prices) > 0 else [1] * len(prices)
    weight_total = sum(weights)

    floors = [target * weight // weight_total for weight in weights]
    remainder = target - sum(floors)
    # Largest fractional part first, ties broken by position so the result is
    # deterministic — two runs of the same order must produce the same cost of
    # goods, or re-entering it silently changes history.
    order = sorted(
        range(len(weights)),
        key=lambda i: (-((target * weights[i]) % weight_total), i),
    )
    for index in order[:remainder]:
        floors[index] += 1
    return tuple(cents / 100 for cents in floors)


def _eur(amount, currency, rates) -> float:
    """``amount`` in EUR, refusing a currency nothing can convert.

    :func:`scraper.fx.to_eur` answers ``None`` rather than guessing, which is
    right for a catalogue of 11k listings where one unconvertible row must not
    stop a run. Here it is wrong to swallow: an order stored with a NULL
    ``total_eur`` is money that silently counts for nothing in every total on
    every screen, and nobody ever notices a number that is missing. So the
    refusal is raised at the point where somebody is looking at a form.
    """
    currency = (currency or "").strip().upper()
    if currency == fx.BASE:
        return _cents(amount) / 100
    value = fx.to_eur(amount, currency, rates or {})
    if value is None:
        raise CollectionError(f"devise sans taux de change : {currency or '(vide)'}")
    return round(value, 2)


# --- writing -----------------------------------------------------------------


def _clean(value, *, default="") -> str:
    return (value or default).strip() if isinstance(value, str) else default


def _day(value, *, field: str) -> str:
    """An ISO date, refusing anything else.

    Dates in this file are *days*, not instants: a purchase happened on a day,
    and a Cardmarket price was checked on a day. Storing them as days is what
    lets ``checked_on`` be compared to :data:`VALUATION_FRESH` without a
    timezone ever entering the question.
    """
    text = _clean(value)
    if not text:
        raise CollectionError(f"{field} : date manquante")
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise CollectionError(f"{field} : date illisible ({text!r})") from None


def _now_iso(now=None) -> str:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.astimezone()
    return now.astimezone(timezone.utc).isoformat()


def _one_of(value, allowed, *, field: str, default=None):
    text = _clean(value) or (default or "")
    if text not in allowed:
        raise CollectionError(
            f"{field} : valeur inconnue ({text!r}) — attendu {', '.join(allowed)}"
        )
    return text


class OrderLine(NamedTuple):
    """One line of an order form: a product, a unit price, how many of them.

    ``quantity`` is a property of the *form*, never of the database: it unfolds
    into that many ``items`` rows sharing a ``lot_key``. See plan §3.
    """

    label: str
    unit_price: float = 0.0
    quantity: int = 1
    canonical_id: int | None = None
    listing_id: int | None = None
    game: str | None = None
    set_code: str | None = None
    product_type: str | None = None
    language: str | None = None
    state: str = "scellé"
    note: str = ""
    #: Only :func:`update_order` reads this: the lot an edited line already maps
    #: to, so a quantity change resizes that lot instead of minting a new one.
    #: ``None`` on every line :func:`record_order` sees — a fresh order has no
    #: lots yet — which is why it is last and defaulted.
    lot_key: str | None = None


class OrderResult(NamedTuple):
    order_id: int
    item_ids: tuple[int, ...]
    total: float
    total_eur: float


def record_order(
    conn,
    *,
    placed_on,
    lines,
    site=None,
    shop_label="",
    external_ref=None,
    currency="EUR",
    shipping=0,
    fees=0,
    discount=0,
    total=None,
    status="reçu",
    note="",
    rates=None,
    now=None,
) -> OrderResult:
    """Record one purchase and the physical units it brought in.

    The single way an ``items`` row is created — including the one the "ajouter à
    ma collection" button makes, which is an order with one line. There is no
    "add an item with no order": an owned thing came from somewhere and cost
    something, and a table that lets the two drift apart is a table whose totals
    stop reconciling in week three.

    ``total`` is what the bank saw. Left out, it is computed from the parts; given
    and different, **the given one wins for the allocation** and the parts are
    stored beside it so the divergence stays visible (plan §3). One transaction,
    so an order that fails validation halfway leaves nothing behind — the failure
    mode of a partially-recorded purchase being a phantom item with no money
    attached to it.
    """
    lines = [
        line if isinstance(line, OrderLine) else OrderLine(**line) for line in lines
    ]
    if not lines:
        raise CollectionError("une commande sans ligne n'a rien à enregistrer")

    placed_on = _day(placed_on, field="date de commande")
    currency = (_clean(currency) or fx.BASE).upper()
    status = _one_of(status, ORDER_STATUSES, field="état", default="reçu")

    units: list[tuple[OrderLine, str]] = []
    for line in lines:
        label = _clean(line.label)
        if not label:
            raise CollectionError("une ligne sans intitulé")
        quantity = int(line.quantity or 0)
        if quantity < 1:
            raise CollectionError(f"« {label} » : quantité inférieure à 1")
        if quantity > MAX_UNITS_PER_LINE:
            raise CollectionError(
                f"« {label} » : {quantity} unités, au-delà de la limite de "
                f"{MAX_UNITS_PER_LINE}"
            )
        _one_of(line.state, ITEM_STATES, field=f"« {label} » : état", default="scellé")
        lot_key = secrets.token_hex(6)
        units.extend((line, lot_key) for _ in range(quantity))

    items_total = sum(_cents(line.unit_price) for line, _ in units) / 100
    computed = order_total(items_total, shipping, fees, discount)
    effective_total = computed if total is None else float(total)
    shares = allocate([line.unit_price for line, _ in units], effective_total)
    total_eur = _eur(effective_total, currency, rates)
    # One conversion, applied to the parts: converting each share separately
    # would let the rounding of n conversions drift away from the order's own
    # euro total, and it is the *order* that has to reconcile with a statement.
    rate = (total_eur / effective_total) if effective_total else 1.0
    stamp = _now_iso(now)

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO orders (placed_on, site, shop_label, external_ref, "
            "currency, items_total, shipping, fees, discount, total, total_eur, "
            "status, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                placed_on,
                _clean(site) or None,
                _clean(shop_label),
                _clean(external_ref) or None,
                currency,
                items_total,
                _cents(shipping) / 100,
                _cents(fees) / 100,
                _cents(discount) / 100,
                effective_total,
                total_eur,
                status,
                _clean(note),
                stamp,
            ),
        )
        order_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        item_ids = []
        for (line, lot_key), share in zip(units, shares):
            conn.execute(
                "INSERT INTO items (order_id, lot_key, label, canonical_id, "
                "listing_id, game, set_code, product_type, language, currency, "
                "unit_cost, unit_cost_eur, state, acquired_on, storage, note, "
                "created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)",
                (
                    order_id,
                    lot_key,
                    _clean(line.label),
                    _storable_id(line.canonical_id),
                    _storable_id(line.listing_id),
                    _clean(line.game) or None,
                    _clean(line.set_code) or None,
                    _clean(line.product_type) or None,
                    _clean(line.language) or None,
                    currency,
                    share,
                    round(share * rate, 2),
                    _clean(line.state) or "scellé",
                    placed_on,
                    _clean(line.note),
                    stamp,
                ),
            )
            item_ids.append(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return OrderResult(order_id, tuple(item_ids), effective_total, total_eur)


def _storable_id(value):
    """A positive integer id, or ``None``. Anything else is ``None``, not a crash.

    The same shape :func:`web.app._is_storable_id` uses on the read side: these
    arrive from form fields and query strings, and "not a usable id" and "no id"
    are the same thing to every consumer here — an unattached item.
    """
    if value in (None, "", b""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def delete_order(conn, order_id: int) -> int:
    """Remove an order and the units it created. Returns how many units went.

    Here in phase A, and *not* the same thing as phase B's cancellation. A
    cancelled pre-order is a fact worth keeping — plan §4.2 makes it a status,
    because the money was committed and then was not spent, and that history is
    the point. This is for the other case: an order typed in wrong. The first
    week of using an inventory is mostly typing, and a tool with no undo is one
    people stop trusting quickly.

    Refuses an order whose units carry item-scoped valuations, rather than
    cascading into them: those are separate judgements a human made about
    specific objects, and deleting them as a side effect of fixing a typo in a
    postage field is not something to discover afterwards.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        held = conn.execute(
            "SELECT COUNT(*) FROM valuations v JOIN items i ON i.id = v.item_id "
            "WHERE i.order_id = ?",
            (order_id,),
        ).fetchone()[0]
        if held:
            raise CollectionError(
                f"cette commande porte {held} estimation(s) saisie(s) à la main ; "
                "les retirer d'abord"
            )
        sold = conn.execute(
            "SELECT COUNT(*) FROM sales s JOIN items i ON i.id = s.item_id "
            "WHERE i.order_id = ?",
            (order_id,),
        ).fetchone()[0]
        if sold:
            # Named rather than left to the foreign key, which would raise an
            # IntegrityError nobody can act on. And refused rather than
            # cascaded: a sale is money that came in, and deleting it as a side
            # effect of tidying the purchase it came from is how a realised gain
            # silently disappears.
            raise CollectionError(
                f"cette commande a {sold} objet(s) vendu(s) ; retirer les ventes "
                "d'abord, ou marquer la commande annulée plutôt que la supprimer"
            )
        opened = conn.execute(
            "SELECT COUNT(*) FROM cards c JOIN items i ON i.id = c.item_id "
            "WHERE i.order_id = ?",
            (order_id,),
        ).fetchone()[0]
        if opened:
            # Third instance of the same rule. An opening is the most laborious
            # thing anybody types into this database — plan §4.4's whole report
            # is built on it — and cascading it away while fixing a postage
            # figure is the one outcome that would stop somebody using this.
            raise CollectionError(
                f"cette commande a {opened} carte(s) enregistrée(s) à "
                "l'ouverture ; les retirer d'abord"
            )
        removed = conn.execute(
            "DELETE FROM items WHERE order_id = ?", (order_id,)
        ).rowcount
        conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return removed


def update_order(
    conn,
    order_id: int,
    *,
    placed_on,
    lines,
    site=None,
    shop_label="",
    external_ref=None,
    currency="EUR",
    shipping=0,
    fees=0,
    discount=0,
    total=None,
    status="reçu",
    note="",
    rates=None,
    now=None,
) -> OrderResult:
    """Edit an order in place — header, line prices, and add/remove units.

    The counterpart to :func:`record_order`, and it re-derives the cost of goods
    the same way: the parts (``shipping``/``fees``/``discount`` or a typed
    ``total``) are re-allocated across *all* the resulting units, so a corrected
    postage figure flows onto every item's ``unit_cost``. That deliberately
    reaches units already **sold** out of the order — their cost basis is a
    property of the purchase, not an independent fact, so the realised gain
    :func:`sales` computes moves with it. The edit screen warns when it will.

    Lines carry the ``lot_key`` they already map to; a line without one is new.
    Resizing a lot **removes unencumbered units first** and refuses only when the
    requested count would force out a unit that is sold, opened, or hand-valued
    (:func:`_encumbered`) — the same rule, and the same reasons, as
    :func:`delete_order`. One transaction, so a refusal half-way leaves the order
    exactly as it was.
    """
    lines = [
        line if isinstance(line, OrderLine) else OrderLine(**line) for line in lines
    ]
    placed_on = _day(placed_on, field="date de commande")
    currency = (_clean(currency) or fx.BASE).upper()
    status = _one_of(status, ORDER_STATUSES, field="état", default="reçu")

    conn.execute("BEGIN IMMEDIATE")
    try:
        order = conn.execute(
            "SELECT id, items_total FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if order is None:
            raise CollectionError(f"commande introuvable : {order_id}")
        _refuse_dead_status(conn, order_id, status)

        existing: dict[str, list] = {}
        for row in conn.execute(
            "SELECT * FROM items WHERE order_id = ? ORDER BY id", (order_id,)
        ):
            existing.setdefault(row["lot_key"], []).append(row)

        # What the edit form was prefilled with, read back through the very
        # function that produced it. Comparing the submission against this is
        # what tells a field somebody retyped from one they left alone — for the
        # label just below, and for the prices further down.
        prefilled = {line["lot_key"]: line for line in order_lines(conn, order_id)}
        representatives = {key: items[0]["label"] for key, items in existing.items()}

        # Each resulting unit as (kept_item_row_or_None, line, lot_key), in a
        # deterministic order (submission order, then id within a lot), so the
        # largest-remainder split below is reproducible and the shares line up
        # with the same items on a re-save.
        units: list[tuple[object, OrderLine, str]] = []
        to_delete: list[int] = []
        seen_lots: set[str] = set()

        for line in lines:
            label = _clean(line.label)
            if not label:
                # A blank row is an unused line of the form, not a deletion — a
                # line is removed by its lot vanishing from the submission, and
                # the form always offers more rows than an order has.
                continue
            quantity = int(line.quantity or 0)
            if quantity < 1:
                raise CollectionError(f"« {label} » : quantité inférieure à 1")
            if quantity > MAX_UNITS_PER_LINE:
                raise CollectionError(
                    f"« {label} » : {quantity} unités, au-delà de la limite de "
                    f"{MAX_UNITS_PER_LINE}"
                )
            _one_of(
                line.state, ITEM_STATES, field=f"« {label} » : état", default="scellé"
            )

            lot_key = line.lot_key or None
            if lot_key and lot_key in existing:
                # Two submitted lines naming one lot both resize it from the
                # same list: the kept units land in ``units`` twice while the
                # first line's surplus is already queued for deletion, and since
                # the DELETEs run before the UPDATEs the later writes hit no
                # rows. The result is an order whose stored total is not the sum
                # of its units — the one property ``allocate`` exists to
                # guarantee — broken with no diagnostic at all.
                if lot_key in seen_lots:
                    raise CollectionError(
                        f"« {label} » : deux lignes désignent le même lot"
                    )
                seen_lots.add(lot_key)
                current = existing[lot_key]
                enc = [it for it in current if _encumbered(conn, it["id"])]
                free = [it for it in current if not _encumbered(conn, it["id"])]
                if quantity < len(enc):
                    raise CollectionError(
                        f"« {label} » : {len(enc)} unité(s) vendue(s), ouverte(s), "
                        "estimée(s) ou annotée(s), impossible de descendre en dessous"
                    )
                kept_free = min(len(free), quantity - len(enc))
                kept = enc + free[:kept_free]
                to_delete.extend(it["id"] for it in free[kept_free:])
                # Keep in id order so a stable unit gets a stable share.
                for it in sorted(kept, key=lambda row: row["id"]):
                    units.append((it, line, lot_key))
                for _ in range(quantity - len(kept)):
                    units.append((None, line, lot_key))
            else:
                new_lot = secrets.token_hex(6)
                for _ in range(quantity):
                    units.append((None, line, new_lot))

        # A lot present before and absent from the submission is a removed line.
        for lot_key, items in existing.items():
            if lot_key in seen_lots:
                continue
            enc = [it for it in items if _encumbered(conn, it["id"])]
            if enc:
                raise CollectionError(
                    f"« {items[0]['label']} » : {len(enc)} unité(s) vendue(s), "
                    "ouverte(s), estimée(s) ou annotée(s) ; les retirer d'abord"
                )
            to_delete.extend(it["id"] for it in items)

        if not units:
            raise CollectionError("une commande sans ligne n'a rien à enregistrer")

        # **The prices the form sends back are reconstructed, so re-deriving the
        # order from them is lossy.** ``order_lines`` inverts the postage
        # allocation to prefill a unit price, and inverting a cent-rounded split
        # cannot be exact: measured over 400 random orders carrying postage, 12%
        # came back with a *different* stored total after a save that changed
        # nothing at all, and saving repeatedly compounded it. That is a phantom
        # "écart" on /commandes and a moved cost basis under a sold unit — for
        # pressing Enregistrer.
        #
        # So when nothing about the goods changed — same lots, same units, same
        # prices to the cent — the stored allocated costs are used as the
        # allocation *weights* and the stored ``items_total`` is kept. Weights
        # are all ``allocate`` reads, and they are the same weights it produced
        # last time, so a no-op save is now exactly idempotent (the floors land
        # on the stored costs and no remainder is distributed), while correcting
        # only the postage re-splits the new total across those same weights —
        # which is the edit this screen exists for. A real change to a line
        # still recomputes from what was typed.
        untouched = (
            not to_delete
            and all(item is not None for item, _, _ in units)
            and set(seen_lots) == set(existing)
            and all(
                round(line.unit_price or 0, 2) == prefilled[lot]["unit_price"]
                for _, line, lot in units
            )
        )
        if untouched:
            weights = [(item["unit_cost"] or 0) for item, _, _ in units]
            items_total = order["items_total"] or 0
        else:
            weights = [line.unit_price for _, line, _ in units]
            items_total = sum(_cents(line.unit_price) for _, line, _ in units) / 100
        computed = order_total(items_total, shipping, fees, discount)
        effective_total = computed if total is None else float(total)
        shares = allocate(weights, effective_total)
        total_eur = _eur(effective_total, currency, rates)
        rate = (total_eur / effective_total) if effective_total else 1.0
        stamp = _now_iso(now)

        conn.execute(
            "UPDATE orders SET placed_on = ?, site = ?, shop_label = ?, "
            "external_ref = ?, currency = ?, items_total = ?, shipping = ?, "
            "fees = ?, discount = ?, total = ?, total_eur = ?, status = ?, "
            "note = ? WHERE id = ?",
            (
                placed_on,
                _clean(site) or None,
                _clean(shop_label),
                _clean(external_ref) or None,
                currency,
                items_total,
                _cents(shipping) / 100,
                _cents(fees) / 100,
                _cents(discount) / 100,
                effective_total,
                total_eur,
                status,
                _clean(note),
                order_id,
            ),
        )
        for item_id in to_delete:
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))

        item_ids = []
        for (item, line, lot_key), share in zip(units, shares):
            share_eur = round(share * rate, 2)
            if item is None:
                conn.execute(
                    "INSERT INTO items (order_id, lot_key, label, canonical_id, "
                    "listing_id, game, set_code, product_type, language, currency, "
                    "unit_cost, unit_cost_eur, state, acquired_on, storage, note, "
                    "created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)",
                    (
                        order_id,
                        lot_key,
                        _clean(line.label),
                        _storable_id(line.canonical_id),
                        _storable_id(line.listing_id),
                        _clean(line.game) or None,
                        _clean(line.set_code) or None,
                        _clean(line.product_type) or None,
                        _clean(line.language) or None,
                        currency,
                        share,
                        share_eur,
                        _clean(line.state) or "scellé",
                        placed_on,
                        _clean(line.note),
                        stamp,
                    ),
                )
                item_ids.append(
                    conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                )
            else:
                # A kept unit keeps everything a human owns on it — its state,
                # its group, its classification, its opening — and takes only the
                # label and the re-derived cost from the edit. Those other
                # columns are /objet's to change, and re-costing must not reach
                # them.
                #
                # ``label`` is the one they share, so it is written only when
                # this edit actually changed it. The form prefills one label per
                # *lot* (``order_lines`` takes the first unit's), so writing it
                # unconditionally pushed that one string onto every unit and
                # silently reverted a per-unit rename made on /objet — including
                # on a save that only corrected the postage. Unchanged here means
                # the human did not retype it, so the units keep their own.
                relabel = _clean(line.label) != _clean(representatives[lot_key])
                conn.execute(
                    "UPDATE items SET label = ?, currency = ?, unit_cost = ?, "
                    "unit_cost_eur = ?, acquired_on = ? WHERE id = ?",
                    (
                        _clean(line.label) if relabel else item["label"],
                        currency,
                        share,
                        share_eur,
                        placed_on,
                        item["id"],
                    ),
                )
                item_ids.append(item["id"])
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return OrderResult(order_id, tuple(item_ids), effective_total, total_eur)


#: What :func:`update_item` will write. Everything else on the row is either a
#: fact of the purchase (the cost, the order, the lot) or a derived snapshot
#: (the four classification columns, written by :func:`attach_item`), and a
#: single permissive updater over an accounting table is how a screen ends up
#: able to rewrite a price nobody meant to touch.
ITEM_EDITABLE = ("label", "state", "storage", "note", "opened_on")


def update_item(conn, item_id: int, **fields) -> None:
    """Edit the handful of an item's columns a human owns.

    Two rules. ``opened_on`` is the day a sealed thing stopped being sealed, so
    it is cleared when the state goes back to ``scellé`` rather than left behind
    to contradict the state beside it.

    And **``vendu`` cannot be set here**: it is what :func:`record_sale` writes,
    in the same transaction as the sale itself. Hiding the option in the form
    would only be cosmetic — a crafted POST, or a second caller of this
    function, would still produce an object that has left every total with no
    record of what it brought in, which is precisely the hole phase B closes.
    The state is allowed through when a sale already exists, so an unrelated
    edit to a sold object (a note, a storage location) still round-trips the
    form it was loaded from.
    """
    unknown = set(fields) - set(ITEM_EDITABLE)
    if unknown:
        raise CollectionError(f"champ non modifiable : {', '.join(sorted(unknown))}")
    values = {}
    if "label" in fields:
        label = _clean(fields["label"])
        if not label:
            raise CollectionError("un objet sans intitulé")
        values["label"] = label
    if "state" in fields:
        values["state"] = _one_of(
            fields["state"], ITEM_STATES, field="état", default="scellé"
        )
        sold = _has_sale(conn, item_id)
        if values["state"] == "vendu" and not sold:
            raise CollectionError(
                "« vendu » s'obtient en enregistrant la vente, pour que ce qu'elle "
                "a rapporté soit compté"
            )
        if values["state"] != "vendu" and sold:
            # The other half of the same rule, and the half that was missing.
            # Leaving ``vendu`` while the sale stands puts the object back in
            # the held totals *without* taking it out of the realised ones — the
            # same unit counted twice, which is the contradiction this pair of
            # checks exists to make impossible. Undoing the sale is the way out,
            # and it restores the state the object was sold from anyway.
            raise CollectionError(
                "cet objet porte une vente ; supprimer la vente le remettra dans "
                "l'état où il était"
            )
        if values["state"] == "scellé" and _has_cards(conn, item_id):
            # The same shape of guard, about the other transition. Cards exist
            # because the box was opened; re-sealing it while they stand would
            # have the ladder price it as a sealed copy again (plan §4.4) while
            # its contents sit there being counted — the box worth 199 € and its
            # own chases worth 240 € at the same time.
            raise CollectionError(
                "cet objet a des cartes enregistrées ; les retirer d'abord si "
                "elles n'en sont pas sorties"
            )
    if "storage" in fields:
        values["storage"] = _clean(fields["storage"])
    if "note" in fields:
        values["note"] = _clean(fields["note"])
    if "opened_on" in fields:
        raw = _clean(fields["opened_on"])
        values["opened_on"] = _day(raw, field="date d'ouverture") if raw else None
    if values.get("state") == "scellé":
        values["opened_on"] = None
    if not values:
        return
    assignments = ", ".join(f"{column} = ?" for column in values)
    conn.execute("BEGIN IMMEDIATE")
    try:
        changed = conn.execute(
            f"UPDATE items SET {assignments} WHERE id = ?",
            [*values.values(), item_id],
        ).rowcount
        if not changed:
            raise CollectionError(f"objet introuvable : {item_id}")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _has_cards(conn, item_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM cards WHERE item_id = ?", (item_id,)
        ).fetchone()
        is not None
    )


def _has_sale(conn, item_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sales WHERE item_id = ?", (item_id,)
        ).fetchone()
        is not None
    )


def _has_valuation(conn, item_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM valuations WHERE item_id = ?", (item_id,)
        ).fetchone()
        is not None
    )


def _encumbered(conn, item_id: int) -> bool:
    """Whether a unit carries anything :func:`update_order` must not trample.

    The union of the three refusals :func:`delete_order` names one at a time — a
    sale, opened cards, a hand valuation. Each is a separate judgement or an
    inflow that cannot be re-derived, so a unit carrying one is never removed as
    a side effect of resizing the order it came from.

    …and, beyond those three, **anything a human typed onto the unit itself**.
    A box opened and not yet written up carries no ``cards`` row at all, and is
    exactly what :func:`openings` counts as entry work outstanding
    (``n_en_attente``); keying only on the card rows deleted it silently, which
    is the one outcome this module refuses everywhere else. The same hole
    covered ``gradé`` (money spent), ``offert``/``perdu`` (it left the
    collection, and when it left is a fact), and any ``storage`` or ``note``
    somebody wrote. So a unit is free only while it is *untouched*: the pristine
    ``scellé`` a unit is born as, with none of :data:`ITEM_EDITABLE`'s other
    columns filled in. ``label`` is deliberately not among them — it is the one
    editable column the order form itself owns (see the kept-unit UPDATE).
    """
    if (
        _has_sale(conn, item_id)
        or _has_cards(conn, item_id)
        or _has_valuation(conn, item_id)
    ):
        return True
    row = conn.execute(
        "SELECT state, opened_on, storage, note FROM items WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None:
        return False
    return bool(
        (row["state"] or "scellé") != "scellé"
        or _clean(row["opened_on"])
        or _clean(row["storage"])
        or _clean(row["note"])
    )


def attach_item(conn, item_id: int, canonical_id) -> int | None:
    """Point an item at a canonical product — or release it — and snapshot it.

    Two halves, and the second is the one worth reading. Attaching resolves the
    id through :func:`scraper.history.resolve_canonical` first, so an item
    attached to a group that is later merged away lands on the keeper instead of
    on a tombstone; and it **copies the group's four identity fields onto the
    item**. That copy is the plan's §3 denormalisation: it is what makes an
    unattached item still filterable, and what stops a ``--remap`` from rewriting
    an accounting row months later. It is a snapshot of what was true when a
    human said "this is that", not a cache to be refreshed.

    Passing ``None`` releases the item. The snapshot is deliberately **left
    behind** on release: "this is a ME05 display and I no longer know which group
    that is" is a more useful state than a row that forgets what it is the moment
    its group is questioned.

    **Only an explicitly empty value releases it.** A malformed id (``"12a"``,
    ``"‑3"``) is refused rather than run through :func:`_storable_id` down to
    ``None``, which would have quietly detached the object and reported success —
    the one place in this module where junk was read as a deliberate action
    instead of a mistake. An id that is well-formed but names nothing is already
    refused a few lines below; this makes the two answer the same way.

    Requires the read-only attach (``h``), because the identity being copied
    lives in the other database.
    """
    if canonical_id in (None, "", b""):
        target = None
    else:
        target = _storable_id(canonical_id)
        if target is None:
            raise CollectionError(
                f"produit canonique introuvable : {canonical_id!r}"
            )
    resolved = None
    row = None
    if target is not None:
        resolved = history.resolve_canonical(conn, target)
        row = conn.execute(
            f"SELECT game, set_code, product_type, language "
            f"FROM {H}.canonical_products WHERE id = ?",
            (resolved,),
        ).fetchone()
        if row is None:
            raise CollectionError(f"produit canonique introuvable : {canonical_id}")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if row is not None:
            changed = conn.execute(
                "UPDATE items SET canonical_id = ?, game = ?, set_code = ?, "
                "product_type = ?, language = ? WHERE id = ?",
                (
                    resolved,
                    row["game"],
                    row["set_code"],
                    row["product_type"],
                    row["language"],
                    item_id,
                ),
            ).rowcount
        else:
            changed = conn.execute(
                "UPDATE items SET canonical_id = NULL WHERE id = ?", (item_id,)
            ).rowcount
        if not changed:
            raise CollectionError(f"objet introuvable : {item_id}")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return resolved



# --- what came out of the box ------------------------------------------------


def _openable(conn, item_id: int):
    """The item a card can be recorded against, or a refusal saying why not.

    A card exists because somebody opened the thing that contained it, so the
    states that can accept one are the two that describe a box you still have in
    front of you. A lost, given-away or sold display cannot produce cards
    tomorrow, and letting it would put value into the collection out of an object
    that has left it.
    """
    row = conn.execute(
        "SELECT id, state, opened_on FROM items WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None:
        raise CollectionError(f"objet introuvable : {item_id}")
    if row["state"] not in ("scellé", "ouvert"):
        raise CollectionError(
            f"un objet « {row['state']} » ne produit pas de cartes ; "
            "seul un objet scellé ou déjà ouvert le peut"
        )
    return row


def _open_item(conn, row, opened_on, stamp) -> None:
    """Flip a box to ``ouvert`` as part of writing the first card out of it.

    Not left to the caller, for :func:`record_sale`'s reason: a ``scellé`` object
    with four cards recorded against it is a contradiction every screen would
    then have to cope with, and the ladder would price it as sealed — the exact
    mistake plan §4.4 is about. One transaction writes both facts or neither.
    """
    day = _day(opened_on, field="date d'ouverture") if opened_on else None
    # Leave a date that is already there alone unless a new one was typed. But an
    # object a human moved to ``ouvert`` by hand has no date at all, and the
    # first card out of it is the moment we learn one — so that case falls
    # through to the write below rather than staying NULL for ever.
    if row["state"] == "ouvert" and row["opened_on"] and not day:
        return
    conn.execute(
        "UPDATE items SET state = 'ouvert', opened_on = COALESCE(?, opened_on, ?) "
        "WHERE id = ?",
        (day, stamp[:10], row["id"]),
    )


def add_card(
    conn,
    item_id: int,
    *,
    name,
    set_code=None,
    number=None,
    language=None,
    variant="",
    grade=None,
    grading_cost=0,
    state="gardée",
    cardmarket_url=None,
    note="",
    opened_on=None,
    now=None,
) -> int:
    """Record one notable card out of an opened box, opening it if need be.

    Plan §3's rule, and the reason this is not a quantity field: a notable card
    diverges the way a display does — one gets graded, one gets sold, one stays
    in the binder — so it is one row apiece. The undifferentiated remainder is
    :func:`set_bulk`'s job and is the *only* thing here that carries a count.

    No price argument. A card's value is a ``valuations`` row like any other
    (:func:`set_valuation` with ``scope="card"``), so it ages by the same
    constant, wears the same "périmée" badge and appears in the same re-check
    queue as a box's — which is what plan §4.6 says the real recurring work is.
    """
    label = _clean(name)
    if not label:
        raise CollectionError("une carte sans nom")
    cost = _cents(grading_cost)
    if cost < 0:
        raise CollectionError("un coût de gradation ne peut pas être négatif")
    state = _one_of(state, CARD_STATES, field="état", default="gardée")
    if state == "vendue":
        raise CollectionError(
            "« vendue » s'obtient en enregistrant la vente, pour que ce qu'elle "
            "a rapporté soit compté"
        )
    stamp = _now_iso(now)

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _openable(conn, item_id)
        _open_item(conn, row, opened_on, stamp)
        conn.execute(
            "INSERT INTO cards (item_id, is_bulk, quantity, name, set_code, "
            "number, language, variant, grade, grading_cost, state, "
            "cardmarket_url, note, created_at) "
            "VALUES (?, 0, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item_id, label, _clean(set_code) or None, _clean(number) or None,
                _clean(language) or None, _clean(variant), _clean(grade) or None,
                cost / 100, state, _clean(cardmarket_url) or None,
                _clean(note), stamp,
            ),
        )
        card_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return card_id


def set_bulk(conn, item_id: int, *, quantity, note="", opened_on=None, now=None) -> int:
    """Create or move the one bulk line on an opening. Returns its card id.

    "Le reste : ~190 cartes, estimé 8 €" — plan §3 calls this the difference
    between a tool used for three years and one used for three weeks, and it is
    right: nobody types two hundred commons after every display, and everybody
    types the four chases and one line for the rest.

    An **upsert**, because the bulk line is singular by definition. "The rest"
    admits one answer per opening; a second row would be a second remainder and
    the two would silently add up. Correcting the count is therefore an edit of
    the line that is there, not a new one — which is also what a form that gets
    submitted twice needs to do.
    """
    count = int(quantity or 0)
    if count < 0:
        raise CollectionError("un nombre de cartes ne peut pas être négatif")
    stamp = _now_iso(now)

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _openable(conn, item_id)
        _open_item(conn, row, opened_on, stamp)
        existing = conn.execute(
            "SELECT id FROM cards WHERE item_id = ? AND is_bulk = 1", (item_id,)
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO cards (item_id, is_bulk, quantity, name, note, "
                "created_at) VALUES (?, 1, ?, '', ?, ?)",
                (item_id, count, _clean(note), stamp),
            )
            card_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        else:
            card_id = existing["id"]
            conn.execute(
                "UPDATE cards SET quantity = ?, note = ? WHERE id = ?",
                (count, _clean(note), card_id),
            )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return card_id


#: The bulk line is the undifferentiated remainder, so there is no "it" to have
#: been graded. The schema says so in a CHECK; this says the same thing in the
#: site's own words, because a ``sqlite3.IntegrityError`` reaching a route is a
#: 500 page rather than the refusal every other rule in this module renders.
_BULK_HAS_NO_GRADE = (
    "la ligne de vrac n'est pas une carte : elle ne porte ni grade ni coût de "
    "gradation"
)

#: What :func:`update_card` will write. ``item_id``, ``is_bulk`` and
#: ``created_at`` are facts about where the row came from, and a permissive
#: updater over them is how a card quietly moves to another box.
CARD_EDITABLE = (
    "name", "set_code", "number", "language", "variant", "grade",
    "grading_cost", "state", "cardmarket_url", "note", "quantity",
)


def update_card(conn, card_id: int, **fields) -> None:
    """Edit the columns of one card a human owns.

    Same two-way guard as :func:`update_item`: ``vendue`` is what
    :func:`record_sale` writes, and cannot be left while the sale stands. A card
    that were both would sit in an opened box's value *and* in the realised
    figure — the chase counted twice, which is the whole reason that guard is
    symmetric one level up.
    """
    unknown = set(fields) - set(CARD_EDITABLE)
    if unknown:
        raise CollectionError(f"champ non modifiable : {', '.join(sorted(unknown))}")
    row = conn.execute(
        "SELECT is_bulk FROM cards WHERE id = ?", (card_id,)
    ).fetchone()
    if row is None:
        raise CollectionError(f"carte introuvable : {card_id}")
    is_bulk = bool(row["is_bulk"])

    values = {}
    if "name" in fields:
        label = _clean(fields["name"])
        if not label and not is_bulk:
            raise CollectionError("une carte sans nom")
        values["name"] = label
    if "quantity" in fields:
        if not is_bulk:
            raise CollectionError(
                "seule la ligne de vrac porte un nombre ; une carte notable est "
                "une ligne par exemplaire"
            )
        count = int(fields["quantity"] or 0)
        if count < 0:
            raise CollectionError("un nombre de cartes ne peut pas être négatif")
        values["quantity"] = count
    if "grading_cost" in fields:
        cost = _cents(fields["grading_cost"])
        if cost < 0:
            raise CollectionError("un coût de gradation ne peut pas être négatif")
        if is_bulk and cost:
            raise CollectionError(_BULK_HAS_NO_GRADE)
        values["grading_cost"] = cost / 100
    if "grade" in fields and is_bulk and _clean(fields["grade"]):
        raise CollectionError(_BULK_HAS_NO_GRADE)
    if "state" in fields:
        values["state"] = _one_of(
            fields["state"], CARD_STATES, field="état", default="gardée"
        )
        sold = _card_has_sale(conn, card_id)
        if values["state"] == "vendue" and not sold:
            raise CollectionError(
                "« vendue » s'obtient en enregistrant la vente, pour que ce "
                "qu'elle a rapporté soit compté"
            )
        if values["state"] != "vendue" and sold:
            raise CollectionError(
                "cette carte porte une vente ; supprimer la vente la remettra "
                "dans l'état où elle était"
            )
    for column in ("set_code", "number", "language", "grade", "cardmarket_url"):
        if column in fields:
            values[column] = _clean(fields[column]) or None
    for column in ("variant", "note"):
        if column in fields:
            values[column] = _clean(fields[column])
    if not values:
        return
    assignments = ", ".join(f"{column} = ?" for column in values)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            f"UPDATE cards SET {assignments} WHERE id = ?",
            [*values.values(), card_id],
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def delete_card(conn, card_id: int) -> None:
    """Remove one card line. The undo for a mistyped name or a wrong box.

    Refuses one that was sold or that carries a hand-entered price, on
    :func:`delete_order`'s reasoning: both are separate judgements somebody made,
    and losing them as a side effect of tidying a typo is the kind of thing you
    find out about a month later, from a total that moved.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id FROM cards WHERE id = ?", (card_id,)
        ).fetchone()
        if row is None:
            raise CollectionError(f"carte introuvable : {card_id}")
        if _card_has_sale(conn, card_id):
            raise CollectionError(
                "cette carte a été vendue ; retirer la vente d'abord, sans quoi "
                "ce qu'elle a rapporté disparaîtrait du gain réalisé"
            )
        priced = conn.execute(
            "SELECT COUNT(*) FROM valuations WHERE card_id = ?", (card_id,)
        ).fetchone()[0]
        if priced:
            raise CollectionError(
                f"cette carte porte {priced} estimation(s) saisie(s) à la main ; "
                "les retirer d'abord"
            )
        conn.execute("DELETE FROM cards WHERE id = ?", (card_id,))
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _card_has_sale(conn, card_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sales WHERE card_id = ?", (card_id,)
        ).fetchone()
        is not None
    )


def record_sale(
    conn,
    *,
    item_id: int | None = None,
    card_id: int | None = None,
    sold_on,
    gross,
    fees=0,
    shipping_paid=0,
    channel="",
    currency="EUR",
    note="",
    rates=None,
    now=None,
) -> int:
    """Record that one owned thing was sold, and mark it sold in the same breath.

    **One item or one card, never both and never neither** — plan §3's
    ``item_id|card_id``, enforced by the schema as well as here. Selling the
    chase out of an opened display is the obvious thing to do with it, and phase
    B had nowhere to put the money because ``cards`` did not exist yet.

    The state change is **not** left to the caller. An object with a sale and a
    state of ``scellé`` is a contradiction the rest of this module would then
    have to cope with — it would be counted as owned *and* as realised — and the
    only way two facts about one object never disagree is for one transaction to
    write both. A card behaves identically, one level down: its estimate leaves
    the box's value on the day its net enters the realised figure, so the chase
    is never worth something twice.

    Refuses a second sale of the same thing, by index rather than by check: an
    ``items`` row is one physical object and a non-bulk ``cards`` row is one
    physical card, so each sells once. That also makes a double-clicked form
    harmless.
    """
    if (item_id is None) == (card_id is None):
        raise CollectionError("une vente porte sur un objet ou sur une carte")
    sold_on = _day(sold_on, field="date de vente")
    currency = (_clean(currency) or fx.BASE).upper()
    # All three, not just the gross: the form field accepts a typed minus sign,
    # and a negative fee *adds* to the net — a 260 € sale with "-12" of
    # commission books a 72 € gain on a 200 € display rather than a 48 € one.
    for amount, field in (
        (gross, "un montant de vente"),
        (fees, "des frais"),
        (shipping_paid, "un port"),
    ):
        if _cents(amount) < 0:
            raise CollectionError(f"{field} ne peut pas être négatif")
    net = sale_net(gross, fees, shipping_paid)
    net_eur = _eur(net, currency, rates)
    stamp = _now_iso(now)

    if item_id is not None:
        table, column, target, sold_state, missing = (
            "items", "item_id", item_id, "vendu", "objet",
        )
    else:
        table, column, target, sold_state, missing = (
            "cards", "card_id", card_id, "vendue", "carte",
        )

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            f"SELECT state FROM {table} WHERE id = ?", (target,)
        ).fetchone()
        if row is None:
            raise CollectionError(f"{missing} introuvable : {target}")
        existing = conn.execute(
            f"SELECT sold_on FROM sales WHERE {column} = ?", (target,)
        ).fetchone()
        if existing is not None:
            raise CollectionError(
                f"cet(te) {missing} a déjà été vendu(e) le {existing['sold_on']}"
            )
        conn.execute(
            f"INSERT INTO sales ({column}, sold_on, channel, currency, gross, "
            "fees, shipping_paid, net, net_eur, state_before, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                target, sold_on, _clean(channel), currency,
                _cents(gross) / 100, _cents(fees) / 100,
                _cents(shipping_paid) / 100, net, net_eur,
                row["state"], _clean(note), stamp,
            ),
        )
        sale_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            f"UPDATE {table} SET state = ? WHERE id = ?", (sold_state, target)
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return sale_id


def delete_sale(conn, sale_id: int) -> None:
    """Undo a sale, putting the object back in the state it was sold from.

    ``state_before`` is why this is not a guess. Recording the sale flipped the
    item to ``vendu``; restoring it to ``scellé`` because that is the common case
    would quietly re-seal every display that had been opened before it was sold.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT item_id, card_id, state_before FROM sales WHERE id = ?",
            (sale_id,),
        ).fetchone()
        if row is None:
            raise CollectionError(f"vente introuvable : {sale_id}")
        conn.execute("DELETE FROM sales WHERE id = ?", (sale_id,))
        if row["item_id"] is not None:
            table, target, default = "items", row["item_id"], "scellé"
        else:
            table, target, default = "cards", row["card_id"], "gardée"
        restored = row["state_before"] or default
        conn.execute(
            f"UPDATE {table} SET state = ? WHERE id = ?", (restored, target)
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def set_order_status(conn, order_id: int, status) -> str:
    """Move an order along its life — the only thing that writes that column.

    Worth a function of its own rather than a column in a generic updater,
    because this one value decides three of the dashboard's figures at once
    (plan §4.2) *and* whether the order's items count as owned at all: an order
    marked ``annulé`` never delivered anything.

    **Which is why a dead status is refused once something has been sold out of
    the order.** "Never delivered" and "I sold it" cannot both be true, and the
    tempting resolutions are both wrong: dropping the sale from the realised
    figure erases money that really came in, and keeping it leaves the dashboard
    asserting a sale of a thing that never arrived. The realistic way to get
    here is a *partial* refund — one line of three sent back — and a status is a
    property of the whole order, so the honest answer is to refuse and let a
    human say which it is. Same rule, and the same wording, as
    :func:`delete_order`.

    **The count covers card sales as well as object sales**, and missing them
    was a real hole: a chase sold out of a display in this order is money that
    came in just as much as the display would have been, and joining only
    through ``items`` let the order be marked ``annulé`` with 300 € of realised
    gain still hanging off it. That also breaks the property :func:`portfolio`
    now leans on — it filters no sales by status *because* this refusal makes a
    sale from a dead order unreachable, so a gap here is a wrong dashboard
    rather than a merely odd one.

    And **cards alone are enough to refuse**, sold or not, for the reason
    :func:`delete_order` gives: "never delivered" and "I opened it and wrote
    down what was inside" cannot both be true either.
    """
    status = _one_of(status, ORDER_STATUSES, field="état")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _refuse_dead_status(conn, order_id, status)
        changed = conn.execute(
            "UPDATE orders SET status = ? WHERE id = ?", (status, order_id)
        ).rowcount
        if not changed:
            raise CollectionError(f"commande introuvable : {order_id}")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return status


def _refuse_dead_status(conn, order_id: int, status: str) -> None:
    """Refuse ``annulé``/``remboursé`` on an order that has realised or opened.

    The rule two writers share — :func:`set_order_status` and
    :func:`update_order` — so "never delivered" and "I sold it / I opened it"
    cannot both be recorded of one order from either door. A no-op for a live
    status, and called inside the caller's own transaction rather than opening
    one of its own.
    """
    if status not in DEAD_ORDER_STATUSES:
        return
    sold = conn.execute(
        "SELECT COUNT(*) FROM sales s "
        "LEFT JOIN items i ON i.id = s.item_id "
        "LEFT JOIN cards c ON c.id = s.card_id "
        "LEFT JOIN items boite ON boite.id = c.item_id "
        "WHERE COALESCE(i.order_id, boite.order_id) = ?",
        (order_id,),
    ).fetchone()[0]
    if sold:
        raise CollectionError(
            f"cette commande a {sold} objet(s) ou carte(s) vendu(s) : "
            "elle ne peut pas être annulée sans effacer ce que ces "
            "ventes ont rapporté. Retirer les ventes d'abord si elles "
            "n'ont pas eu lieu."
        )
    opened = conn.execute(
        "SELECT COUNT(*) FROM cards c JOIN items i ON i.id = c.item_id "
        "WHERE i.order_id = ?",
        (order_id,),
    ).fetchone()[0]
    if opened:
        raise CollectionError(
            f"cette commande a {opened} carte(s) enregistrée(s) à "
            "l'ouverture : une commande qui n'a rien livré ne peut pas "
            "avoir été ouverte. Retirer les cartes d'abord."
        )


def set_valuation(
    conn,
    *,
    scope,
    target_id,
    amount,
    currency="EUR",
    source="cardmarket",
    checked_on=None,
    url=None,
    note="",
    rates=None,
    now=None,
) -> int:
    """Record a hand-entered price, on a canonical product or on one item.

    Append-only: a new figure is a new row, never an update of the old one, so
    ``valuations`` is a small price history of its own and "it was 90 € in March"
    survives being re-checked in September. The ladder only ever reads the newest
    fresh row, so the cost of keeping the rest is a few dozen rows a year.

    ``checked_on`` defaults to today and is never optional in the data: plan §4.6
    is that a hand-entered price rots, and a price with no date cannot be known
    to have rotted. That single date drives the ladder's freshness rung, the
    "prix périmé" badge and the re-check queue — see :data:`VALUATION_FRESH`.
    """
    scope = _one_of(scope, VALUATION_SCOPES, field="portée")
    source = _one_of(source, VALUATION_SOURCES, field="source", default="cardmarket")
    target = _storable_id(target_id)
    if target is None:
        raise CollectionError("estimation sans cible")
    currency = (_clean(currency) or fx.BASE).upper()
    cents = _cents(amount)
    if cents < 0:
        raise CollectionError("une estimation ne peut pas être négative")
    amount = cents / 100
    amount_eur = _eur(amount, currency, rates)
    day = _day(
        checked_on or datetime.now(timezone.utc).date().isoformat(),
        field="date de relevé",
    )

    if scope == "item":
        exists = conn.execute("SELECT 1 FROM items WHERE id = ?", (target,)).fetchone()
        if exists is None:
            raise CollectionError(f"objet introuvable : {target}")
    elif scope == "card":
        exists = conn.execute("SELECT 1 FROM cards WHERE id = ?", (target,)).fetchone()
        if exists is None:
            raise CollectionError(f"carte introuvable : {target}")
    else:
        # Resolved through the tombstone chain for the same reason the attach
        # is: a valuation typed against a group that is later merged must keep
        # applying to the product, not to a row nothing points at any more.
        target = history.resolve_canonical(conn, target)

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO valuations (scope, canonical_id, item_id, card_id, "
            "source, amount, currency, amount_eur, checked_on, url, note, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                scope,
                target if scope == "canonical" else None,
                target if scope == "item" else None,
                target if scope == "card" else None,
                source,
                amount,
                currency,
                amount_eur,
                day,
                _clean(url) or None,
                _clean(note),
                _now_iso(now),
            ),
        )
        valuation_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return valuation_id


def delete_valuation(conn, valuation_id: int) -> None:
    """Remove one hand-entered price. The undo for a mistyped figure."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        changed = conn.execute(
            "DELETE FROM valuations WHERE id = ?", (valuation_id,)
        ).rowcount
        if not changed:
            raise CollectionError(f"estimation introuvable : {valuation_id}")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


# --- what it is worth --------------------------------------------------------
#
# The ladder of plan §5, and the only place it is expressed. Everything on every
# screen — an item's own figure, the dashboard total, the provenance line under
# it — is this function's answer, so there is exactly one thing to change when
# the rules move and exactly one thing to test.

#: The rungs, best first. ``None`` is the fifth state and not a rung: nothing is
#: known about the thing's value at all, which is different from valuing it at
#: zero and is counted separately everywhere.
RUNGS = ("item", "cartes", "canonique", "marche", "achat")

RUNG_LABELS = {
    "item": "estimation sur cet objet",
    "cartes": "les cartes sorties",
    "canonique": "estimation saisie",
    "marche": "prix boutique",
    "achat": "prix d'achat",
    "carte": "estimation sur cette carte",
    None: "non valorisé",
}

#: What each rung is an answer to, printed under a total. Plan §4.1's whole
#: point: a shop price is a *replacement* cost, not a resale value, and a
#: dashboard that sums the two under one heading flatters the portfolio
#: systematically. These labels are what keep a reader able to tell which of the
#: two they are looking at.
RUNG_MEANING = {
    "item": "revente",
    "cartes": "revente",
    "canonique": "revente",
    "marche": "remplacement",
    "achat": "aucune",
    "carte": "revente",
    None: "aucune",
}

#: The CTE resolving every canonical id to the group it is really in, over the
#: *attached* database. The same walk as :data:`web.queries._CANON_CTE`, and it
#: has to stay the same: ``tests/test_collection.py`` runs a merge chain through
#: both this and :func:`scraper.history.resolve_canonical` and asserts they
#: agree. It is duplicated rather than imported because it is qualified with the
#: attach alias, and a shared string re-prefixed at call time would be a worse
#: kind of duplication than this one.
_CANON_CTE = f"""
canon(id, head) AS (
  SELECT id, id FROM {H}.canonical_products WHERE merged_into IS NULL
  UNION
  SELECT cp.id, canon.head
  FROM {H}.canonical_products cp JOIN canon ON cp.merged_into = canon.id
)
"""

#: The market floor per group: the cheapest **orderable latest** price among its
#: members, which is what ``/p/{id}`` prints as "prix mini" and, per plan §5 rung
#: 3, a cost of replacement. ``vue_le`` rides along because a floor drawn from a
#: listing nobody has served in a week is a number to badge, not to hide.
_MARKET_CTE = f"""
latest AS (
  SELECT product_id, MAX(id) AS obs_id FROM {H}.observations GROUP BY product_id
),
marche AS (
  SELECT COALESCE(canon.head, p.canonical_id) AS cid,
         MIN(CASE WHEN o.availability IN {_SQL_ORDERABLE} THEN o.price_eur END)
           AS plancher,
         MAX(p.last_seen_at) AS vue_le,
         COUNT(DISTINCT p.site) AS n_sites
  FROM {H}.products p
  LEFT JOIN latest l ON l.product_id = p.id
  LEFT JOIN {H}.observations o ON o.id = l.obs_id
  LEFT JOIN canon ON canon.id = p.canonical_id
  WHERE p.canonical_id IS NOT NULL
  GROUP BY cid
)
"""

#: The newest hand-entered price per target, one row each. ``ROW_NUMBER`` rather
#: than ``MAX(checked_on)``: the date alone cannot pick between two figures
#: entered on the same day, and the id can.
#:
#: **``val_canon`` groups by the resolved head, not by the stored id**, and that
#: is not a refinement — without it a hand-entered group price is silently lost
#: the moment somebody merges that group in ``history.db``.
#: :func:`set_valuation` resolves the chain at *write* time, so the row carries
#: whatever the head was that day; a later merge moves the head, the item joins
#: on the new one, and the 150 € somebody typed simply stops matching. The
#: portfolio total changes on its own and the figure vanishes from the object
#: page, so it cannot even be deleted. Resolving on both sides is what makes
#: "observations never move, and a merge rewrites no history" true here too.
_VALUATION_CTE = """
val_item AS (
  SELECT item_id, amount_eur, checked_on, source, url FROM (
    SELECT item_id, amount_eur, checked_on, source, url,
           ROW_NUMBER() OVER (
             PARTITION BY item_id ORDER BY checked_on DESC, id DESC
           ) AS rang
    FROM valuations WHERE scope = 'item'
  ) WHERE rang = 1
),
val_canon AS (
  SELECT cid, amount_eur, checked_on, source, url FROM (
    SELECT COALESCE(canon.head, v.canonical_id) AS cid,
           v.amount_eur, v.checked_on, v.source, v.url,
           ROW_NUMBER() OVER (
             PARTITION BY COALESCE(canon.head, v.canonical_id)
             ORDER BY v.checked_on DESC, v.id DESC
           ) AS rang
    FROM valuations v
    LEFT JOIN canon ON canon.id = v.canonical_id
    WHERE v.scope = 'canonical'
  ) WHERE rang = 1
)
"""

#: The newest hand-entered price per card. Split out of :data:`_VALUATION_CTE`
#: because :func:`cards` needs it on its own — that query has no canonical walk
#: to do — and one string used twice cannot drift from itself.
_VAL_CARD_CTE = """
val_card AS (
  SELECT card_id, amount_eur, checked_on, source, url FROM (
    SELECT card_id, amount_eur, checked_on, source, url,
           ROW_NUMBER() OVER (
             PARTITION BY card_id ORDER BY checked_on DESC, id DESC
           ) AS rang
    FROM valuations WHERE scope = 'card'
  ) WHERE rang = 1
)
"""

_VALUATION_CTE = _VALUATION_CTE.rstrip() + ",\n" + _VAL_CARD_CTE.strip() + "\n"

#: What came out of each opened box, folded to one row per item.
#:
#: Plan §4.4: the cost of a container does not spread over its cards, so an
#: opened display is worth **what came out of it**. This CTE is that figure, and
#: it is computed in SQL rather than folded in Python for one reason —
#: :func:`choose_value` takes a row and a date, six places call it, and a
#: seventh argument carrying the card total is one every one of those places
#: could omit. Omitting it would not raise; it would quietly walk on to the
#: sealed rungs and price an opened box at what a sealed one costs, which is the
#: single mistake this whole phase exists to prevent. On the row, it cannot be
#: forgotten.
#:
#: Only :data:`HELD_CARD_STATES` contribute to the money. A sold card's net is
#: in the realised figure; leaving its estimate in the box's value as well would
#: count the chase twice. The *counts* cover every card, so a screen can say
#: "7 cartes, dont 2 vendues" rather than appearing to have lost two.
#:
#: ``:seuil`` is :func:`fresh_cutoff`, bound by :func:`items`. A card estimate
#: that has aged out contributes nothing and is reported through
#: ``cartes_perimee_le`` — stale is *unavailable*, never a stale number carried
#: quietly, which is the rule :func:`choose_value` already applies one level up.
#: The oldest such date is the one reported, because it is the one most overdue.
_CARDS_CTE = f"""
cartes AS (
  SELECT c.item_id,
         COUNT(*) AS n_total,
         SUM(CASE WHEN c.state IN {_SQL_HELD_CARDS} THEN 1 ELSE 0 END) AS n,
         SUM(CASE WHEN c.is_bulk = 1 AND c.state IN {_SQL_HELD_CARDS}
                  THEN c.quantity ELSE 0 END) AS n_vrac,
         SUM(CASE WHEN c.state IN {_SQL_HELD_CARDS}
                   AND substr(v.checked_on, 1, 10) >= :seuil
                  THEN 1 ELSE 0 END) AS n_estimees,
         SUM(CASE WHEN c.state IN {_SQL_HELD_CARDS}
                   AND substr(v.checked_on, 1, 10) >= :seuil
                  THEN v.amount_eur ELSE 0 END) AS montant_eur,
         MIN(CASE WHEN c.state IN {_SQL_HELD_CARDS}
                   AND substr(v.checked_on, 1, 10) < :seuil
                  THEN v.checked_on END) AS perimee_le,
         SUM(CASE WHEN c.state IN {_SQL_HELD_CARDS}
                  THEN c.grading_cost ELSE 0 END) AS gradation_eur
  FROM cards c
  LEFT JOIN val_card v ON v.card_id = c.id
  GROUP BY c.item_id
)
"""

_ITEMS_SQL = f"""
WITH RECURSIVE {_CANON_CTE}, {_MARKET_CTE}, {_VALUATION_CTE}, {_CARDS_CTE}
SELECT i.*,
       COALESCE(canon.head, i.canonical_id) AS cid,
       cp.display_name AS groupe,
       cp.product_key AS groupe_key,
       marche.plancher AS prix_marche,
       marche.vue_le AS marche_vue_le,
       marche.n_sites AS marche_n_sites,
       vi.amount_eur AS val_item, vi.checked_on AS val_item_le,
       vi.source AS val_item_source, vi.url AS val_item_url,
       vc.amount_eur AS val_canon, vc.checked_on AS val_canon_le,
       vc.source AS val_canon_source, vc.url AS val_canon_url,
       o.placed_on AS commande_le, o.site AS commande_site,
       o.shop_label AS commande_boutique, o.status AS commande_etat,
       s.id AS vente_id, s.sold_on AS vendu_le, s.channel AS vendu_ou,
       s.net_eur AS vendu_net_eur, s.gross AS vendu_brut,
       s.currency AS vendu_devise,
       COALESCE(k.n_total, 0) AS n_cartes_total,
       COALESCE(k.n, 0) AS n_cartes,
       COALESCE(k.n_vrac, 0) AS n_vrac,
       COALESCE(k.n_estimees, 0) AS n_cartes_estimees,
       k.montant_eur AS cartes_eur,
       k.perimee_le AS cartes_perimee_le,
       COALESCE(k.gradation_eur, 0) AS gradation_eur
FROM items i
LEFT JOIN canon ON canon.id = i.canonical_id
LEFT JOIN {H}.canonical_products cp ON cp.id = COALESCE(canon.head, i.canonical_id)
LEFT JOIN marche ON marche.cid = COALESCE(canon.head, i.canonical_id)
LEFT JOIN val_item vi ON vi.item_id = i.id
LEFT JOIN val_canon vc ON vc.cid = COALESCE(canon.head, i.canonical_id)
LEFT JOIN orders o ON o.id = i.order_id
LEFT JOIN sales s ON s.item_id = i.id
LEFT JOIN cartes k ON k.item_id = i.id
"""


class Value(NamedTuple):
    """What one item is worth, and on what basis.

    ``rung`` is never dropped on the way to a template. A number whose
    provenance is not printed beside it is the number plan §5 refuses to
    produce — it is how a dashboard comes to answer "3 480 €" to a question
    nobody can check.

    **Two dates, and they are not interchangeable.** ``checked_on`` is when the
    figure that *won* was taken, and exists only for the two hand-entered rungs.
    ``stale_on`` is when a figure that has since aged out was taken — the thing
    to go and re-check. One field carrying whichever of the two applied made the
    object page print the winning date under the sentence "elle date du …, donc
    elle ne compte plus": a two-day-old estimate described as expired, and the
    re-check queue pointed at the wrong figure.
    """

    amount_eur: float | None
    rung: str | None
    checked_on: str | None = None
    stale_on: str | None = None

    @property
    def stale(self) -> bool:
        """Is there a hand-entered figure on this object that has aged out?

        A property rather than a field so it cannot disagree with the date it is
        derived from — the pair went out of step exactly once already.
        """
        return self.stale_on is not None


def fresh_cutoff(today) -> str:
    """The oldest ``checked_on`` that still counts, as an ISO day.

    **One rule, two consumers**, which is the whole reason this is a function
    and not an inline subtraction. :func:`_fresh` applies it in Python to the
    item and group rungs; :data:`_CARDS_CTE` applies it in SQL, because the
    cards rung is an aggregate and a per-row Python fold would have meant
    handing every caller of :func:`choose_value` a second argument they could
    forget — and forgetting it would silently value an opened display at the
    price of a sealed one, which is exactly what plan §4.4 is about.

    ISO dates compare lexicographically, so ``substr(checked_on, 1, 10) >=
    cutoff`` in SQL and this comparison in Python are the same test over the
    same data. ``tests/test_collection.py`` sweeps a range of dates through both
    and asserts they agree, the way the canonical CTE is checked against
    :func:`scraper.history.resolve_canonical` — a vocabulary stated twice is
    only safe while something proves the two copies still say the same thing.
    """
    return (today - VALUATION_FRESH).isoformat()


def _fresh(checked_on, today) -> bool:
    """Is a hand-entered price still within :data:`VALUATION_FRESH`?

    A date in the future counts as fresh, not as stale: it is a typo in a form,
    and the honest reading of "checked tomorrow" is "checked". The opposite
    convention would silently retire the figure somebody just entered.
    """
    try:
        day = date.fromisoformat(str(checked_on)[:10])
    except (TypeError, ValueError):
        return False
    return day.isoformat() >= fresh_cutoff(today)


def choose_value(row, today) -> Value:
    """Apply the §5 ladder to one row of :func:`items`.

    The rungs, in order: a fresh hand-entered price on *this object*; a fresh one
    on its canonical product; the market floor; and failing all of those, what
    was paid for it — flagged, because a thing valued at its purchase price is a
    thing nobody has valued.

    "Fresh" is :data:`VALUATION_FRESH` old at most, and staleness makes a rung
    **unavailable** rather than degrading it in place: a four-month-old
    Cardmarket figure stops being the answer and the object is badged, which is
    exactly what makes the re-check queue worth opening. Carrying the stale
    number instead would keep the total smooth and let it drift arbitrarily far
    from the truth with nothing on the screen to say so.

    An aged-out rung is skipped, **not** a floor the walk stops at. A damaged
    box appraised at 95 € in January, whose group was re-checked at 150 € last
    week, is worth about 150 € and not the 195,90 € the shops are asking:
    stopping at the stale rung would skip a better answer to reach a worse one,
    and a *replacement* cost at that (see :data:`RUNG_MEANING`). What survives
    the skip is the flag — something hand-entered has expired, and that is a
    fact about the object whichever rung ends up winning.
    **Once a box has been opened the two sealed rungs stop applying**, and that
    is plan §4.4 rather than a refinement. ``canonique`` and ``marche`` both
    price a *sealed* copy of the product — an estimate somebody typed against
    the group, and what the shops are asking for one today. An opened display is
    not that product any more: nobody pays 199 € for a box whose packs are on
    the table. Leaving those rungs in the walk would hold an opened display at
    the sealed price for ever, which is precisely the flattering answer §4.1
    exists to refuse, and it would also make the "open it or keep it sealed?"
    report meaningless — opening would cost nothing on the dashboard.

    So an opened box is worth **what came out of it**, and failing that, what it
    cost — flagged as unvalued, which is the honest thing to say about a box
    somebody opened and never wrote down. An item-scoped estimate still wins
    over the cards: it is a human looking at this specific object and saying
    what they think it is worth, which is more specific than a sum of parts.
    """
    opened = row["state"] == "ouvert" or bool(row["n_cartes_total"])
    stale_on = None
    for rung, amount, checked in (
        ("item", row["val_item"], row["val_item_le"]),
        ("canonique", row["val_canon"], row["val_canon_le"]),
    ):
        if rung == "canonique" and opened:
            # A group estimate is about a sealed copy; see above.
            continue
        if amount is None or not checked:
            continue
        if _fresh(checked, today):
            return Value(float(amount), rung, checked_on=checked, stale_on=stale_on)
        # Remembered, so the screens can say *why*: "estimation de janvier,
        # périmée" is actionable, and it is what the re-check queue is built on.
        # The first one seen wins the report, which is the most specific.
        stale_on = stale_on or checked

    if opened:
        # Aged-out card prices are *unavailable*, not carried quietly — the same
        # rule as the two rungs above, and reported the same way. A box whose
        # four chases were all priced in January therefore falls to its purchase
        # price wearing a badge, rather than holding a January total for ever.
        stale_on = stale_on or row["cartes_perimee_le"]
        if row["n_cartes_estimees"]:
            return Value(
                float(row["cartes_eur"] or 0.0), "cartes", stale_on=stale_on
            )
    elif row["prix_marche"] is not None:
        return Value(float(row["prix_marche"]), "marche", stale_on=stale_on)
    if row["unit_cost_eur"] is not None:
        return Value(float(row["unit_cost_eur"]), "achat", stale_on=stale_on)
    return Value(None, None, stale_on=stale_on)


def items(conn, *, order_id=None, item_id=None, states=None, today=None):
    """Every owned unit, with everything the ladder needs, newest first.

    One statement across both databases — which is what the read-only attach
    bought. The alternative, fetching ids here and asking ``history`` for prices
    in a second pass, is the same query written twice with a chance to disagree.

    ``today`` is here because the cards rung is an aggregate, so its freshness
    has to be decided inside the query — see :func:`fresh_cutoff`. It defaults to
    the real day, which is what every caller outside a test means; a test injects
    one, the way ``create_app(config, clock=…)`` does on the read-only site.

    Named parameters throughout, and not by preference: the cutoff is bound six
    times inside the CTEs and the filters bind after it, and SQLite's driver
    refuses a statement that mixes ``?`` with ``:name``.
    """
    today = today or datetime.now(timezone.utc).date()
    where = []
    params: dict = {"seuil": fresh_cutoff(today)}
    if order_id is not None:
        where.append("i.order_id = :order_id")
        params["order_id"] = order_id
    if item_id is not None:
        where.append("i.id = :item_id")
        params["item_id"] = item_id
    if states:
        names = [f"etat{index}" for index, _ in enumerate(states)]
        where.append(f"i.state IN ({', '.join(':' + name for name in names)})")
        params.update(zip(names, states))
    sql = _ITEMS_SQL
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    sql += " ORDER BY i.acquired_on DESC, i.id DESC"
    return conn.execute(sql, params).fetchall()


def item(conn, item_id: int, *, today=None):
    rows = items(conn, item_id=item_id, today=today)
    return rows[0] if rows else None


_SNAPSHOT_SQL = f"""
WITH RECURSIVE {_CANON_CTE}, {_MARKET_CTE}
SELECT cp.id, cp.display_name, cp.game, cp.set_code, cp.product_type,
       cp.language, cp.product_key, marche.plancher, marche.n_sites
FROM {H}.canonical_products cp
LEFT JOIN marche ON marche.cid = cp.id
WHERE cp.id = ?
"""


def canonical_snapshot(conn, canonical_id):
    """One canonical product's identity and its current market floor, or None.

    What the "ajouter à ma collection" button needs and nothing more: plan §4.8
    is that most past purchases came from shops already scraped, so the name,
    the game, the set, the type, the language and today's cheapest price are all
    already known and the human should only have to type the date and what they
    actually paid. Resolved through the tombstone chain first, so the button on
    a merged-away page still fills the form with the keeper.
    """
    resolved = history.resolve_canonical(conn, _storable_id(canonical_id))
    if resolved is None:
        return None
    return conn.execute(_SNAPSHOT_SQL, (resolved,)).fetchone()


def orders(conn):
    """Every order, newest first, with the units it brought in."""
    return conn.execute(
        "SELECT o.*, COUNT(i.id) AS n_objets, "
        "       SUM(COALESCE(i.unit_cost_eur, 0)) AS objets_eur "
        "FROM orders o LEFT JOIN items i ON i.order_id = o.id "
        "GROUP BY o.id ORDER BY o.placed_on DESC, o.id DESC"
    ).fetchall()


def order(conn, order_id: int):
    rows = [row for row in orders(conn) if row["id"] == order_id]
    return rows[0] if rows else None


def order_lines(conn, order_id: int) -> list[dict]:
    """The order's units folded back into editable lines, one per ``lot_key``.

    The inverse of the form :func:`record_order` unfolds: a line's ``quantity``
    is the lot's unit count, and its ``unit_price`` is reconstructed from the
    stored ``unit_cost`` (which has the postage folded in) by scaling back by the
    order's ``items_total / total``. Exact when nothing but the goods was paid;
    at most a cent out on an order carrying postage, and only for the value the
    edit form prefills and the human confirms before saving.

    Each line also carries the encumbrance counts the edit screen needs, so it
    can warn that a re-cost will move a realised gain and refuse to shrink a lot
    past them. ``n_sold``/``n_opened``/``n_valued`` are the three named
    refusals; ``n_locked`` is :func:`_encumbered`'s wider union, which also
    counts a unit whose own human-owned columns have been filled in.
    """
    head = conn.execute(
        "SELECT items_total, total FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    if head is None:
        return []
    total = head["total"] or 0
    scale = ((head["items_total"] or 0) / total) if total else 1.0

    groups: dict[str, list] = {}
    for row in conn.execute(
        "SELECT * FROM items WHERE order_id = ? ORDER BY id", (order_id,)
    ):
        groups.setdefault(row["lot_key"], []).append(row)

    lines = []
    for lot_key, items in groups.items():
        count = len(items)
        sum_cost = sum((it["unit_cost"] or 0) for it in items)
        first = items[0]
        lines.append(
            {
                "lot_key": lot_key,
                "label": first["label"],
                "unit_price": round(sum_cost / count * scale, 2) if count else 0.0,
                "quantity": count,
                "canonical_id": first["canonical_id"],
                "game": first["game"],
                "set_code": first["set_code"],
                "product_type": first["product_type"],
                "language": first["language"],
                "n_sold": sum(1 for it in items if _has_sale(conn, it["id"])),
                "n_opened": sum(1 for it in items if _has_cards(conn, it["id"])),
                "n_valued": sum(1 for it in items if _has_valuation(conn, it["id"])),
                "n_locked": sum(1 for it in items if _encumbered(conn, it["id"])),
            }
        )
    return lines


def sales(conn, *, item_id=None, card_id=None):
    """Sales, newest first — **both kinds, in one population**.

    A card sold out of an opened display is money that came in exactly as much
    as a display sold whole, and the dashboard links here as "le détail" of one
    realised figure. Phase B's review already caught that figure and this
    listing disagreeing once; the fix then, as now, is that there is one query
    and no filter between them.

    ``cout_eur`` is what the thing sold had cost, and it is **not** symmetric,
    because plan §4.4 says the cost of a container does not spread over its
    cards. A display's cost is its share of the order. A card's is what was
    spent on the card *itself* — its grading, and usually nothing — since the
    189 € stays on the box it came out of and is answered for there. Netting the
    box's cost against a card's sale would count that cost twice.

    A box sold with cards still inside carries **their** grading too, and only
    theirs: any card that was sold separately already netted its own, one row
    down. Without that term the money spent grading a card left in the box it
    was sold with is spent *zero* times — it leaves ``investi`` with the box and
    never reappears, inflating the realised gain, which is the flattering
    direction this file refuses everywhere else.
    """
    where, params = [], []
    if item_id is not None:
        where.append("s.item_id = ?")
        params.append(item_id)
    if card_id is not None:
        where.append("s.card_id = ?")
        params.append(card_id)
    sql = (
        "SELECT s.*, "
        "       COALESCE(i.label, c.name) AS label, "
        "       COALESCE(i.set_code, c.set_code) AS set_code, "
        "       COALESCE(i.game, boite.game) AS game, "
        "       c.item_id AS carte_de, boite.label AS boite, "
        "       CASE WHEN s.item_id IS NULL THEN COALESCE(c.grading_cost, 0) "
        "            ELSE COALESCE(i.unit_cost_eur, 0) + COALESCE(("
        "              SELECT SUM(reste.grading_cost) FROM cards reste "
        "              LEFT JOIN sales sienne ON sienne.card_id = reste.id "
        "              WHERE reste.item_id = i.id AND sienne.id IS NULL), 0) "
        "       END AS cout_eur, "
        "       (s.net_eur - (CASE WHEN s.item_id IS NULL "
        "            THEN COALESCE(c.grading_cost, 0) "
        "            ELSE COALESCE(i.unit_cost_eur, 0) + COALESCE(("
        "              SELECT SUM(reste.grading_cost) FROM cards reste "
        "              LEFT JOIN sales sienne ON sienne.card_id = reste.id "
        "              WHERE reste.item_id = i.id AND sienne.id IS NULL), 0) "
        "       END)) AS gain_eur "
        "FROM sales s "
        "LEFT JOIN items i ON i.id = s.item_id "
        "LEFT JOIN cards c ON c.id = s.card_id "
        "LEFT JOIN items boite ON boite.id = c.item_id"
    )
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    return conn.execute(
        sql + " ORDER BY s.sold_on DESC, s.id DESC", params
    ).fetchall()


def sale(conn, item_id: int):
    rows = sales(conn, item_id=item_id)
    return rows[0] if rows else None


def card_sale(conn, card_id: int):
    rows = sales(conn, card_id=card_id)
    return rows[0] if rows else None


_CARDS_SQL = f"""
WITH {_VAL_CARD_CTE}
SELECT c.*,
       boite.label AS objet, boite.state AS objet_etat,
       boite.order_id AS commande_id,
       v.amount_eur AS estime_eur, v.checked_on AS estime_le,
       v.source AS estime_source, v.url AS estime_url,
       s.id AS vente_id, s.sold_on AS vendu_le, s.channel AS vendu_ou,
       s.net_eur AS vendu_net_eur, s.gross AS vendu_brut,
       s.currency AS vendu_devise
FROM cards c
JOIN items boite ON boite.id = c.item_id
LEFT JOIN val_card v ON v.card_id = c.id
LEFT JOIN sales s ON s.card_id = c.id
"""


def cards(conn, *, item_id=None, card_id=None):
    """Card lines, with their newest hand-entered price and their sale.

    Notable cards first and the bulk line last, whatever the entry order: on
    screen the remainder is a footnote to the four cards that matter, and a
    board that sorts it into the middle by creation date reads as a list with a
    blank row in it.
    """
    where, params = [], []
    if item_id is not None:
        where.append("c.item_id = ?")
        params.append(item_id)
    if card_id is not None:
        where.append("c.id = ?")
        params.append(card_id)
    sql = _CARDS_SQL
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    sql += " ORDER BY c.is_bulk, c.id"
    return conn.execute(sql, params).fetchall()


def card(conn, card_id: int):
    rows = cards(conn, card_id=card_id)
    return rows[0] if rows else None


def card_value(row, today) -> Value:
    """What one card is worth: its own fresh price, or nothing.

    A one-rung ladder, and the missing rungs are the point. There is no market
    floor — plan §4.5: no scraper here follows singles, ``japondemande``
    explicitly excludes them, so card pricing is 100% manual and that is a
    choice rather than a shortfall (§4.7: Cardmarket has no public API and
    scraping it is against their terms). And there is no purchase price, because
    §4.4 says the cost of a box does not spread over its cards — the 189 € stays
    on the display and is answered for there.

    So an un-priced card is worth *nothing recorded*, not zero: the difference
    is what lets :func:`opening` say "4 cartes, 2 estimées" instead of quietly
    reporting a total made of half the rows.
    """
    checked = row["estime_le"]
    if row["estime_eur"] is None or not checked:
        return Value(None, None)
    if _fresh(checked, today):
        return Value(float(row["estime_eur"]), "carte", checked_on=checked)
    return Value(None, None, stale_on=checked)


class Opening(NamedTuple):
    """Plan §4.4's report for one box: what it cost, what it gave back.

    "Ce display m'a coûté 189 €, il a rendu 240 € de cartes." Repeated over ten
    displays that answers *faut-il ouvrir ou garder scellé ?* out of the owner's
    own data rather than a forum's opinion — which the plan calls the feature
    the request describes without naming.

    **The two halves of what came back are never one number**, the same rule the
    dashboard follows: ``realise_eur`` is money that arrived when a card was
    sold, ``estime_eur`` is a guess about cards still in the binder. ``rendu_eur``
    is a property over both so it cannot drift from the pair printed beside it.

    ``cout_eur`` counts **all** grading, held and sold alike, because the
    question is what this box has cost in total. That is not the same split the
    portfolio uses — there a sold card's grading is netted against its own sale
    and a held card's sits in ``investi`` — but the two never double-count, and
    ``gain_eur`` here is exactly this box's contribution to ``latente_eur`` plus
    its contribution to ``realisee_eur``. ``tests/test_collection.py`` asserts
    that identity, because it is the only thing making these two screens
    describe one collection.
    """

    item_id: int
    label: str
    opened_on: str | None
    achat_eur: float
    gradation_eur: float
    n_cartes: int
    n_vrac: int
    n_estimees: int
    n_sans_prix: int
    n_vendues: int
    estime_eur: float
    realise_eur: float
    stale_on: str | None

    @property
    def cout_eur(self) -> float:
        return round(self.achat_eur + self.gradation_eur, 2)

    @property
    def rendu_eur(self) -> float:
        return round(self.estime_eur + self.realise_eur, 2)

    @property
    def gain_eur(self) -> float:
        return round(self.rendu_eur - self.cout_eur, 2)

    @property
    def renseignee(self) -> bool:
        """Is there enough here to judge the opening at all?

        A box opened and never typed up returns 0 € and would read as the worst
        purchase ever made. Counting only openings that carry at least one price
        is ``/boutiques``' sample-size rule, applied to the one screen whose
        whole purpose is a verdict.

        Money that actually came in counts as knowing something, whether it came
        from a card or from selling the box on — hence ``realise_eur`` rather
        than a card count.
        """
        return bool(self.n_estimees or self.n_vendues or self.realise_eur)

    @property
    def stale(self) -> bool:
        return self.stale_on is not None


class Openings(NamedTuple):
    """Every opening, and the verdict over the ones that can be judged.

    **The totals cover the judgeable ones only**, which is the same population
    the verdict counts, and it took a review to see why that matters: summing
    every line put "945,00 € dépensés, 240,00 € rendus, −705,00 €" directly
    above a sentence explaining that a box nobody has typed up returns 0 € and
    must not be judged. The headline was the exact distortion the note under it
    disclaimed — and the more openings were entered, the worse the number got.

    What the untyped ones cost is kept as ``cout_en_attente_eur`` and printed
    separately, because it is a real amount and hiding it would be its own kind
    of flattery: it is work waiting to be done, not money that never left.
    """

    lignes: tuple
    achat_eur: float
    gradation_eur: float
    estime_eur: float
    realise_eur: float
    n_renseignees: int
    n_rentables: int
    n_en_attente: int
    cout_en_attente_eur: float

    @property
    def cout_eur(self) -> float:
        return round(self.achat_eur + self.gradation_eur, 2)

    @property
    def rendu_eur(self) -> float:
        return round(self.estime_eur + self.realise_eur, 2)

    @property
    def gain_eur(self) -> float:
        return round(self.rendu_eur - self.cout_eur, 2)


def _opening(row, lignes, today) -> Opening:
    """Fold one box and its cards into the report.

    **A box that was itself sold went with whatever was still inside it**, so
    its own net counts as part of what the opening returned and its remaining
    cards stop being an estimate about something on the shelf. Without both
    halves of that the report shows a cost with no matching return — the box you
    opened, emptied and sold on reads as a total loss — and the aggregate at the
    top of ``/collection/ouvertures`` would take a denominator whose numerator
    went somewhere else.

    With them, this box's ``gain_eur`` stays exactly its contribution to the
    dashboard's latent gain plus its contribution to the realised one, sold or
    held, which is the identity the tests pin.
    """
    achat = float(row["unit_cost_eur"] or 0.0)
    vendue = row["vente_id"] is not None
    gradation = estime = realise = 0.0
    n_cartes = n_vrac = n_estimees = n_sans_prix = n_vendues = 0
    stale_on = None
    if vendue:
        realise += float(row["vendu_net_eur"] or 0.0)
    for ligne in lignes:
        gradation += float(ligne["grading_cost"] or 0.0)
        if ligne["is_bulk"]:
            n_vrac += int(ligne["quantity"] or 0)
        else:
            n_cartes += 1
        if ligne["vente_id"] is not None:
            n_vendues += 1
            realise += float(ligne["vendu_net_eur"] or 0.0)
            # A sold card's estimate is not part of what the box still holds;
            # its money is in ``realise`` and counting both is the chase twice.
            continue
        value = card_value(ligne, today)
        if value.amount_eur is None:
            n_sans_prix += 1
        elif not vendue:
            n_estimees += 1
            estime += value.amount_eur
        stale_on = stale_on or value.stale_on
    return Opening(
        item_id=row["id"],
        label=row["label"],
        opened_on=row["opened_on"],
        achat_eur=round(achat, 2),
        gradation_eur=round(gradation, 2),
        n_cartes=n_cartes,
        n_vrac=n_vrac,
        n_estimees=n_estimees,
        n_sans_prix=n_sans_prix,
        n_vendues=n_vendues,
        estime_eur=round(estime, 2),
        realise_eur=round(realise, 2),
        stale_on=stale_on,
    )


def openings(conn, *, item_id=None, today=None) -> Openings:
    """Every opened box and what it gave back — plan §4.4, over the collection.

    An "opened" box is one whose state says so **or** one carrying card lines.
    The second half is not belt-and-braces: it is what keeps a box that was
    opened, emptied and then sold on the report, because the money its cards
    returned is still an answer to *was it worth opening?* long after the
    display itself has left the inventory.
    """
    today = today or datetime.now(timezone.utc).date()
    par_objet: dict = {}
    for ligne in cards(conn, item_id=item_id):
        par_objet.setdefault(ligne["item_id"], []).append(ligne)

    lignes = []
    for row in items(conn, item_id=item_id, today=today):
        mes_cartes = par_objet.get(row["id"], [])
        if not mes_cartes and row["state"] != "ouvert":
            continue
        lignes.append(_opening(row, mes_cartes, today))

    lignes.sort(key=lambda one: (one.opened_on or "", one.item_id), reverse=True)
    jugeables = [one for one in lignes if one.renseignee]
    en_attente = [one for one in lignes if not one.renseignee]
    return Openings(
        lignes=tuple(lignes),
        # Over ``jugeables``, not over ``lignes`` — see the class docstring.
        achat_eur=round(sum(one.achat_eur for one in jugeables), 2),
        gradation_eur=round(sum(one.gradation_eur for one in jugeables), 2),
        estime_eur=round(sum(one.estime_eur for one in jugeables), 2),
        realise_eur=round(sum(one.realise_eur for one in jugeables), 2),
        n_renseignees=len(jugeables),
        n_rentables=sum(1 for one in jugeables if one.gain_eur > 0),
        n_en_attente=len(en_attente),
        cout_en_attente_eur=round(sum(one.cout_eur for one in en_attente), 2),
    )


def opening(conn, item_id: int, *, today=None):
    """The report for one box, or ``None`` if it has not been opened."""
    found = openings(conn, item_id=item_id, today=today).lignes
    return found[0] if found else None


def valuations(conn, *, scope=None, target_id=None):
    """Hand-entered prices, newest first — the history behind one rung.

    A canonical target matches **the whole family**: every valuation whose
    stored id resolves to the same head, not only those written since the last
    merge. This is the read half of the fix in :data:`_VALUATION_CTE` — the
    ladder and this listing have to agree about which figures belong to a group,
    or the object page shows nothing to delete for the very valuation that is
    setting its value.
    """
    if scope == "canonical" and target_id is not None:
        return conn.execute(
            f"WITH RECURSIVE {_CANON_CTE} "
            "SELECT v.* FROM valuations v "
            "LEFT JOIN canon ON canon.id = v.canonical_id "
            "WHERE v.scope = 'canonical' "
            "  AND COALESCE(canon.head, v.canonical_id) = ? "
            "ORDER BY v.checked_on DESC, v.id DESC",
            (history.resolve_canonical(conn, target_id),),
        ).fetchall()

    where, params = [], []
    if scope:
        where.append("scope = ?")
        params.append(scope)
        if target_id is not None:
            column = {"item": "item_id", "card": "card_id"}.get(
                scope, "canonical_id"
            )
            where.append(f"{column} = ?")
            params.append(target_id)
    sql = "SELECT * FROM valuations"
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    return conn.execute(sql + " ORDER BY checked_on DESC, id DESC", params).fetchall()


class Portfolio(NamedTuple):
    """The dashboard, computed once so no two figures on it can disagree."""

    n_objets: int
    n_sortis: int
    n_lies: int
    n_perimes: int
    investi_eur: float
    valeur_eur: float
    remplacement_eur: float
    n_sans_valeur: int
    # Phase B — the three questions of plan §4.2, which are not a partition, and
    # the two halves of a gain.
    engage_eur: float
    attendu_eur: float
    depense_eur: float
    n_attendus: int
    n_vendus: int
    realisee_eur: float
    ventes_eur: float
    # Phase C — what the openings add to the picture.
    n_ouverts: int
    n_cartes_vendues: int
    gradation_eur: float
    par_echelon: tuple
    par_jeu: tuple
    par_etat: tuple
    par_extension: tuple

    @property
    def latente_eur(self) -> float:
        """The gain that is still only an estimate: what is held, less its cost.

        A property and not a stored field, so it cannot drift from the two
        numbers it is made of — the mistake ``Value.stale`` was already caught
        making once.
        """
        return round(self.valeur_eur - self.investi_eur, 2)


def portfolio(conn, *, today=None, rows=None) -> Portfolio:
    """Invested, worth, and the breakdown that says what the worth is made of.

    Folded in Python over :func:`items` rather than computed as five SQL
    aggregates, and that is the point: every figure here is a sum over
    :func:`choose_value`'s answers, so the total and the provenance line under it
    cannot come from two different notions of what an item is worth. Hundreds of
    rows, once per page — nowhere near the cost of being wrong.

    ``remplacement_eur`` is the second column plan §4.1 insists on: the market
    floor summed over everything that *has* one, whatever rung that item's own
    value came from. "What would it cost to buy this collection again" and "what
    would it fetch" are different questions, and this page answers both rather
    than blending them into one flattering number.

    **Only :data:`HELD_STATES` count, and only from an order that happened.** An
    object sold, lost or given away is not part of what you own, and neither is
    one from an order that was cancelled — it never arrived. Leaving either in
    overstates all three columns at once. ``n_sortis`` is how many were left
    out, so the screen can say so instead of quietly disagreeing with the
    inventory below it.

    **The money is counted per order, not per object**, because that is the
    grain a bank statement has. ``engage`` / ``attendu`` / ``depense`` are plan
    §4.2's three questions and deliberately overlap: an order paid for and not
    yet delivered is both spent and awaited, and forcing them into a partition
    under-reports one of them.

    ``realisee_eur`` is the gain that actually happened — what the sales
    returned, less what those objects cost — against ``latente_eur``, which is
    an estimate about things still on the shelf. Printing one number for both is
    how a portfolio comes to look realised when it is not.
    """
    today = today or datetime.now(timezone.utc).date()
    rows = items(conn, today=today) if rows is None else rows
    held = [
        row
        for row in rows
        if row["state"] in HELD_STATES
        and (row["commande_etat"] or "") not in DEAD_ORDER_STATUSES
    ]

    investi = valeur = remplacement = gradation = 0.0
    n_lies = n_perimes = n_sans_valeur = n_ouverts = 0
    echelons: dict = {rung: [0, 0.0] for rung in (*RUNGS, None)}
    jeux: dict = {}
    etats: dict = {}
    extensions: dict = {}

    for row in held:
        value = choose_value(row, today)
        # Grading is money that left the bank for something still on the shelf,
        # so it belongs in what was invested — plan §4.9 calls a PSA submission
        # an investment and it is one. Only *held* cards count: once a card is
        # sold, what it cost to grade is netted against its own sale instead,
        # exactly as a display's purchase price is. Counted in both places it
        # would be spent twice.
        grade_cost = float(row["gradation_eur"] or 0.0)
        gradation += grade_cost
        cost = float(row["unit_cost_eur"] or 0.0) + grade_cost
        investi += cost
        if row["state"] == "ouvert" or row["n_cartes_total"]:
            n_ouverts += 1
        if row["cid"] is not None:
            n_lies += 1
        if value.stale:
            n_perimes += 1
        if row["prix_marche"] is not None:
            remplacement += float(row["prix_marche"])
        bucket = echelons[value.rung]
        bucket[0] += 1
        if value.amount_eur is None:
            n_sans_valeur += 1
        else:
            valeur += value.amount_eur
            bucket[1] += value.amount_eur

        for table, key in (
            (jeux, row["game"] or ""),
            (etats, row["state"] or ""),
            (extensions, row["set_code"] or ""),
        ):
            cell = table.setdefault(key, [0, 0.0, 0.0])
            cell[0] += 1
            cell[1] += cost
            cell[2] += value.amount_eur or 0.0

    def _rows(table):
        # Heaviest first: on every one of these tables the question is "where is
        # the money", and plan §4.9 calls the answer the only risk measure a card
        # portfolio has.
        return tuple(
            {
                "cle": key,
                "n": cell[0],
                "investi_eur": round(cell[1], 2),
                "valeur_eur": round(cell[2], 2),
            }
            for key, cell in sorted(table.items(), key=lambda kv: (-kv[1][2], kv[0]))
        )

    # --- the money, per order ------------------------------------------------
    engage = attendu = depense = 0.0
    n_attendus = 0
    for row in orders(conn):
        status = row["status"] or ""
        total = float(row["total_eur"] or 0.0)
        if status in DEAD_ORDER_STATUSES:
            continue
        if status in COMMITTED_STATUSES:
            engage += total
        if status in AWAITED_STATUSES:
            attendu += total
            n_attendus += 1
        if status in CHARGED_STATUSES:
            depense += total

    # --- and the gain that actually happened ---------------------------------
    #
    # **Literally the rows ``/collection/ventes`` renders**, and that is the
    # point rather than a convenience. Phase B's review caught this figure and
    # that listing disagreeing about the same sales; the fix was to remove the
    # filter between them, and reading the same function now makes it structural
    # instead of a property two pieces of code have to keep agreeing on. It also
    # brings card sales in for free — money out of an opened display is money.
    #
    # ``gain_eur`` is computed there, per row, against the right cost basis:
    # a display's share of its order, a card's grading and nothing else, because
    # plan §4.4 leaves the box's cost on the box.
    vendus = sales(conn)
    ventes = sum(float(row["net_eur"] or 0.0) for row in vendus)
    realisee = sum(float(row["gain_eur"] or 0.0) for row in vendus)

    return Portfolio(
        n_objets=len(held),
        n_sortis=len(rows) - len(held),
        n_lies=n_lies,
        n_perimes=n_perimes,
        investi_eur=round(investi, 2),
        valeur_eur=round(valeur, 2),
        remplacement_eur=round(remplacement, 2),
        n_sans_valeur=n_sans_valeur,
        engage_eur=round(engage, 2),
        attendu_eur=round(attendu, 2),
        depense_eur=round(depense, 2),
        n_attendus=n_attendus,
        n_vendus=len(vendus),
        realisee_eur=round(realisee, 2),
        ventes_eur=round(ventes, 2),
        n_ouverts=n_ouverts,
        n_cartes_vendues=sum(1 for row in vendus if row["card_id"] is not None),
        gradation_eur=round(gradation, 2),
        par_echelon=tuple(
            {"echelon": rung, "n": echelons[rung][0],
             "valeur_eur": round(echelons[rung][1], 2)}
            for rung in (*RUNGS, None)
            if echelons[rung][0]
        ),
        par_jeu=_rows(jeux),
        par_etat=_rows(etats),
        par_extension=_rows(extensions),
    )


# --- keeping a copy ----------------------------------------------------------


def backup(db, dest_dir, *, keep_days: int = BACKUP_KEEP_DAYS, today=None):
    """A dated, verified copy of the collection database.

    :func:`scraper.history.backup` does the work, under this file's own name
    stem and retention. Not re-implemented here, because the three things that
    function gets right — SQLite's online-backup API rather than ``cp`` (WAL
    means a file copy is silently torn), a read-only source, and
    verify-then-rename so a crash cannot leave a truncated file wearing today's
    name — are exactly the three a second copy would eventually get wrong in
    only one place.

    **This is not the backup that matters most.** The copy that does is off the
    box: this file is the only record of a purchase history, ``state/`` is
    gitignored, and the private GitHub repo cannot play that role because
    personal financial data is not published there. See ``docs/collection.md``.
    """
    return history.backup(
        Path(db),
        Path(dest_dir),
        keep_days=keep_days,
        today=today,
        prefix=BACKUP_PREFIX,
    )


def main(argv=None) -> int:
    """``python -m scraper.collection [--backup]``.

    With no argument it prints what the collection holds and what it is worth —
    the dashboard, on a terminal, which is also the quickest way to check that a
    box's two databases are the pair they are supposed to be.
    """
    import argparse

    import config

    parser = argparse.ArgumentParser(description="Collection database.")
    parser.add_argument(
        "--backup",
        action="store_true",
        help="write a dated copy into backups/ and prune old ones",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=BACKUP_KEEP_DAYS,
        help=f"prune backups older than this many days (default: {BACKUP_KEEP_DAYS})",
    )
    args = parser.parse_args(argv)
    path = db_path(config.STATE_DIR)

    if args.backup:
        if not path.exists():
            print(f"rien à sauvegarder : {path} n'existe pas")
            return 1
        result = backup(
            path, Path(config.BASE_DIR) / "backups", keep_days=args.keep_days
        )
        print(f"copie : {result.path} ({result.size / 1024:.0f} Kio)")
        for pruned in result.pruned:
            print(f"  retiré : {pruned.name}")
        return 0

    conn = connect(path, history_db=history.db_path(config.STATE_DIR))
    try:
        stats = portfolio(conn)
    finally:
        conn.close()
    print(f"{stats.n_objets} objet(s), {stats.n_lies} lié(s) à un produit")
    print(f"investi      : {stats.investi_eur:.2f} €")
    print(f"valeur       : {stats.valeur_eur:.2f} €")
    print(f"remplacement : {stats.remplacement_eur:.2f} €")
    print(f"plus-value latente  : {stats.latente_eur:+.2f} €")
    if stats.n_vendus:
        print(
            f"plus-value réalisée : {stats.realisee_eur:+.2f} € "
            f"sur {stats.n_vendus} vente(s)"
        )
    print(
        f"engagé {stats.engage_eur:.2f} € · attendu {stats.attendu_eur:.2f} € "
        f"({stats.n_attendus} commande(s)) · dépensé {stats.depense_eur:.2f} €"
    )
    for row in stats.par_echelon:
        label = RUNG_LABELS[row["echelon"]]
        print(f"  {row['n']:4d} × {label:26s} {row['valeur_eur']:10.2f} €")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

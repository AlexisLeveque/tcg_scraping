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
SCHEMA_VERSION = 2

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
VALUATION_SCOPES = ("canonical", "item")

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
# stamping its number. There is only one of them today. The shape is copied
# anyway rather than a bare ``CREATE TABLE IF NOT EXISTS`` at startup, because
# the second migration is the one that has to be right, and a ladder that starts
# existing at version 2 has no version-1 rung to have been tested against.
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
        removed = conn.execute(
            "DELETE FROM items WHERE order_id = ?", (order_id,)
        ).rowcount
        conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return removed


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


def _has_sale(conn, item_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sales WHERE item_id = ?", (item_id,)
        ).fetchone()
        is not None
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


def record_sale(
    conn,
    *,
    item_id: int,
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
    """Record that one owned unit was sold, and mark it sold in the same breath.

    The state change is **not** left to the caller. An object with a sale and a
    state of ``scellé`` is a contradiction the rest of this module would then
    have to cope with — it would be counted as owned *and* as realised — and the
    only way two facts about one object never disagree is for one transaction to
    write both.

    Refuses a second sale of the same unit, by index rather than by check: an
    ``items`` row is one physical object, so it sells once. That also makes a
    double-clicked form harmless.
    """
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

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT state FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            raise CollectionError(f"objet introuvable : {item_id}")
        existing = conn.execute(
            "SELECT sold_on FROM sales WHERE item_id = ?", (item_id,)
        ).fetchone()
        if existing is not None:
            raise CollectionError(
                f"cet objet a déjà été vendu le {existing['sold_on']}"
            )
        conn.execute(
            "INSERT INTO sales (item_id, sold_on, channel, currency, gross, fees, "
            "shipping_paid, net, net_eur, state_before, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item_id, sold_on, _clean(channel), currency,
                _cents(gross) / 100, _cents(fees) / 100,
                _cents(shipping_paid) / 100, net, net_eur,
                row["state"], _clean(note), stamp,
            ),
        )
        sale_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("UPDATE items SET state = 'vendu' WHERE id = ?", (item_id,))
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
            "SELECT item_id, state_before FROM sales WHERE id = ?", (sale_id,)
        ).fetchone()
        if row is None:
            raise CollectionError(f"vente introuvable : {sale_id}")
        conn.execute("DELETE FROM sales WHERE id = ?", (sale_id,))
        restored = row["state_before"] or "scellé"
        conn.execute(
            "UPDATE items SET state = ? WHERE id = ?", (restored, row["item_id"])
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
    """
    status = _one_of(status, ORDER_STATUSES, field="état")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if status in DEAD_ORDER_STATUSES:
            sold = conn.execute(
                "SELECT COUNT(*) FROM sales s JOIN items i ON i.id = s.item_id "
                "WHERE i.order_id = ?",
                (order_id,),
            ).fetchone()[0]
            if sold:
                raise CollectionError(
                    f"cette commande a {sold} objet(s) vendu(s) : elle ne peut pas "
                    "être annulée sans effacer ce que ces ventes ont rapporté. "
                    "Retirer les ventes d'abord si elles n'ont pas eu lieu."
                )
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
    else:
        # Resolved through the tombstone chain for the same reason the attach
        # is: a valuation typed against a group that is later merged must keep
        # applying to the product, not to a row nothing points at any more.
        target = history.resolve_canonical(conn, target)

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO valuations (scope, canonical_id, item_id, source, "
            "amount, currency, amount_eur, checked_on, url, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                scope,
                target if scope == "canonical" else None,
                target if scope == "item" else None,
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
RUNGS = ("item", "canonique", "marche", "achat")

RUNG_LABELS = {
    "item": "estimation sur cet objet",
    "canonique": "estimation saisie",
    "marche": "prix boutique",
    "achat": "prix d'achat",
    None: "non valorisé",
}

#: What each rung is an answer to, printed under a total. Plan §4.1's whole
#: point: a shop price is a *replacement* cost, not a resale value, and a
#: dashboard that sums the two under one heading flatters the portfolio
#: systematically. These labels are what keep a reader able to tell which of the
#: two they are looking at.
RUNG_MEANING = {
    "item": "revente",
    "canonique": "revente",
    "marche": "remplacement",
    "achat": "aucune",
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

_ITEMS_SQL = f"""
WITH RECURSIVE {_CANON_CTE}, {_MARKET_CTE}, {_VALUATION_CTE}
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
       s.currency AS vendu_devise
FROM items i
LEFT JOIN canon ON canon.id = i.canonical_id
LEFT JOIN {H}.canonical_products cp ON cp.id = COALESCE(canon.head, i.canonical_id)
LEFT JOIN marche ON marche.cid = COALESCE(canon.head, i.canonical_id)
LEFT JOIN val_item vi ON vi.item_id = i.id
LEFT JOIN val_canon vc ON vc.cid = COALESCE(canon.head, i.canonical_id)
LEFT JOIN orders o ON o.id = i.order_id
LEFT JOIN sales s ON s.item_id = i.id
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
    return (today - day) <= VALUATION_FRESH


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
    """
    stale_on = None
    for rung, amount, checked in (
        ("item", row["val_item"], row["val_item_le"]),
        ("canonique", row["val_canon"], row["val_canon_le"]),
    ):
        if amount is None or not checked:
            continue
        if _fresh(checked, today):
            return Value(float(amount), rung, checked_on=checked, stale_on=stale_on)
        # Remembered, so the screens can say *why*: "estimation de janvier,
        # périmée" is actionable, and it is what the re-check queue is built on.
        # The first one seen wins the report, which is the most specific.
        stale_on = stale_on or checked

    if row["prix_marche"] is not None:
        return Value(float(row["prix_marche"]), "marche", stale_on=stale_on)
    if row["unit_cost_eur"] is not None:
        return Value(float(row["unit_cost_eur"]), "achat", stale_on=stale_on)
    return Value(None, None, stale_on=stale_on)


def items(conn, *, order_id=None, item_id=None, states=None):
    """Every owned unit, with everything the ladder needs, newest first.

    One statement across both databases — which is what the read-only attach
    bought. The alternative, fetching ids here and asking ``history`` for prices
    in a second pass, is the same query written twice with a chance to disagree.
    """
    where, params = [], []
    if order_id is not None:
        where.append("i.order_id = ?")
        params.append(order_id)
    if item_id is not None:
        where.append("i.id = ?")
        params.append(item_id)
    if states:
        where.append(f"i.state IN ({', '.join('?' * len(states))})")
        params.extend(states)
    sql = _ITEMS_SQL
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    sql += " ORDER BY i.acquired_on DESC, i.id DESC"
    return conn.execute(sql, params).fetchall()


def item(conn, item_id: int):
    rows = items(conn, item_id=item_id)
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


def sales(conn, *, item_id=None):
    """Sales, newest first, with the object each one emptied off the shelf."""
    where, params = [], []
    if item_id is not None:
        where.append("s.item_id = ?")
        params.append(item_id)
    sql = (
        "SELECT s.*, i.label, i.unit_cost_eur, i.set_code, i.game, "
        "       (s.net_eur - COALESCE(i.unit_cost_eur, 0)) AS gain_eur "
        "FROM sales s JOIN items i ON i.id = s.item_id"
    )
    if where:
        sql += f" WHERE {' AND '.join(where)}"
    return conn.execute(
        sql + " ORDER BY s.sold_on DESC, s.id DESC", params
    ).fetchall()


def sale(conn, item_id: int):
    rows = sales(conn, item_id=item_id)
    return rows[0] if rows else None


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
            column = "item_id" if scope == "item" else "canonical_id"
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
    rows = items(conn) if rows is None else rows
    held = [
        row
        for row in rows
        if row["state"] in HELD_STATES
        and (row["commande_etat"] or "") not in DEAD_ORDER_STATUSES
    ]

    investi = valeur = remplacement = 0.0
    n_lies = n_perimes = n_sans_valeur = 0
    echelons: dict = {rung: [0, 0.0] for rung in (*RUNGS, None)}
    jeux: dict = {}
    etats: dict = {}
    extensions: dict = {}

    for row in held:
        value = choose_value(row, today)
        cost = float(row["unit_cost_eur"] or 0.0)
        investi += cost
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
    # Every sale, with no status condition. There used to be one here, and it
    # made this figure disagree with ``/collection/ventes`` — which the dashboard
    # links to as "le détail" — about the same rows. The population is now the
    # same one by construction, because :func:`set_order_status` refuses to mark
    # an order dead while a sale hangs off it: a sale from a cancelled order is
    # not a case to filter out here, it is a state that cannot be reached.
    vendus = [row for row in rows if row["vente_id"] is not None]
    ventes = sum(float(row["vendu_net_eur"] or 0.0) for row in vendus)
    realisee = ventes - sum(float(row["unit_cost_eur"] or 0.0) for row in vendus)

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

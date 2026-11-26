---
paths:
  - "scraper/collection.py"
  - "web/collection.py"
  - "web/templates/collection/**"
  - "tests/test_collection.py"
  - "tests/test_web_collection.py"
  - "docs/collection.md"
  - "docs/collection-plan.md"
---

_Moved verbatim from the root `CLAUDE.md`._

## The collection (`scraper/collection.py` + `/collection`)

The fleet answers "what is for sale and at what price"; this answers **what was bought,
where the money went, what is still sealed, what came out of the ones that were
opened, and what it is worth**. Phases A, B and C of `docs/collection-plan.md`, landed
2026-09-01. Operating note, the ladder in full, and
the backup: **`docs/collection.md`**. Only what constrains a change is here.

- **It is a second database, `state/collection.db`, and it is the one file in the
  project that does not regenerate.** `--backfill` re-seeds the price history from
  `state/*.json` and `--reclassify`/`--remap` rewrite whole columns of it; there is no
  equivalent here, because every row is a fact somebody typed about their own money.
  Hence a retention of **365 days** against `history.db`'s 30, and hence the copy off
  the box, which is a manual arrangement rather than code and is the backup that
  matters. `python -m scraper.collection --backup` is `history.backup` under another
  name stem; the two pruners share `backups/` and are blind to each other's files.
- **Prices are read across a read-only ATTACH.** `collection.connect(…,
  history_db=…)` attaches `history.db` as `h` with `?mode=ro`, so the valuation ladder
  is one statement spanning both files *and* the screens are structurally unable to
  write a price — measured, SQLite 3.40.1: `UPDATE h.…` answers "attempt to write a
  readonly database". The cost is that foreign keys do not cross databases, so
  `items.canonical_id` is unconstrained and resolved through the tombstone chain on
  every read, which every existing read already does anyway.
- **One row per physical unit; there is no `quantity` column.** Four displays bought
  together diverge — one opened, one sold, two kept — and every design that starts with
  a count ends up implementing a split. The form takes a quantity and unfolds it into
  rows sharing a `lot_key`. The four classification columns are **denormalised onto the
  item** at attach time, so an unattached object stays filterable and a `--remap` can
  never rewrite an accounting row.
- **`unit_cost` includes the postage, and the parts sum to the whole exactly.** Worked
  in integer cents with a largest-remainder pass: what is being divided appeared on a
  bank statement. Without the allocation, "this display cost me 189 €" is wrong by the
  eight euros of postage, always in the flattering direction. A typed total that
  disagrees with items+port+frais−remise **wins** (it is what the bank saw) and the gap
  is shown rather than absorbed.
- **The value of an object is a ladder, and the rung is never dropped on the way to a
  template.** Item estimate → *the cards it produced* → group estimate → market floor →
  purchase price, all but the last two only while `VALUATION_FRESH` (30 days) old at
  most. A stale rung is
  **unavailable, not a floor the walk stops at**: skipping to a fresh group estimate
  beats falling to a shop price, which is both further from the truth and a
  *replacement* cost rather than a resale one (`RUNG_MEANING`). Hence two dates on a
  `Value` and not one — `checked_on` is when the figure that won was taken, `stale_on`
  when one that expired was, and they are different rows precisely when the skip
  happened. The dashboard prints three figures and never blends the last two — a total
  of shop prices called "the value of my collection" flatters the portfolio
  systematically, and printing what a total is made of is `/boutiques`' sample-size rule
  applied to money. All three count only `HELD_STATES`: an object sold or given away is
  not owned, and what the sale brought back is phase B's question.
- **Everything that reads a `canonical_id` here resolves the tombstone chain, valuations
  included.** `set_valuation` resolves at write time, so the row keeps the head of the
  day; the ladder and the object page resolve again at read time, because otherwise a
  later `/admin/fusion` silently drops every hand-entered price on the absorbed side —
  the total moves on its own and the figure is no longer even deletable. Same rule as
  "observations never move": a merge rewrites no history.
- **The market floor is `/p/{id}`'s "prix mini", derived from `models.ORDERABLE` and
  never restated.** Widening one copy of that vocabulary is exactly how the collection
  comes to say a display is worth 195,90 € while the product page says 199,00 €.
- **Once a box is opened, the two sealed rungs stop applying** (plan §4.4). Both price a
  *sealed* copy, and an opened display is not that product any more — so it is worth
  what came out of it, and failing that what it cost, badged as unvalued. Holding it at
  the sealed price makes opening free on the dashboard, which makes the whole "ouvrir ou
  garder scellé ?" report meaningless. Symmetrically, **the cost of a container never
  spreads over its cards**: the box stays the unit of cost, the cards are its product,
  and the 189 € is answered for on the box — netting it against a card's sale as well
  would spend it twice.
- **The bulk line is what decides whether this is used for three years or three weeks.**
  Nobody types 200 commons after every display; everybody types the four chases and "le
  reste : ~190 cartes, 8 €". It is a `cards` row with `is_bulk`, and it is the **only**
  thing here carrying a `quantity` — a notable card diverges the way a display does
  (graded, sold, kept), so it is one row apiece, which is `items`' no-quantity rule one
  level down. One bulk line per item, by unique index: "the rest" admits one answer, and
  two remainders add up silently.
- **A card price is a `valuations` row (`scope='card'`), never a column on `cards`.**
  One freshness window, one "périmée" badge, one re-check queue — a second price column
  means a second freshness rule, and two of those only ever drift apart. No scraper
  prices singles (`japondemande` excludes them), so this is 100% manual by design
  (§4.5/§4.7) and the schema's job is just to keep a Cardmarket link and a date.
- **Freshness is one rule with two consumers.** `collection.fresh_cutoff` is applied in
  Python for the item and group rungs and bound into `_CARDS_CTE` as `:seuil` for the
  cards rung, which is an aggregate and cannot be folded per row without handing every
  caller of `choose_value` an argument they could forget — and forgetting it prices an
  opened display as a sealed one. A test sweeps dates through both, the way the canonical
  CTE is checked against `history.resolve_canonical`.
- **Grading is money, and it is spent once.** `grade`/`grading_cost` on the card (§4.9):
  in `investi` while the card is held, out of it and netted inside that card's own sale
  once sold — the same journey a display's purchase price makes.
- **A sale and the state it implies are written by one transaction.** `record_sale`
  marks the object `vendu` itself, and `vendu` is not offered in the edit form's state
  list: an object carrying a sale and a state of `scellé` would be counted as owned
  *and* as realised. `state_before` rides on the sale so an undo restores what the
  object actually was rather than re-sealing every display that was opened before it
  sold. One sale per unit, enforced by a UNIQUE index — an `items` row is one physical
  object. The guard is **symmetric**: `vendu` cannot be set without a sale, and cannot
  be left while one stands, or the unit sits in the held totals and the realised ones
  at the same time.
- **`engagé` / `attendu` / `dépensé` are three questions and not a partition**, and
  they overlap deliberately: an order paid for and not delivered is both spent and
  awaited. This project exists because pre-orders are placed months before they ship and
  most French shops charge at dispatch, so folding them into one "spent" makes the
  dashboard disagree with a bank statement for a quarter. `annulé`/`remboursé` are in
  none of the three **and their items are not owned** — nothing arrived; the order stays
  in the history badged "hors totaux", because cancelling is a fact and deleting is for
  a typo. An order with a sale on it refuses to be deleted **or cancelled**: "never
  delivered" and "I sold it" cannot both be true, and the realistic route there is a
  partial refund on an order-wide status, so it refuses rather than picking. That
  refusal is what lets the realised figure and `/collection/ventes` be one population
  with no status filter between them.
- **Realised gain and latent gain are never one number.** One is money that came in
  (`sales.net_eur` less the cost of those objects, and the net subtracts the platform
  fee and the postage *the seller* paid); the other is an estimate about what is still
  on the shelf. `latente_eur` is a property derived from the two figures printed beside
  it, so it cannot drift from them. An opening's report splits the same way, and its
  `gain` is exactly that box's contribution to each — asserted by a test, because it is
  what makes the two screens describe one collection.
- **`portfolio`'s realised figure *is* `sales(conn)`** — literally the rows
  `/collection/ventes` renders. Phase B's review caught the two disagreeing once and the
  fix was to delete the filter between them; reading the same function makes it
  structural rather than a property two pieces of code have to keep agreeing on, and it
  brought card sales in for free. A sale is one item **or** one card, never both, by
  CHECK and by two partial unique indexes.
- **A verdict counts only what it can judge — and so do the totals printed above it.**
  `/collection/ouvertures` scores openings carrying at least one price and says how many
  that is; a box opened and never written up returns 0 € and would read as the worst
  purchase ever made. `/boutiques`' sample-size rule, on the screen whose whole purpose
  is a verdict. The headline sums the same population, which took a review to get right:
  summing every row put a large loss directly above the sentence explaining why such a
  row must not be judged, and it got worse with every opening entered. What the un-typed
  ones cost is printed separately — entry work outstanding, not money that never left.
- **A refusal must have a way out on the screen that raises it.** `delete_card` refuses
  while a hand-entered price stands, and no page listed card valuations — so a mistyped
  card that had been estimated once could never be deleted at all. Every guard in this
  module needs the undo it names to be reachable from the page that hits it.
- **Same gate, same guard as `/admin`.** One `APIRouter` with
  `dependencies=[Depends(admin_guard)]`, mounted only when `WEB_ADMIN_ENABLED` — plan
  §6, for a sharper reason than the review screens have: a host reading a *copy* of the
  database has no business rendering a purchase record, nor could it usefully write
  one. Every mutation is a function in `scraper/collection.py`, never inline SQL in a
  route, and a POST's FX conversion reads the `state/.fx.json` cache with a `fetch` that
  always raises — a form handler must not make an HTTPS call.


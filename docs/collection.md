# Ma collection — how it works, and what to do about the backup

Phase A of `docs/collection-plan.md`, in service. The plan is the *argument*; this is
the operating note — what exists, what the numbers mean, and the one thing on this page
that is not optional.

The fleet answers *"what is for sale, and at what price"*. This answers the other
half: **what was bought, where the money went, what is still sealed, and what it is
worth today**.

Landed 2026-09-01, over the live database, on the box, behind the same Discord gate as
the rest of the site. Phase B — the money that comes back, and the state an order is
in — landed the same day.

---

## The one thing that is not optional: a copy off the box

`state/collection.db` is **the only record of a purchase history**, and:

- `state/` is gitignored, so git is not a copy;
- the private GitHub repo cannot be made one — personal financial data is not published
  there, not even privately;
- unlike `history.db`, **nothing regenerates it**. `--backfill` re-seeds the price
  history from `state/*.json`, and `--reclassify` / `--remap` rewrite whole columns of
  it at will. There is no equivalent here and there never will be: every row is a fact
  somebody typed about their own money.

So there are two backups, and they are not the same job.

**On the box**, a dated verified copy beside the price history's, at 04:07 — ten
minutes before it, and both well clear of the `*/5` scrape:

```cron
7 4 * * * cd $HOME/Projects/card_scraping && .venv/bin/python -m scraper.collection --backup >/dev/null 2>>logs/cron.err
```

It is `scraper.history.backup` under a different name stem (`collection-YYYY-MM-DD.db`)
and a different retention, so it gets the same three things right — SQLite's online
backup API rather than `cp` (WAL means a file copy is silently torn), a read-only
source, and verify-then-rename so a crash cannot leave a truncated file wearing today's
name. `docs/web.md` → *Keeping a copy* has the reasoning; it is not repeated here.

The two pruners share `backups/` and are **blind to each other's files**: each only
recognises its own stem, and they keep different windows on purpose — 30 days for the
price history, whose window only has to outlast the gap between a bad edit and someone
noticing, and **365 days** here, where the failure to survive is a disk dying between
two off-box copies.

**Off the box** is the copy that matters, and it is a manual arrangement rather than
code, because it involves a destination this repository has no business knowing about.
Anything works — an `rsync` to another machine, a copy to an external disk, an encrypted
upload. The file is a few hundred kilobytes. What matters is that it happens and that
somebody would notice if it stopped.

---

## Where the data lives

`state/collection.db`, **beside** `state/history.db` and not inside it. §2 of the plan
gives four reasons; the operating consequences are:

- **It is opened with the price database attached read-only.** `scraper/collection.py`'s
  `connect()` does `ATTACH … ?mode=ro AS h`, so a valuation is one SQL statement across
  both files — and the collection screens are *structurally* unable to write a price.
  Measured on this box (SQLite 3.40.1): reads across the attach work, and any
  `UPDATE h.…` answers `attempt to write a readonly database`.
- **Foreign keys do not cross databases**, so `items.canonical_id` is an unconstrained
  reference resolved at read time through the tombstone chain, exactly as every existing
  read already does. An item attached to a group that is later merged away follows the
  chain to the keeper; the stored value is never rewritten.
- The two files are a **pair**. `web/app.py` derives the collection path from the
  history path rather than from `STATE_DIR`, so pointing the site at a database
  somewhere else takes the collection with it. Pointing them at two different
  directories would value a portfolio against prices nothing else on the site came from.
  `COLLECTION_DB_PATH` overrides, and nothing sets it.

Three tables: `orders` (the money that leaves), `items` (one row per **physical unit** —
no `quantity` column, because four displays bought together diverge), and `valuations`
(prices typed by hand). Schema v1, migrated by the same `PRAGMA user_version` ladder
`scraper/history.py` uses.

---

## What the numbers mean

The dashboard prints **three** figures, and they answer three different questions. The
mistake this is built to avoid (plan §4.1) is blending the last two:

| | what it is | question |
|---|---|---|
| **Investi** | sum of the unit costs | what left the account |
| **Valeur estimée** | the ladder below, per object | what it would fetch, where anybody has said |
| **Coût de remplacement** | the market floor, summed | what buying it all again would cost |

All three count **only what is still owned** — `scellé`, `ouvert`, `gradé`, and only
from an order that actually happened. An object sold, given away or lost leaves every
column; so does one from an order marked `annulé` or `remboursé`, because it never
arrived. The page says how many it left out. What a sale brought back is counted
separately, as realised gain. Everything excluded is still in the inventory, which is
where it belongs.

A shop price is a *replacement* cost — retailer's margin included — and is not what a
private sale fetches. A dashboard that sums shop prices and calls the total "the value
of my collection" flatters the portfolio systematically, every time, which is what most
trackers do.

### The ladder

Each object takes the **first available rung**:

1. a hand-entered price on *that object* (a damaged box, a graded copy);
2. **the cards that came out of it**, if it has been opened — see below;
3. a hand-entered price on its *canonical product* — typed once, applies to every copy
   owned;
4. the **market floor**: the cheapest price among the group's members whose *latest*
   observation is orderable. This is exactly the "prix mini" `/p/{id}` prints — the same
   vocabulary, derived from `models.ORDERABLE`, so the two pages cannot disagree;
5. failing all of that, what was paid, flagged as *not a valuation*.

**Once a box is opened, rungs 3 and 4 stop applying.** Both price a *sealed* copy of
the product, and an opened display is not that product any more — nobody pays 199 € for
a box whose packs are on the table. So an opened object is worth what came out of it,
and failing that what it cost, badged as unvalued. Holding it at the sealed price would
make opening free on the dashboard, which makes the whole "open it or keep it sealed?"
question unanswerable. An estimate on *that specific object* still wins: a human looking
at the thing is more specific than a sum of its parts.

A hand-entered price counts for **30 days** (`collection.VALUATION_FRESH`) — one
constant, because it decides three things that must never disagree: whether the ladder
uses that rung, whether the object is badged, and which rows a re-check queue would
show.

Past that, the rung becomes **unavailable and the walk continues** — it is not a floor
the walk stops at. A box appraised at 95 € in January whose group was re-checked at
150 € last week is worth about 150 €, not the 195,90 € the shops are asking; stopping
at the stale rung would skip a better answer to reach a worse one, and a replacement
cost at that. What survives the skip is the **badge**: "estimation périmée" says a
figure you entered has expired, which is the thing to go and re-check. It does not say
the number beside it is wrong.

Which is why a value carries **two dates and not one**: `checked_on` is when the figure
that won was taken, `stale_on` when one that has since expired was. They are different
rows exactly in the case above, and one field carrying whichever applied had the object
page print the winning date under "it no longer counts".

Rung 3 has a staleness of its own, and it is the site's usual one: a floor drawn from
listings the fleet has not served in 48 h is badged "annonces périmées", through the
same `is_stale` the product pages use. A discontinued product would otherwise sit in
both totals with nothing on the screen to say the shops stopped answering.

**A hand-entered group price survives a merge.** It is stored against whichever
canonical id was current the day it was typed, and both the ladder and the object page
resolve the tombstone chain when they read it — the same rule that lets `merge`
tombstone instead of delete. Without that, folding two groups together in `/admin/fusion`
silently dropped every valuation typed against the absorbed side: the portfolio total
moved on its own, and the figure vanished from the page that would have let you delete
it.

**Every total prints what it is made of.** That is the same honesty rule `/boutiques`
follows when it prints its sample size above its table: a figure whose provenance is not
on the screen is a figure people stop believing.

### The cost of an object includes the postage

`unit_cost` is the object's share of the whole order — items, shipping, fees, less any
discount — allocated in proportion to price. Without it, "this display cost me 189 €" is
wrong by the eight euros of postage that came with it, and wrong in the flattering
direction. The split is worked in integer cents with a largest-remainder pass, so the
unit costs **sum to the order total exactly**; what is divided is a figure that appeared
on a bank statement, and a rounding residue in one is a discrepancy somebody eventually
goes looking for.

If the typed total disagrees with items + shipping + fees − discount, **the typed one
wins** (it is what the bank saw) and the gap is shown on `/collection/commandes` rather
than absorbed.

Foreign currencies are frozen at the rate of the day the order is recorded, exactly as
`observations.price_eur` is — a historical fact, not a conversion that drifts. A
currency with no rate is **refused** rather than stored as NULL: money that silently
counts for nothing on every screen is worse than a form that says no.

---

## Where the money is: three questions, not three buckets

Plan §4.2, and the reason it is not one "spent" figure: this whole project exists
because pre-orders sell out in minutes, and most French shops only charge at dispatch.
An order placed in August for a November release is a commitment, not a purchase.

| | statuses | question |
|---|---|---|
| **Engagé** | `commandé` | ordered, not yet charged |
| **Attendu** | `payé`, `expédié` | paid for, not yet in the house |
| **Dépensé** | `payé`, `expédié`, `reçu` | the money that actually left |

**They overlap on purpose.** An order paid for and not yet delivered is both spent and
awaited; forcing the three into a partition would under-report one of them. *Attendu* is
also the list worth opening every week — "what am I still waiting for?" — which is why
it is a status grouping rather than a filter local to one screen.

`annulé` and `remboursé` are in none of the three, **and their objects are not owned
either**. A cancelled pre-order is a common event rather than an edge case, and without
those two statuses the money stays counted as spent for ever while the dashboard claims
a display that never shipped. The order stays in the history, badged "hors totaux":
cancelling is a fact worth keeping, which is why it is a status and not a deletion.

**Both are refused once something has been sold out of the order** — as is deleting it.
"Never delivered" and "I sold it" cannot both be true, and neither resolution is
acceptable on its own: dropping the sale erases money that really came in, keeping it
has the dashboard assert a sale of something that never arrived. The realistic way to
land here is a *partial* refund, and a status is a property of the whole order, so the
tool refuses and lets you say which it is.

## Opening a box

`/collection/objet/{id}/ouverture` is where what came out of a display gets written
down, and `/collection/ouvertures` is the report that makes it worth doing: **this
display cost 218,41 €, it returned 188 € of cards**, one line per opening. Repeated over
ten displays that answers *open it or keep it sealed?* out of your own record rather
than out of a forum thread — plan §4.4 calls it the feature the request describes
without naming.

**The cost does not spread over the cards.** The container stays the unit of cost and
the cards are its product. Splitting 189 € over 200 cards would give every common a
price nobody would pay for it, and — worse — would make "what did this box return"
unanswerable, because the cost would already be inside the answer.

**Two kinds of line, and the difference is why this gets used more than once.**

- **Notable cards**, one row each, because they diverge: one gets graded, one gets sold,
  one stays in the binder. Exactly the reason `items` has no `quantity` column.
- **One bulk line** — "le reste : ~190 cartes, 8 €". Nobody types two hundred commons
  after every display; everybody types the four chases and one line for the rest. That
  difference is between a tool used for three years and one used for three weeks.

The bulk line is **singular by design**, enforced by a unique index: "the rest" admits
one answer per opening, and two remainders would silently add up. Correcting it edits
the line that is there, which is also what a double-submitted form needs to do.

A card's price is a `valuations` row like any other (`scope = 'card'`), not a column on
`cards`. So it ages by the same 30 days, wears the same "estimation périmée" badge, and
carries the same `source` and Cardmarket URL. A second price column would have meant a
second freshness rule, and two freshness rules only ever drift apart.

**No scraper prices single cards** — `sites/japondemande.py` explicitly excludes them —
so card valuation is 100 % manual, by design rather than for want of effort (plan §4.5
and §4.7). Enter the notable ones and let the bulk line carry the rest.

### Grading

`grade` and `grading_cost` sit on the card (plan §4.9). The cost is money that left the
bank, so it counts: while the card is held it is part of `investi`, and the day the card
sells it leaves and comes back as a subtraction inside that sale's own gain — the same
journey a display's purchase price makes, and spent exactly once either way.

### What a box's report says

`coût` is the object's share of its order plus **all** its grading. `rendu` is two
figures that are never blended: what card sales actually netted, and what the cards
still held are estimated at. An opening's `gain` is exactly that box's contribution to
the dashboard's *latent* gain plus its contribution to the *realised* one — a test
asserts that identity, because it is the only thing making the two screens describe one
collection.

**A box that was itself sold went with whatever was still inside it**, so its own net
counts as part of what the opening returned and its remaining cards stop being an
estimate about something on the shelf. Without both halves, a box you opened, emptied
and sold on shows a cost with no matching return and reads as a total loss.

The board's verdict ("3 sur 7 ouvertures ont rendu plus qu'elles n'ont coûté") counts
only openings carrying at least one price, **and so do the totals above it**. A box
opened and never written up returns 0 € and would read as the worst purchase ever made;
it stays in the list, because it is a real opening, but it is judged by neither. Same
sample-size honesty `/boutiques` prints above its own table — and the totals had to be
brought into line with it, because summing every row printed a large loss directly above
the sentence explaining why such a row must not be judged.

What the un-typed openings cost is printed separately rather than dropped: it is entry
work waiting to be done, not money that never left.

---

## Selling

A sale is recorded from the object's own page, and **recording it marks the object sold
in the same transaction**. That is not a convenience: an object carrying a sale and a
state of `scellé` would be counted as owned *and* as realised, and one transaction
writing both facts is the only way they can never disagree. For the same reason `vendu`
is not offered in the edit form's state list — setting it by hand would take the object
out of every total with no record of what came in.

What is stored is the gross, the platform fee, and the postage **the seller** paid; the
net is what is left. A 260 € sale that cost 12 € of commission and 6 € of parcel
returned 242 €, and calling it 260 € overstates every realised gain by the price of a
parcel. One sale per unit, enforced by a UNIQUE index rather than by a check — an
`items` row is one physical object, so it sells once, and a double-clicked form is
harmless.

**Realised is not latent.** The dashboard keeps them apart and says so:

- **latente** = what is held is worth, less what it cost — an estimate about things
  still on the shelf, and only ever as good as the rung it came from;
- **réalisée** = what the sales actually returned, less what those objects cost — money
  that came in.

Adding them together produces a number that looks banked and is not. `/collection/ventes`
lists every sale behind the realised figure, because a portfolio's realised gain is the
sum of a handful of decisions and the total is only worth believing if the decisions can
be read one at a time.

Undoing a sale puts the object back in **the state it was sold from** — sealed if it was
sealed, opened if it was opened. `state_before` is stored on the sale for exactly that:
restoring to `scellé` because it is the common case would quietly re-seal every display
that had been opened before it went.

---

A **card** sells the same way, from its row on the opening page, and lands in the same
`/collection/ventes` listing — money out of an opened display is money. Its cost basis
is what was spent *on the card* (its grading, usually nothing), never the box's 189 €,
which stays on the box and is answered for there. Counting it in both places would spend
it twice.

---

## The screens

All of them are behind `admin_guard` and mounted only when `WEB_ADMIN_ENABLED` — plan
§6, and the same 403/404 distinction `/admin` keeps. Nothing sets that variable today,
so they are on.

| Route | What it is for |
|---|---|
| `/collection` | the three totals, what the value is made of, the breakdowns by game / state / set |
| `/collection/objets` | the inventory, one row per unit, filterable by state, link and staleness |
| `/collection/objet/{id}` | one object: cost, which rung valued it, the estimate form, the edit form |
| `/collection/objet/{id}/lier` | attach it to a canonical product (search-as-you-type over the groups) |
| `/collection/commandes` | the orders, their state, and the reconciliation gap |
| `/collection/commandes/nouvelle` | record one — prefilled when reached from a product page |
| `/collection/ventes` | what has been sold and what each one actually returned |
| `/collection/objet/{id}/ouverture` | what came out of a box: the notable cards, the bulk line, the report |
| `/collection/ouvertures` | open it or keep it sealed? — every opening, with a verdict |

**The fastest way in is the button on `/p/{id}`.** Plan §4.8: the point where a tool
like this gets abandoned is the initial data entry, and most past purchases came from a
shop the fleet already scrapes. "Ajouter à ma collection" carries the name, the game,
the set, the type, the language and today's cheapest price into the form, so what is
left to type is the date and what was actually paid.

The shop is *not* prefilled, and cannot be: a canonical group is a product 27 shops
sell, so which one it was bought from is precisely what the group does not know.

### Entering a Cardmarket price

Cardmarket has no public API and scraping it is against their terms, so hand entry is
the right answer here rather than a stopgap (plan §4.7). What the form does is make it
painless: the URL is stored on the *group* so it is looked up once and reused by every
copy owned, the amount accepts `12,34 €` as pasted, and the date defaults to today —
because a figure with no date cannot be known to have rotted.

Estimates are **append-only**. A new figure is a new row; only the newest fresh one
counts, and "it was 90 € in March" survives being re-checked in September.

---

## What is deliberately not here yet

- **No re-check queue screen.** `/collection/a-verifier` is in plan §6 and in no phase
  of §8 — it fell between the two. Everything it needs exists: `VALUATION_FRESH`, the
  "estimation périmée" badge, and a value that knows which figure expired. What is
  missing is the page that sorts them by age × amount, which §4.6 calls the real
  recurring work. It is the obvious next thing, and it is not phase C.
- **No exchanges.** A swap is an exit and an entry with no money moving and a cost basis
  carried across (plan §4.3); nothing models that. A gift *received* already works —
  record it as an order whose lines are priced at zero, which the allocation handles as
  an even split.
- **Sales are per object, not per lot.** Selling four displays together is four sales.
  That is the same argument as `items` having no `quantity` column, and it costs three
  extra form submissions.

There is no phase D on purpose. What is actually missing will show up in use.

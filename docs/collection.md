# Ma collection — how it works, and what to do about the backup

Phase A of `docs/collection-plan.md`, in service. The plan is the *argument*; this is
the operating note — what exists, what the numbers mean, and the one thing on this page
that is not optional.

The fleet answers *"what is for sale, and at what price"*. This answers the other
half: **what was bought, where the money went, what is still sealed, and what it is
worth today**.

Landed 2026-09-01, over the live database, on the box, behind the same Discord gate as
the rest of the site.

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

All three count **only what is still owned** — `scellé`, `ouvert`, `gradé`. An object
marked `vendu`, `offert` or `perdu` leaves every column, and the page says how many it
left out. Valuing it at zero would be as wrong as leaving it in: what a sale actually
brought back is `sales`, which is phase B. It stays in the inventory, which is where it
belongs.

A shop price is a *replacement* cost — retailer's margin included — and is not what a
private sale fetches. A dashboard that sums shop prices and calls the total "the value
of my collection" flatters the portfolio systematically, every time, which is what most
trackers do.

### The ladder

Each object takes the **first available rung**:

1. a hand-entered price on *that object* (a damaged box, a graded copy);
2. a hand-entered price on its *canonical product* — typed once, applies to every copy
   owned;
3. the **market floor**: the cheapest price among the group's members whose *latest*
   observation is orderable. This is exactly the "prix mini" `/p/{id}` prints — the same
   vocabulary, derived from `models.ORDERABLE`, so the two pages cannot disagree;
4. failing all of that, what was paid, flagged as *not a valuation*.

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
| `/collection/commandes` | the orders, with the reconciliation gap |
| `/collection/commandes/nouvelle` | record one — prefilled when reached from a product page |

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

## What phase A deliberately does not do

- **No sales.** Realised versus latent gain, and the order states that make a pre-order
  "engagé" or "attendu" rather than "dépensé", are phase B. The `status` column is
  already on `orders` and every value is already writable — what is missing is the
  screen that splits the dashboard three ways.
- **No cards, no opening reports.** Phase C.
- **Deleting an order is not cancelling one.** Delete is for a typo; a pre-order the
  shop cancelled is a fact worth keeping and becomes a *status*. An order carrying
  hand-written estimates refuses to be deleted rather than taking them with it.

There is no phase D on purpose. What is actually missing will show up in use.

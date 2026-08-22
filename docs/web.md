# The price-insight website (`web/`)

The scraper fleet alerts; this reads back. One FastAPI app over `state/history.db`,
**read-only**, on the same box as cron, meant to be opened from a phone on the LAN
while deciding whether 209 € is a good price for a display.

```bash
.venv/bin/python -m web                 # 0.0.0.0:8321
.venv/bin/python -m web --host 127.0.0.1 --port 9000
```

There is **no authentication**. Keep it on the LAN or behind the VPN. The auth seam
is Phase 5's `web/auth.py`, next to the first route that can change anything.

## What is on it

| Route | What it answers |
|---|---|
| `GET /` | "What is tracked, and what does it cost?" — one row per canonical product, filterable and sortable, 100/page. |
| `GET /?non_classes=1` | The same board for listings that belong to no group yet — **two thirds of the catalogue** (7,735 of 11,244 rows on 2026-08-22). Without this toggle most of what the fleet knows would be invisible until Phase 5's review queue exists. Its dropdowns are built from *its own* population, not from `canonical_products`: `coffret`, `single`, `accessory` and `other` are the very types that keep a listing ungrouped, so the groups' vocabulary would leave 4,381 of those 7,735 rows (57%) unreachable by any click. |
| `GET /p/{id}` | One canonical product: every shop's current price, the lowest ever recorded, and a step-line price chart. |
| `GET /api/p/{id}/historique.json` | That chart's payload. |
| `GET /produit/{id}` | One raw listing, with its full observation history. Works for anything in `products`, grouped or not. |

Filters: game, set, type, langue, boutique, dispo, price band, free text.
Sorts: nom, prix mini actuel, plus bas historique, dernière vue.
HTMX swaps only the table; the same handler renders the whole page for a plain
navigation, so a browser with JavaScript off sees exactly the same data. The
fragment does **not** rebuild the filter dropdowns — `_liste.html` never reads
them, and the five `SELECT DISTINCT` sweeps behind them cost 28.7 ms of a 63 ms
request that the search box fires on every pause in typing.

**The board toggle carries the filters over.** `set`, `type` and `langue` are
dropped — the two boards' vocabularies are disjoint by construction, so keeping
them would land the reader on an empty board — but `q`, `game`, `boutique`,
`dispo` and the price band travel, because they are the question that was
actually being asked. The link sits in the filter form, outside the swapped
region, so the HTMX fragment re-sends it out-of-band after every filter change.

**`/api/` answers JSON even when it says no.** A 404 there is
`{"erreur": "introuvable"}` and a 503 is
`{"erreur": "base de données indisponible", …}`, whatever shape the mistake had
— `/api/p/abc/…` used to return the site's HTML 404 page while `/api/p/0/…`
returned JSON, so whether a consumer's `.json()` parsed depended on which kind
of wrong the id was.

**The search matches the shops' own titles, not only the stored group name.** A
group's `display_name` is derived from its key ("Pokémon ME05 display [FR]"), so
matching it alone answered *nothing* for `?q=nuit` while "Nuit noire" was printed
as the set subtitle on 92 of the 100 rows of page 1. It is a group-level filter
implemented as a set of matching ids (the `qmatch` CTE), deliberately **not** a
member-level one: a search must not change which listings the price columns are
computed over, or searching "nuit" would silently reprice the group to whichever
shop's title happens to contain the word.

`site` and `dispo` are the two **member** filters, and they narrow *both* price
columns — "prix mini" and "plus bas" always describe the same set of listings.
`?site=ultrajeux` on the ME05 display board reads 219,90 € / 219,90 €, not
219,90 € / 195,90 € (which was shop-tcg's price; ultrajeux has never been below
219,90 €).

## Four things the numbers mean

**Prices are compared in `price_eur`, always.** Sorting, the price band, "prix mini"
and "plus bas" are all computed on it. A CHF or USD shop shows its own figure next
to the conversion — `180.00 CHF ≈ 190,80 €` — and the conversion is the ECB rate of
the day the observation was recorded, never today's. (The Discord alert thresholds
keep their own per-currency behaviour; that is alert policy, not website math.)

**"Prix mini" is the cheapest thing you can actually buy.** Minimum `price_eur` over
the group's members whose *latest* observation is `preorder` or `in_stock`. An
unbuyable listing keeps its last price in the record, and letting it win the group
would answer with a price nobody can pay. Measured on `/p/51` (Pokémon ME05
display FR, 28 listings across 27 shops, 2026-08-22):

| | value | shop |
|---|---|---|
| prix mini | **199,00 €** | gamesavenue, `in_stock` |
| naive `MIN(price_eur)` over the latest rows | 195,90 € | shop-tcg, `coming_soon` — announced, not open |
| plus bas | 195,90 € | shop-tcg |

A group where nothing is orderable shows "—" and sorts last; 356 of the 754 live
groups have at least one orderable member.

**"Plus bas" is a different question** — the lowest `price_eur` ever recorded for any
member, whatever the availability was at the time. That is what tells you whether
today's price is a good one.

**Today it is very nearly the same answer**, and that is worth knowing before
trusting it: the recorder landed recently, so of 11,291 observations, 10,644 were
written on 2026-08-21 (the first full-catalogue pass) and only **38 of 11,244
products have more than one observation at all**. The whole record is 258 rows
from the 2026-07-20 backfill, 382 from 08-20, and everything else from 08-21
onwards. "Plus bas" therefore ≈ "the current price" for almost every group right
now, and the price *history* — the chart, the record low, the whole point of
Phase 4 — only becomes meaningful as change-points accumulate over the coming
weeks. Nothing in the code needs to change for that; it just has not happened
yet.

**Observations are change-points, not samples.** `scraper/history.py` writes a row
only when the price or availability actually moves, so "the current price" is the
latest observation and may be days old. That is not a gap. The badge that says a
listing may be out of date keys on **`products.last_seen_at`** (> 48h), which is
refreshed every run the shop actually served the listing. The 48h threshold, not
something shorter: `philibert` runs weekdays 08–18h only and would otherwise be
badged stale every weekend.

## Merged products and the tombstone chain

A merge (`history.merge`) does not delete the folded-away group — it tombstones it
via `merged_into`, so ids stay resolvable and merges stay reversible. Every read
here follows that chain:

* **`GET /p/{merged-away-id}` redirects (HTTP 302) to the keeper.** Not a 301: a
  merge is undone by clearing `merged_into` and the members' locks, and a browser
  that cached a permanent redirect would outlive the undo.
* A listing that ends up pointing at a tombstone — the recorder threads run outside
  the merge's transaction, so a worker can land its `UPDATE canonical_id` just after
  a merge — still appears under the keeper, on the list and on the detail page.

## Performance, measured

On the cron box (Intel i5-4590, SSD), against a copy of the live database on
2026-08-22: 11,244 products, 11,291 observations, 754 canonical products, 55 sites.

| Request | Server time |
|---|---|
| `GET /` (754 groups, page 1 of 8) | ~102 ms |
| `GET /?game=pokemon&type=display&langue=fr` | ~32 ms |
| `GET /?q=nuit` (11 groups, matched on member titles) | ~36 ms |
| `GET /?non_classes=1` (7,735 rows, page 1 of 78) | ~66 ms |
| `GET /p/51` (28 listings across 27 shops) | ~13 ms |
| `GET /api/p/51/historique.json` (28 series, 55 points) | ~3 ms |

Two of those moved when the search and the dropdowns were fixed, and both are
paid for: `?q=` now also scans `products.name` (21 → 36 ms, and it returns
answers instead of zero), and the singleton board derives its own dropdown
vocabulary through the `effective()` SQL over 7,735 rows (37 → 66 ms, of which
~30 ms is the five `SELECT DISTINCT`). Both are well inside the "a phone on the
LAN" budget; revisit together with the indexing note below.

The unfiltered board is the slowest page because it aggregates every observation
twice — once for each member's latest price, once for the all-time low. Adding
`observations(product_id, price_eur)` and `products(canonical_id, id)` was measured
on a copy of the live database and bought **5%** (90 ms → 85 ms), which is not worth
a schema migration; the cost is the two temp B-tree GROUP BYs, not the lookups. A
narrow filter is already ~2× cheaper because the count query is skipped whenever the
first page comes back short. Revisit when `observations` passes a few hundred
thousand rows.

## Vendored assets

No CDN — the box may be on a LAN with no egress, and a page that silently loses its
chart is worse than one that never had it. Both files are committed under
`web/static/`, pinned:

| File | Version | Source |
|---|---|---|
| `htmx.min.js` | 2.0.4 | `https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js` |
| `chart.umd.js` | 4.4.7 | `https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.js` |

Chart.js's `time` scale is deliberately **not** used: it needs a third bundle (a
date adapter). The chart plots epoch milliseconds on a `linear` scale and formats
the ticks by hand, which keeps `web/static/` at two vendored files.

The chart is a **step line** (`stepped: 'after'`), because the data are
change-points: the price held from one observation until the next, and joining two
of them with a slope draws a drift that never happened. Each series ends with a
synthetic point at that listing's `last_seen_at` carrying the last known price —
and only if `last_seen_at` is *after* the last observation, so a listing that
vanished three days ago stops three days ago instead of being drawn as still on
sale.

## Running it as a service

A **user** unit, not a system one: it needs the project venv and the same `$HOME` as
cron, and it must never run as root against a database cron owns.

`~/.config/systemd/user/prix-tcg.service`:

```ini
[Unit]
Description=Prix TCG — site de suivi des prix (lecture seule)
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/Projects/card_scraping
ExecStart=%h/Projects/card_scraping/.venv/bin/python -m web --host 0.0.0.0 --port 8321
Restart=on-failure
RestartSec=5
# Read-only at the OS level too — but `state/` must stay writable, and that is
# not a contradiction: a read-only WAL connection still has to write the `-shm`
# wal-index to map it. With `ProtectSystem=strict` and no `ReadWritePaths`,
# $HOME is read-only and every request fails with "attempt to write a readonly
# database" (reproduced: a WAL database in a 555 directory). The application's
# own `file:…?mode=ro` is what actually prevents writes to the data.
ProtectSystem=strict
ReadWritePaths=%h/Projects/card_scraping/state
PrivateTmp=true

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now prix-tcg
systemctl --user status prix-tcg
journalctl --user -u prix-tcg -f
loginctl enable-linger "$USER"     # so it survives logout / reboot
```

## Backing up the database

`state/history.db` is the only copy of the price history — it is gitignored, and the
scrapers cannot reconstruct it (they keep the latest snapshot, not the record). Back
it up with SQLite's own `.backup`, **never** by copying the file: WAL means a plain
`cp` can capture a torn database.

```cron
17 4 * * * cd $HOME/Projects/card_scraping && .venv/bin/python -c "import sqlite3,datetime,pathlib; d=pathlib.Path('backups'); d.mkdir(exist_ok=True); s=sqlite3.connect('file:state/history.db?mode=ro',uri=True); t=sqlite3.connect(str(d/('history-%s.db' % datetime.date.today()))); s.backup(t); t.close(); s.close()" 2>>logs/cron.err
```

Or, if the `sqlite3` CLI is installed:

```cron
17 4 * * * cd $HOME/Projects/card_scraping && sqlite3 state/history.db ".backup 'backups/history-$(date +\%F).db'" 2>>logs/cron.err
```

Add `backups/` to `.gitignore` and prune it (`find backups -mtime +30 -delete`).

## Testing

`tests/test_web.py` builds a small database in `tmp_path` through
`history.connect(...)` — same migrations, same grouping code — and drives a whole
app with `create_app(SimpleNamespace(...))`. Offline: no network, no `state/`, no
secrets, so CI runs it unchanged.

Every row in that fixture is a shape the live catalogue produces and a naive query
gets wrong: a group whose record low is history and whose cheapest current listing
is sold out, a grouped and priced `coming_soon` member that is cheaper than
anything buyable, a group whose only member is a pre-order, a CHF listing whose
*amount* is the smallest number in its group and whose *price* is not, an
unparseable price, an `unknown` availability, a product never observed at all, a
listing not seen in five days, names containing a literal `%`, a literal
backslash and a literal `_`, a merged-away group, and a listing left pointing at
a tombstone.

**The application's clock is injected** (`create_app(config, clock=...)`) and the
tests pass the same instant their fixture is dated from. Staleness is a
comparison against *now*; with the templates reading the wall clock, the
assertions here passed for two days and then began failing on a date rather than
on a change.

The suite is checked by mutation: **41** independent mutations of `web/` were
applied and re-run (the vocabulary of "orderable", the `effective()` ladder
reaching the rendered page, each filter individually deleted, the parameter
binding order, the euro-vs-amount comparisons, the `LIKE` escaping, the id
guards, the clock, the page clamp). **38 are caught.** The three that survive are
equivalent mutants, measured as such:

* removing the explicit `PRAGMA busy_timeout` changes nothing, because
  `sqlite3.connect`'s `timeout=` already issues it (`timeout=5.0` leaves the
  pragma reading 5000);
* removing either `ORDER BY … , id ASC` tie-break changes no observed output,
  because SQLite's sorter happens to be stable — verified at 800 tied rows:
  identical order, and no overlap between consecutive pages. It is not
  *guaranteed* to be, which is why both tie-breaks stay and the test states the
  contract (tied rows come out in id order, and paging over them loses nothing).

## Later phases

Phase 5 adds `web/admin.py` (review queue, overrides, merge) behind
`web/auth.py::admin_guard` and needs a **read-write** connection of its own — not
this one. Phase 6 adds `/boutiques` and the sets-registry editor, and is where the
fly.io notes go (volume for the database, `HISTORY_DB_PATH` from the environment,
swapping `admin_guard` for Discord OAuth). `create_app(config)` already reads
`HISTORY_DB_PATH` when it is set and falls back to `STATE_DIR` otherwise, which is
the seam both of those need.

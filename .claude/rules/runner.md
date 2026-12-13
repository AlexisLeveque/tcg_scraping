---
paths:
  - "scraper/runner.py"
  - "scraper/diff.py"
  - "scraper/events.py"
  - "scraper/state.py"
  - "scraper/alarm.py"
  - "scraper/notify/**"
  - "scraper/cli.py"
  - "scraper/models.py"
  - "tests/test_runner.py"
  - "tests/test_diff.py"
---

_Moved verbatim from the root `CLAUDE.md`._

## Detection events

Generic change detection (`scraper/diff.py`), gated by `config.ENABLED_EVENTS`:
`NEW`, `PRICE_APPEARED`, `PRICE_CHANGED`, `PREORDER_OPEN`, `RELEASED`, `BACK_IN_STOCK`.
**Only price *drops* alert** (`config.NOTIFY_PRICE_INCREASE = False`): the product was
already alerted at the lower price, so a rise gives nothing new to act on, and a
same-amount reformat (`29,90 €` → `29.90 €`, which a site can do to its whole catalogue
at once) is pure noise. Detection stays unconditional — this is a *notification policy*,
applied in `runner.py` next to the `ENABLED_EVENTS` filter via
`diff.is_non_drop_price_change`. Only provable non-drops are suppressed (both prices
parse, same currency); an unparseable string or a currency switch still alerts. And only
a *standalone* rise is suppressed: one accompanying another change on the same product is
shown on that alert — see "One alert per product per run" below.
**Provably-unbuyable products don't alert** (`config.NOTIFY_ONLY_ORDERABLE = True`): the
same philosophy — if you can't act on it, the alert is noise. An event whose product is
`COMING_SOON` or `OUT_OF_STOCK` is dropped in `runner.py` (via `models.is_unorderable`),
gating *every* channel (console + all Discord webhooks). Like the price-increase policy,
only the *provable* case is suppressed: `UNKNOWN` (an availability the scraper couldn't
parse) is ambiguous, so it still alerts rather than silently going dark. Detection/state
still track the product, so the transition *into* orderability (`PREORDER_OPEN` /
`RELEASED` / `BACK_IN_STOCK`) always fires — its product is orderable by construction.
`--dry-run` is exempt (the dev inspection loop shows every product whatever its
availability). Set `NOTIFY_ONLY_ORDERABLE = False` to alert regardless. Note the curated
deal channels use the *stricter* `models.is_orderable` (`PREORDER`/`IN_STOCK` only — a
high-signal buy channel excludes even `UNKNOWN`).
**One alert per product per run.** `diff.py` detects price and availability changes
independently, so a product that re-opened for pre-order *and* dropped in price produced
two events — the same card twice in one batch, once under each heading, the second copy
adding nothing (price and status are both *on* the card). `diff.collapse_by_product`
keeps the most actionable change and folds the rest into `Event.merged`:
`BACK_IN_STOCK` > `RELEASED` > `PREORDER_OPEN` > `PRICE_CHANGED` > `PRICE_APPEARED` >
`NEW`. Availability wins because "you can buy it now" is the moment to act on, and an
availability change has no representation *inside* a price alert, whereas the new price
is on the card either way. Nothing is lost: the notifiers render every label
("Précommande ouverte + Changement de prix"), the embed still shows the `~~old~~ → new`
strikethrough when the price change was the merged one, and the runner logs every folded
type (`preorder_open+price_changed`). Keyed on `(site, id)` — the same product at two
retailers is genuinely two alerts. Gates every channel at once, and keeps the counts
(log line, `SiteReport`, status board) at one per product.

**Order matters in `runner.py`:** `ENABLED_EVENTS` and the orderability gate select the
candidates, *then* the collapse runs, *then* the price-increase policy is applied to the
**collapsed** event. That last ordering is deliberate — `NOTIFY_PRICE_INCREASE` governs
what may *trigger* an alert, not what an alert may *show*. A rise on its own is still
dropped (it is the whole event, so `is_non_drop_price_change` sees it); a rise riding
along with a restock is kept and rendered, because a reader deciding whether to buy right
now needs to know the item came back 10 € dearer than when they last saw it — and hiding
it leaves a card whose price looks unchanged. This can never *create* an alert: the
change it rides on was always going to fire.
**When alerts are sent.** Each site's events are final when that site finishes (the gates
above all run inside `_run_one`, which also saves its state before returning). The push channels —
the two 🔥 deal channels and the Amazon invitations, `streaming=True` in `cli.py` — are sent
right then, from the calling thread, while the other sites keep scraping. The console and
the two per-game channels are digests: one call after the last site, with the whole run's
events. Each event reaches each notifier exactly once either way (`Notifier.streaming`).
**First-run seeding:** a site's first *real* run (no `state/<name>.json` yet) is
silent — the runner saves the baseline snapshot but emits no events, so a brand-new
site never floods Discord with its whole catalogue. Only genuine changes on later runs
alert. `--dry-run` is exempt (it never writes state, so it always looks like a first
run) so the dev loop still shows products.


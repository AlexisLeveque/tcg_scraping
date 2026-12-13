---
paths:
  - "sites/**"
  - "config.py"
  - "scraper/runner.py"
  - "scraper/http.py"
  - "scraper/shopify.py"
  - "tests/test_throttle_groups.py"
  - "docs/parallelism-and-throttling.md"
---

_Moved verbatim from the root `CLAUDE.md`._

## Parallel runs

Sites are scraped **concurrently** — `config.MAX_CONCURRENT_SITES` (8) worker threads in
`runner._scrape_all` — so a run costs what its **slowest single site** costs, not the sum.
Sites are *started* slowest-first (`runner._dispatch_order`, fed by `state/.timings.json`),
with never-run and last-run-failed sites dispatched first since we have no usable estimate
for them. The run's wall time is the slowest single site **or** the Shopify group queue
(`2 s × total Shopify requests`, see below), whichever is longer — with ~39 Shopify sites
it is the queue. Timings are a scheduling hint only — a missing or stale one
costs seconds, never correctness. `MAX_CONCURRENT_SITES = 1` restores the serial run.

This changes nothing about the load a retailer sees: `RATE_LIMIT_DELAY` is still enforced
**per host**, and the `SITE_MIN_INTERVAL` back-off still applies (see "Per-site cadence").

**Shared hosting breaks the per-host assumption — `BaseScraper.throttle_group`.** Shopify
rate-limits **per client IP across every store**, so 8 workers on 8 different Shopify hosts
read as one client bursting at a shared edge, which answers `429` to all of them at once (on
2026-07-28 every Shopify site was failing within ~70 minutes, and the IP penalty then
outlived the code fix by **days** — the stores were only re-enabled on 2026-08-05). A scraper sets
`throttle_group = "shopify"` and `scraper/http.py` gates it on a clock shared by the whole
group, paced by `config.THROTTLE_GROUP_DELAY` (**2.0s**, ~0.5 req/s). Sites on their own
infrastructure leave it `None` and keep full parallelism. **Tag any new Shopify site**
(anything using `scraper/shopify.py` or hitting `/products.json`) —
`tests/test_throttle_groups.py` fails CI if you forget. The group gates **in addition to**
the per-host clock, never instead of it, and the two are taken in sequence, never nested,
so they cannot deadlock.

**429 is not retried, and `Retry-After` is ignored entirely** — cron returns in 5 minutes,
and that is the retry. **Spacing is not a cure for an active 429 outbreak**: once a block is
live, stop probing and let the IP idle, because every diagnostic sweep degrades the next
one. **Group queue time is excluded from a site's recorded duration**, so queueing behind
peers can't corrupt the scheduler's estimates — and *only* that: the per-host gap is the
site's own pacing and stays in (until 2026-10-03 both were subtracted, so every paginated
site under-recorded its wall time).

Rules that keep this safe — worth knowing before touching the runner or writing a scraper:
- **A `fetch()` runs on a worker thread.** Anything a scraper touches must be either its own
  or read-only. Every module-level table in `sites/` today is a constant, which is why no
  site plugin needed changing; keep it that way (no run-to-run caches in a site module).
- **Shared mutable state stays on the calling thread.** The throttle bookkeeping
  (`state/.attempts.json`, one file for all sites, read-modify-write) is done serially
  before dispatch, the timings (`state/.timings.json`) are written once after the
  pool drains, and every notifier is called from the calling thread only. The grouped
  digests fire once after every worker is done; the *streaming* push channels
  (`Notifier.streaming`) fire per site as each one completes — the calling thread collects
  results with `as_completed`, never in dispatch order, which would block on the
  slowest-first site and hold every early alert behind it. Per-site
  `state/<name>.json` needs no locking — one writer each, written atomically.
- **Results are re-assembled in config order**, not completion order *or* dispatch order,
  so events, the status board and the tests never see the scheduling.
- **Log lines interleave**, so each site's line carries its own duration
  (`fetched 258, 12 tracked, 0 event(s) in 21.3s`) — the gap to the next line no longer
  means anything. That number also tells you which site is setting the run's wall time.

The measurements behind all of this — dispatch-order experiments, the 2026-07-28 Shopify
incident, the spacing sweeps — are in **`docs/parallelism-and-throttling.md`**.

## Per-site cadence — interval + active hours

Nearly every site is fetched on every ~5-min run. Two independent knobs hold back the
few that can't be: `config.SITE_MIN_INTERVAL` decides **how often**, and
`config.SITE_ACTIVE_HOURS` decides **when at all**. Both are checked serially in
`runner.run()` before dispatch, both skip a site *whole* (no fetch, no `SiteReport`, so
the status board keeps the site's last real entry instead of flapping and the alarm
counters ignore it), and both are bypassed by an explicit `--site X` and by `--dry-run`
— "run it now" must never be silently skipped.

- **`SITE_MIN_INTERVAL[name] = (low, high)`** — fetch only once the last *attempt* is
  older than a gap drawn **fresh each run** from that band. Gating on the last attempt
  (not the last success) is what makes a blocked site back off instead of being re-hit
  every 5 min; drawing per run makes the spacing irregular, so a bot-manager can't lock
  onto a fixed period. Clock in `state/.attempts.json`.
- **`SITE_ACTIVE_HOURS[name] = (weekdays, start_hour, end_hour)`** — Monday=0…Sunday=6,
  half-open hours (`(8, 18)` ⇒ 08:00–17:59), in the **box's local time** (Europe/Paris —
  the same clock cron uses, so no conversion to get wrong; the window follows DST, which
  is what "working hours" means). Outside the window the site is skipped **without**
  recording an attempt, so the throttle clock doesn't advance overnight and the first run
  after the window opens fetches immediately rather than waiting out another interval.

`philibert` uses both: ~25–35 min, Mon–Fri 08–18h (2026-08-05). It sits behind Akamai
Bot Manager and has been IP-blocked twice by too flat a cadence, so the pairing is the
point — ~80 requests/day, under a third of the ~180/day round-the-clock configuration
that earned the 2026-07-27 block, and spent on the hours a pre-order actually drops.
Nights and weekends cost nothing. When a block is live, no client-side change reaches
the site (curl, urllib3, curl_cffi with a real Chrome fingerprint and headless Chromium
were all refused, homepage included) — the only levers are this band and this window.
Active hours are for a site under this kind of pressure, **not** a general power-saving
knob: a pre-order that opens at 22:00 is still a pre-order, so an unproblematic site
stays on the 5-min cadence.


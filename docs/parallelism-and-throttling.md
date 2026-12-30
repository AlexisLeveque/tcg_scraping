# Parallel runs, throttle groups, and the Shopify 429 incident

Background and measurements behind the parallelism rules summarised in `CLAUDE.md`.
The rules themselves live there; this is the *why*, kept out of always-loaded context.

## Why parallel at all

Sites are scraped concurrently — `config.MAX_CONCURRENT_SITES` (8) worker threads in
`runner._scrape_all`. Serially the run cost the *sum* of every site's fetching, which grew
with each new site and was creeping toward the 5-minute cron window (measured: 157s min /
187s median / 336s max over 40 runs, with 36 sites). In parallel the run costs what its
**slowest single site** costs, and nothing more. Threads, not processes: the work is
network wait.

## Slowest-first dispatch

Sites are *started* in descending order of how long they took last time
(`runner._dispatch_order`, fed by `state/.timings.json`). This matters as much as the pool
itself: `play-in` — the one headless-browser site, 40–110s depending on the day — sits at
index 34 of 36 in `SITES`, so in config order it only started once the queue had drained
and its whole cost landed on the tail (58s wall for a 42s site). Started first it runs
*underneath* everything else: measured 59.9s wall for a 59.5s play-in, and 110.7s for a
110.4s one — ~0.4s of overhead either way, with all 35 other sites done by +25s. It also
keeps the wall time flat as sites are added: new short sites fill the other workers instead
of pushing the slow one later.

Two kinds of site are dispatched **first**, both because we have no usable estimate for
them and guessing wrong is asymmetric (a site that turns out fast frees its worker at once;
a slow one left until last lands entirely on the tail): one that has never completed a
scrape, and one whose **last run failed**. A failure is an unreliable timer in both
directions — a 403 returns in 0.1s, a hanging host burns `REQUEST_TIMEOUT` × `RETRIES` — so
its elapsed time is never recorded; `state/.timings.json` keeps the last *successful*
duration and sets `failed`, which is what the scheduler reads. Recording the failure's own
time instead would let one fast failure demote play-in to last and hand the next recovered
run its full cost on the tail; and keeping only the last good duration, without the flag,
would leave a normally-fast site that starts *hanging* scheduled last, which is the case
that actually hurts.

Two consequences worth knowing: **`play-in` alone is the run's wall time** (if the run ever
needs to be faster, that is the only lever — nothing else is close), and the timings are a
pure scheduling hint, so a missing or stale one costs a few seconds, never correctness.

What this does **not** change is the load any retailer sees. `RATE_LIMIT_DELAY` is enforced
**per host** (`scraper/http.py`), so a site's own pages are still fetched one per second;
what went away is one site waiting on an unrelated site's clock, which never spared anyone.
The `SITE_MIN_INTERVAL` back-off (philibert/Akamai) is untouched and still applies.

## Shared hosting breaks the per-host assumption

Per-host was right for *independent* retailers and wrong for ones sharing a provider: 19 of
the enabled sites are **Shopify** stores, and Shopify rate-limits **per client IP across
every store**. Eight workers politely hitting eight different Shopify hosts still look like
one client bursting at Shopify's shared edge, which then answers `429` + `Retry-After: 60`
for *all* of them at once. That is exactly what happened when parallelism first landed
(PR #66, 2026-07-28): zero 429s beforehand, then every Shopify site failing every run within
~70 minutes, self-sustaining because failed sites are dispatched *first* the next run — so
all 8 workers reliably restarted with Shopify sites together.

The fix is a **throttle group**: a scraper sets `throttle_group = "shopify"` and
`scraper/http.py` gates it on a clock shared by the whole group, paced by
`config.THROTTLE_GROUP_DELAY`. Sites on their own infrastructure leave it `None` and keep
full parallelism.

The group gates **in addition to** the per-host clock, never instead of it: the group bounds
what a shared *provider* sees, while the per-host gap is a separate promise to one retailer,
and a group must never weaken it (otherwise lowering the group delay to 0.3s would silently
let one store be fetched at 3.3 req/s). The two are taken in sequence, never nested, so they
cannot deadlock; a group delay of `0` disables the group gate alone.

### Choosing the delay

The delay is now **2.0s** (~0.5 req/s), lowered from a provisional 1.0s on 2026-07-28. The
pre-parallel serial run averaged ~0.37 req/s to Shopify and only touched 1 req/s in short
bursts, so the group's sustained 1 req/s was *heavier* than the configuration that ran for
weeks without a 429; 2.0s puts us back under that historical average, at a cost of ~140s of
Shopify budget per run (paid in parallel with every other site, so the 5-min window is not
at risk).

### Spacing is not a cure for an active 429 outbreak

It is important not to reach for it as one. Measured 2026-07-28, three full 20-store sweeps
at 1.0s / 3.0s / 2.0s spacing scored 7 / 4 / 1 successes: the score tracked *the order the
sweeps ran in*, not the spacing, so slowing down inside a run does not outrun what is a
long-window cumulative counter. The corollary matters more — **every diagnostic sweep
degrades the next one**, so once a block is live, stop probing and let the IP idle. Diagnose
with single requests spaced many minutes apart; treat any reading taken hours after a sweep
as contaminated.

## Why 429 is never retried

`respect_retry_after_header=False`; `status_forcelist` covers 5xx only. Dropping 429 from
the forcelist is not sufficient on its own: urllib3 honours `Retry-After` for
`{413, 429, 503}` and takes that sleep *before* — and unbounded by — the backoff factor, so
a `503 Retry-After: 60` still burned 3 × 60s of a worker thread. Backing off *within* a run
is the wrong unit anyway: cron returns in 5 minutes, and that is the retry. A throttled site
now fails in ~0.1s, 5xx keeps plain exponential backoff, and we stop hammering a host that
asked us to.

## Why group queue time is excluded from a site's duration

`HttpClient.throttle_wait()` tallies sleeping on a **group** clock per worker thread and
`runner._run_one` subtracts it. The per-host gap is deliberately not tallied: one site per
host, so nothing queues there but the site's own previous request — that is the site's real
pacing and belongs in its duration (both were subtracted until 2026-10-03, which made every
paginated site look faster than it is). Time spent queued behind *peers* is not a property of the
site, and the number feeds `state/.timings.json` and the slowest-first scheduler — counting
it would let `vcollect` (~0.2s of real fetching) record tens of seconds and get dispatched
ahead of `play-in`, the exact inversion that scheduler exists to prevent.

## The 2026-12-30 Shopify challenge

From 01:44 on 2026-12-30, Shopify answered `products.json` with a 403 "Verify your browser"
page: 24 shops within two minutes, 37 of 38 by 11:00. ironshop, the only one read through
HTML pages, was never challenged. Unlike the July 429s this is a proof-of-work, so
`scraper/shopify_challenge.py` solves it (owner's call, 2026-12-30).

Whether our volume caused it is unproven but likely: up to ~145 Shopify requests per run,
288 runs a day. **Solving it does not lower that volume.** If Shopify escalates (harder
proof-of-work, required behaviour signals, 429s, an IP ban), the answer is fewer requests:
wider `SITE_MIN_INTERVAL` bands, or HTML pages for the key shops. Not a better solver.

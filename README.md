# card_scraping

A pre-order watcher for the French trading-card market. It scrapes ~90 retailer
sites for new **Pokémon** and **One Piece** sealed products every five minutes,
posts Discord alerts the moment something becomes orderable, and keeps a price
history behind a small private website.

The problem it solves is speed: with the current demand, a hot pre-order sells
out within minutes of going live, so being first to know is the whole point.
The constraint it is built around is the opposite pressure: being polite enough,
at that cadence, that no shop ever notices it.

> The project is personal and in production: it runs on a home box under cron,
> feeding a small Discord community. Its user-facing text (alerts, the website)
> is in French. The code, comments and docs are mostly in English.

## At a glance

| | |
|---|---|
| Retailer plugins | 95 registered, 88 enabled (39 Shopify, 24 WooCommerce, the rest PrestaShop / custom HTML / one JS-rendered site) |
| Cadence | every 5 min, ~288 runs/day, sites scraped concurrently |
| Code | ~86k lines of Python, 132 test files, CI on every push |
| Tests | fully offline: every plugin is tested against a saved fixture of its live markup |
| Website | FastAPI + Jinja2 + htmx, Discord-OAuth gated, read-only except a quarantined admin area |
| History | started 2026-06-30, ~220 merged PRs |

## Architecture

Two layers, deliberately kept apart:

```
scraper/   the engine ("the factory") — written once, rarely touched
  http.py          shared client: retries, per-host rate limit, per-thread sessions,
                   optional browser-TLS fetching (curl_cffi), proof-of-work interstitials
  shopify.py       per-platform helpers: guarded pagination + shared field extraction
  woocommerce.py
  runner.py        fetch → filter → diff → notify → save, one site per thread,
                   per-site failures isolated
  state.py         per-site JSON dedup state
  classify.py      what a product *is* (set, type, language) from its title
  history.py       SQLite price history with human-override columns
  alarm.py         debounced operational alarms when a site breaks
  status.py        a Discord channel with a live site-status board

sites/     one small plugin per retailer — this is what grows
web/       the price-insight website over the history database
tests/     offline tests, one per plugin plus the engine
fixtures/  saved live markup the tests parse
specs/     one recon spec per site, written before its plugin
```

A site plugin only has to say *how to read that shop*: which listings cover the
catalogue, and how that shop words "pre-order" versus "sold out". It yields
`Product` objects and nothing else. Game detection, keyword filtering, dedup,
change detection and notification are all the engine's job, so a plugin cannot
forget a guard. The reference plugin is [`sites/ultrajeux.py`](sites/ultrajeux.py);
the contract is in [`ADDING_A_SITE.md`](ADDING_A_SITE.md).

## Problems worth reading about

The interesting part of this project is less the scraping than the ways it fails
silently. A few that shaped the design:

- **An empty catalogue is a failure, not a quiet day.** Stale selectors and
  anti-bot pages both look like "the shop has nothing", and reading them as
  success once hid a broken site for six weeks. A run that returns zero products
  for a site that has state now raises, turns the status board red and, if it
  persists, alarms. A shop that really is closed has to say so explicitly.
- **Load is the first constraint.** All 39 Shopify stores share one
  request clock, because Shopify rate-limits per IP across stores. That was
  learned the hard way, from an IP ban in July 2026. Every plugin picks the
  smallest set of listings that covers the catalogue and the biggest page size.
  At 288 runs a day, requests per run is the efficiency lever, not run frequency.
- **The sold-out variant is often listed first.** Reading `variants[0]` on a
  Shopify product returned the dearer, or the unorderable, variant on several
  shops; the platform helper picks the cheapest *orderable* one.
- **Token matching, not substrings.** A set code like `EB12` was read as "12
  boosters" and produced false "great deal" alerts; a brand name containing a
  product-type word re-typed a mystery box as a sealed display. Classification
  now anchors on whole tokens.
- **Absence can be the signal.** On shops that hide sold-out items, a product
  disappearing *is* the sell-out; the engine has a per-site flag for that,
  because carrying the old snapshot forward would hide the sell-out and silence
  the restock.

Longer write-ups live in [`docs/`](docs), for example
[`parallelism-and-throttling.md`](docs/parallelism-and-throttling.md) and
[`web.md`](docs/web.md).

## How it is built

The project is developed with [Claude Code](https://claude.com/claude-code) as
the main tool, and the repository is set up for that. [`CLAUDE.md`](CLAUDE.md)
holds the project's rules. Adding a site runs as a two-agent pipeline
([`.claude/agents/`](.claude/agents)): a recon agent inspects the live site and
writes a spec plus a fixture, then an implementation agent writes the plugin and
its test from them. Every change goes through a branch, CI, an automated code
review whose triage is recorded in the PR description, and a squash-merge. My
role is the one in the loop: deciding what to build, reviewing specs and PRs,
and owning the design rules in `CLAUDE.md`, most of which come from a past
incident.

## Running it

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                                 # Discord webhooks; all optional
.venv/bin/python run.py --list                       # every registered scraper
.venv/bin/python run.py --site ultrajeux --dry-run   # one site, no state, no Discord
.venv/bin/python -m pytest -q                        # offline test suite
.venv/bin/python -m web                              # the website on :8321
```

`--dry-run` never writes state and never sends anything, so it is safe to run
against any site. Please keep runs occasional: the retailers are real shops.

---
paths:
  - "scraper/cardmarket.py"
  - "scraper/fx.py"
  - "tests/test_cardmarket.py"
  - "tests/test_fx.py"
  - "docs/cardmarket-history.md"
---

# `scraper/fx.py` and `scraper/cardmarket.py`

_Moved verbatim from the root `CLAUDE.md` (Architecture)._

  - `fx.py` — exchange rates, so a CHF/USD price can be compared in **real EUR**. ECB
    rates via `frankfurter.app` (free, no key, one request), cached in `state/.fx.json`
    behind a 12h TTL, refreshed **once, serially, before dispatch** in `runner.run()` —
    worker threads only ever read the result. Never raises: a fresh cache costs no
    request, a failed fetch falls back to the stale cache at any age, and a box that has
    never fetched falls back to `config.FX_FALLBACK_RATES`. The internal convention is
    **EUR per one unit** (the inverse of what the API returns; inverted once, on ingest),
    so `to_eur` is always a multiply. Note this is *website* math: the Discord alert
    thresholds keep their documented per-currency behaviour and do no conversion.
  - `cardmarket.py` — **daily archive of Cardmarket's public price guide** (EUR,
    keyed on Cardmarket `idProduct`), the market-price counterpart to the shop prices
    below. Not part of a scrape: its own cron line (`python -m scraper.cardmarket`, every
    3 h under `flock` — a conditional GET makes every run after the first a `304`; the
    spacing keeps under the alarm's 6 h debounce) and its own log, `logs/cardmarket.log`.
    Fetches with plain `requests`, like `fx.py`: a CDN file, not a retailer.
    Cardmarket publishes no history, so a day not archived is lost for good; hence the
    raw files are kept **byte for byte** (xz, `state/cardmarket/<createdAt day>/`,
    ~2.3 MB/day for Pokémon + One Piece, ~0.8 GB/year) and nothing is parsed into a
    table yet. A day once written is never replaced; a body that is not a valid
    snapshot is never archived; a price guide older than 2 days is an error, and errors
    alarm (debounced, own `.alarms.json` under the archive dir). `--ingest FILE` files
    an external copy (a Wayback capture) under its own `createdAt`. Sources and the
    backfill research: **`docs/cardmarket-history.md`**.

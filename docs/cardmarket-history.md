# Cardmarket price history — sources, storage, collection

Goal (owner, 2026-11-26): a **market price history** for Pokémon and One Piece — sealed
first, singles too — to value the collection at market price, to alert when an item
(or the market as a whole) moves, and later to compare segments (vintage vs modern,
sealed vs cards). Step one, and the only part built so far: **start archiving now**
and **find what history can be backfilled**.

## The forward feed: Cardmarket's daily price guide

Verified 2026-11-26 (one GET each, public S3 behind CloudFront, no auth):

| File | URL (`https://downloads.s3.cardmarket.com/productCatalog/…`) | Rows | Raw | xz |
|---|---|---:|---:|---:|
| Pokémon price guide | `priceGuide/price_guide_6.json` | 81,125 | 15.9 MB | 1.19 MB |
| One Piece price guide | `priceGuide/price_guide_18.json` | 13,970 | 2.9 MB | 0.18 MB |
| Pokémon singles | `productList/products_singles_6.json` | 75,927 | 13.9 MB | 0.72 MB |
| Pokémon non-singles | `productList/products_nonsingles_6.json` | 5,198 | 1.0 MB | 0.07 MB |
| One Piece singles | `productList/products_singles_18.json` | 13,118 | 2.3 MB | 0.11 MB |
| One Piece non-singles | `productList/products_nonsingles_18.json` | 833 | 0.2 MB | 0.01 MB |

- Price guide row: `idProduct, idCategory, avg, low, trend, avg1, avg7, avg30`, plus the
  same six with a `-holo` (Pokémon) / `-foil` (One Piece) suffix. Header `{version, createdAt}`.
  The price guide's `createdAt` was 09:08 Paris; the product lists' was 12:38 the day
  before.
- **Sealed products carry only `low`, `avg`, `trend`** — `avg1/avg7/avg30` are null for
  every one of the 5,198 Pokémon and 833 One Piece non-singles. So for sealed, a daily
  archive of our own is the only time series there will ever be.
- Product list row: `idProduct, name, idCategory, categoryName, idExpansion, idMetacard,
  dateAdded`. Pokémon sealed categories: Box Set 1,139 · Booster 830 · Coins 700 ·
  Display 632 · Tins 579 · Theme Decks 561 · Blisters 508 · ETB 174 · … One Piece: Booster
  278 · Lots 194 · Promo Products 143 · Preconstructed Decks 110 · Booster Boxes 108.
- S3 answers `If-None-Match` with `304`, so re-fetching an unchanged file costs nothing.

## Disk cost — why there is no down-sampling

All six files, every day, xz-compressed and byte for byte: **2.28 MB/day ≈ 0.83 GB/year**
(price guides alone ≈ 0.5 GB/year). The box has ~169 GB free. Keeping only one snapshot a
week would save under 0.7 GB a year and lose data that can never be recovered, so the
archive keeps every day; thinning remains possible later, un-thinning never is.

When a queryable table is built (next step), it will be derived from this archive, not
fetched again — and it can afford to be **change-only** like `state/history.db`.

## Collector — `scraper/cardmarket.py`

`python -m scraper.cardmarket` (cron, several times a day) · `--status` · `--ingest FILE…`.
Layout: `state/cardmarket/<createdAt day>/<file>.json.xz`, plus `.etags.json` and the
feed's own `.alarms.json`. Design rules are in the module docstring and CLAUDE.md.

Cron (box config, not enforced by the repo):

```
41 */3 * * * cd /home/alex/Projects/card_scraping && flock -n state/.cardmarket.lock .venv/bin/python -m scraper.cardmarket >/dev/null 2>>logs/cron.err
```

Every 3 hours, around the clock. Only the first run after Cardmarket's ~09:00 refresh
downloads anything; the other seven cost one `304` per file. The spacing is set by the
alarm, not the feed: `alarm.dispatch` restarts an outage whose previous failure is older
than `ALARM_MIN_FAILING_HOURS` (6 h), so runs must be closer than that or an evening
failure would only alarm the next evening. `flock -n` keeps a stuck download from
overlapping the next run (both would write the same `.tmp` names). Logs go to
`logs/cardmarket.log`, not `scraper.log` — a rotating handler is not safe across two
processes.

## Backfill — imported 2026-11-26

All free copies of Cardmarket's own files below were imported (owner's call, the
"All rights reserved" repo included), each filed under its own `createdAt`, first copy
of a day winning, in this precedence: Wayback (raw S3 bytes) → cartabourse → TheDipidis
→ OPASSETS. No download failed, no body was refused, and no source disagreed with
another about a day. `state/cardmarket/.provenance.json` records which source every
backfilled `<day>/<file>` came from (absent = fetched from Cardmarket by the cron), so a
source can be withdrawn later; the one-off script sits beside it
(`state/cardmarket/backfill-2026-11-26.py`, resumable).

| File | Days held | Range | Coverage |
|---|---:|---|---|
| `price_guide_18` (One Piece) | 418 | 2025-08-21 → today | ~27/month, near daily |
| `price_guide_6` (Pokémon) | 144 | 2024-12-30 → today | 1 in Dec 2024, then 21/17/11/17/28/27/21 for May–Nov 2026 |
| `products_nonsingles_6` | 101 | 2026-05-01 → today | sealed catalogue as it was (TheDipidis) |

Days by source: OPASSETS 417, TheDipidis 157 (price guides + product lists), Wayback 62,
cartabourse 23. Not imported: ZyzyThePizi (a change-only reshaping that drops `avg`, not
a snapshot) and optcg-price-history (English singles only). The whole archive is 222 MB.

### Second, wider search for Pokémon (2026-11-27) — the raw history does not exist

Three agents swept code hosts, web archives and derived datasets for any more
`price_guide_6` days. Result: **one** new day (2025-12-28, from
`cyberfactoryIT/pokebase`, merged with its `products_singles_6`), so Pokémon stands at
**144 days**. Checked and empty, so nobody needs to search again:

- **Wayback**, every capture under `downloads.s3.cardmarket.com/productCatalog/`: the 6
  captures beyond the 62 imported repeat a neighbour's digest; no query-string or
  path-style S3 variants exist.
- **Common Crawl**, 2024-22 → 2026-47: only `robots.txt` (403). Four crawls errored and
  were not retried (2025-33, 2025-18, 2025-05, 2024-42).
- **archive.today** answered no timemap. **Hugging Face, Kaggle, Zenodo, archive.org**
  hold no raw dumps.
- **~44 GitHub repos** that download the file keep only derived `prices.json`, push it
  into a database, or start in 2026-07 or later (pokeworth-prices, frogprice, I.R.I.S,
  folio-catalog, hdd94/cardmarket-price-tracker, pokemon-sealed-scanner, …).
  Codeberg's API was unreachable.
- **Wayback Cardmarket product pages** embed a 30-day "Avg. Sell Price" chart, which is
  the only route back past 2026 for EUR sealed. But only ~30 sealed pages have a 200
  capture between 2024-06 and 2026-04, almost all from 2025-10 onward: a sample, not a
  backfill. The 22-capture sample (630 points, 19 products, keyed by URL slug and not
  `idProduct`) is kept in `state/cardmarket/derived/wayback-product-pages/`.

Nobody archived Cardmarket's Pokémon file daily before May 2026, so the remaining
routes to deeper Pokémon history are the two other markets below: tcgcsv (TCGplayer USD,
daily since 2024-02, free) and CardNexus (Cardmarket EUR since 2024-11, needs an
approved account).

## Backfill sources (researched 2026-11-26)

**Hard floor:** Cardmarket made these files public on **2024-06-11** and added sealed
products to the price guide on **2024-10-28**
([news](https://news.cardmarket.com/en/Magic/were-making-the-price-guide-and-product-catalogue-available-for-download),
[news](https://news.cardmarket.com/en/FoW/adding-non-singles-and-accessories-to-the-price-guide)).
Cardmarket keeps no archive (the S3 bucket refuses listing and old versions), so all
earlier history has to come from other people's copies or other markets.

### Copies of Cardmarket's own files (EUR, `idProduct` — drop straight into the archive)

| Source | Game | Range | Density | Verified | Notes |
|---|---|---|---|---|---|
| GitHub `ryscode/OPASSETS` `CM-Data/PriceHistory/YYYY-MM/price_guide_18_<date>.json` | One Piece | 2025-08-21 → today | daily (417 files) | first file parsed: 8,717 products, sealed included | ~1.8 MB/day; no licence; don't clone (2.3 GB repo) |
| Wayback `…/priceGuide/price_guide_6.json` | Pokémon | 2024-12-30, 2026-06-17, ~daily 2026-09-09 → 11-17 | 61 distinct | 2024-12-30 parsed: 51,806 products, 4,094 sealed | `web.archive.org/web/<ts>id_/<url>` |
| GitHub `CapTheAvenger/TheDipidis` `data/price_guide_6.json` (per commit) | Pokémon | 2026-05-01 → 11-24 | 95 days | first commit parsed | **"All rights reserved"** — the owner's call |
| GitHub `PorygonVault/cartabourse` `scripts/price_guide_6.json` (per commit) | Pokémon | 2026-08-23 → 11-25 | 83 days | commit list only | no licence |
| GitHub `ZyzyThePizi/pokemon-price-data` `history/<id%1000>.json` | Pokémon | 2026-09-16 → | change-only, subset of fields (no `avg`) | one shard parsed | MIT code; redundant with the above |

Combined Pokémon coverage: **146 distinct days** (1 in Dec 2024, then 21/17/11/17/30/29/20
for May–Nov 2026). No historical product lists exist anywhere, but `idProduct` is stable,
so today's lists name old rows. The `--ingest` path files each copy under its own
`createdAt`, so overlapping sources dedupe themselves (first copy of a day wins).

### Other markets (different currency / id space — a trend signal, not a French price)

- **tcgcsv.com** — TCGplayer USD, **daily since 2024-02-08**, one `.7z` per day (~2–4 MB,
  all games; Pokémon cat 3, One Piece 68, Pokémon Japan 85), sealed included, free,
  "permission is implicit". Deepest free history. Joins to Cardmarket via a crosswalk:
  TCGdex carries both ids for Pokémon singles; sealed/One Piece need another mapping.
  Not yet checked: whether the 2024 archives already include categories 68/85.
- **CardNexus API** — **Cardmarket EUR** daily since 2024-11-06, per product (365 days
  per call, 120 calls/h), carries `externalIds.cardmarket`. Free "for now" but needs an
  account and approval of the `price-history` permission; terms forbid redistributing
  raw data. The only route to EUR sealed history before the GitHub copies start.
- **Cardmarket product pages via Wayback** — each capture embeds the last 30 days of the
  "Avg. Sell Price" chart as Chart.js JSON (verified on one 151 booster box capture). Live
  pages are behind Cloudflare. Patchy by nature.
- Ruled out as backfill: PriceCharting (API/CSV current-only, data deleted on cancel),
  pokemonpricetracker (Cardmarket only from 2026-03, EN singles), Scrydex/JustTCG/TCGapi
  (USD, paid, short or card-only history), pokemontcg.io (Cardmarket prices a year stale).

### Terms

Cardmarket's T&Cs (20/02/2026 version) say nothing specific about the public files. §9
requires written agreement to *present* cards with their prices, and §10 forbids public
reproduction of platform content. Archiving for private analysis is the use these files
are published for. Showing them on the public `web/` site is a decision to take
deliberately, not by default.

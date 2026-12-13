---
paths:
  - "scraper/deals.py"
  - "scraper/deal_alert.py"
  - "scraper/watchlist.py"
  - "scraper/control.py"
  - "scraper/cli.py"
  - "watchlist*.json"
  - "tests/test_deals.py"
  - "tests/test_deal_alert.py"
  - "tests/test_watchlist.py"
  - "tests/test_cli_routing.py"
  - "docs/deal-channels-and-watchlist.md"
---

_Moved verbatim from the root `CLAUDE.md`._

## Deal detection (price per booster)

`scraper/deals.py` computes a **price per booster** for sealed multi-pack items and
flags **great deals**. The runner attaches it to `product.raw["deal"]` (derived only —
`snapshot()` ignores `raw`, so it never enters dedup/diff state); both notifiers render a
"Prix / booster" line, with 🔥 + a green Discord embed for great deals.

Pack count is derived from the **name** (no descriptions are scraped): an explicit number
(`"boîte de 24 boosters"` → 24; a carton `"12 boîtes de 24 boosters"` → 12×24 = 288), a
word token (`duopack`/`tripack`), or — when the name has no number — a fallback
by game+type from `config.DEAL_PACK_DEFAULTS` (Pokémon display=36, One Piece display=24,
Pokémon ETB=9), shown as "≈ est.". A deal is *great* when price/booster is below
`config.GREAT_DEAL_THRESHOLD` for its currency (`EUR`/`CHF` 6.4, `USD` 5.0 — no FX, each
item is judged against its own market; US retail boosters are cheaper). Only items
with a count ≥ 2 get a per-booster line. Tune the thresholds and the pack table in
`config.py`.

**Implausibility floor** (`config.GREAT_DEAL_MIN`, `EUR`/`CHF`/`USD` 3.0): a per-booster
price *below* the floor is "too good to be true" — usually an over-derived pack count or
bad price data. `DealInfo.implausible` is set, the 🔥 great-deal flag is withheld
(`is_great_deal` stays False), **and** the product is kept out of the curated deal channels
(`deals.is_implausible_deal`, checked in `cli.py`). The per-booster line still renders so
the miscalc stays visible.

## Curated deal channels & watchlist

Two extra Discord channels (`DISCORD_WEBHOOK_POKEMON_DEALS` /
`DISCORD_WEBHOOK_ONE_PIECE_DEALS`) surface only what the owner actively wants to buy. A
product goes there — **in addition** to its normal per-game channel — when it is orderable,
is **not** an implausible deal, and matches **either** the type rules
(`config.DEAL_ALERT_RULES`) or the **watchlist** (`watchlist.json`, edited from the status
channel; **not tracked in git** — it is live data the box owns, see
`watchlist.example.json`).

Two consequences that reach outside this feature: a watchlist keyword **widens the tracking
gate** in `runner.py` (`is_target(...) or matched_watchlist(...)`), so an item named without
"pokemon"/"one piece" is still followed; and these two channels send **one message per
product** (`per_product=True`), because the push notification has to lead with the product
name — the per-game channels stay grouped. For the same reason they **stream**
(`streaming=True`, since 2026-12-13): a site's matches are sent the moment *that site*
finishes, not after the run's slowest site, which the Shopify queue had made ~5 min.

**A price cap cannot decide identity, so the type half of a rule has to carry its own
weight.** Each rule pairs a broad type keyword with a cap calibrated for *one* product, so
any different, **cheaper** product carrying that keyword clears the cap automatically —
being cheaper is exactly what makes it not the thing you want, which is the one thing a cap
can never notice. Measured over the listings **orderable on 2026-09-08**, 51 of the 96
Pokémon listings the type rules admitted were not the product aimed at, while every genuine
French display sat at 189,99–209,99 €, the top 10% of the 210 € cap, with every display
false positive below them. Seven rules fixed that (96 → 45, 51 removed and none added; One
Piece unchanged at 8) and each is a failure the live catalogue produced: keywords match
**tokens** (`deals.keyword_pattern` — "upc" inside "C*upc*anaille" put a 0,50 € single card
under the 280 € rule); an ETB is a "Coffret Dresseur **Élite**" in all three spellings the
shops write, never a bare "dresseur" (which also names the 40 € Trainer's Toolkit — 353 of
391 "dresseur" titles say élite/ETB and none of the other 38 is an ETB); an accessory
**after** the type word owns it too (`classify._CASE_BACKWARD_RE`'s problem — "Elite Trainer
Box Protection Acrylique"); a display holds **boosters** ("Display de 10 Mini Tins" is
`classify`'s `case` failure one shelf up) and a **full** display's worth of them; a freebie's
count is not the display's own (`_before_bundle`, cutting at the `+` only); and the French
test is taken at its stricter setting, layering `classify.extract_language` over
`filters.is_french_product`, whose narrower vocabulary knows neither `KO`/`KR` nor the flag
emoji. That last one is the orderability gate's precedent — a curated buy channel refuses
what the general channel tolerates.

**Two of those rules are scoped by a set, not a threshold, and the reason generalises: a
rule here must be checked against the whole corpus, never only against what is buyable
while it is being written.** The product that is out of stock today is exactly the one this
channel exists to catch tomorrow, so a snapshot sweep showing "no genuine listing lost"
proves very little. `_FULL_DISPLAY` holds a **set** of full-display sizes per game because
"smaller" was never the test — One Piece's Premium Booster displays (PRB-01/PRB-02) hold
**20** and are the *dearer* per-booster SKU, so a single-number rule sent four French
listings at 119,99–159,90 € dark on their next restock, invisibly, since every one of them
was sold out the day the rule was written.

Routing criteria, those six rules with their measurements, what still gets through, the
watchlist row schema, the per-product send guards, and how `language_hint` /
`filters.is_french_product` decide "is this French?" are in
**`docs/deal-channels-and-watchlist.md`**.


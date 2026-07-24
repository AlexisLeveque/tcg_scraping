# Relic TCG — recon spec

- **Site**: https://www.relictcg.com
- **Scraper slug**: `relictcg`
- **Platform**: Shopify (Cloudflare in front, no bot challenge on the JSON API)
- **Recon date**: 2026-07-25
- **Fixture**: `fixtures/relictcg.json` — curated 6-product subset of the live payload
  (see "Fixture" below)

## What the store sells

A French multi-game card shop: Magic (633), Pokémon, Flesh & Blood, Lorcana,
Riftbound, One Piece, plus a very large graded-singles business
("Cartes Gradées Pokémon" alone is 1001 items) and 433 accessories. Roughly
5000 published products in total, of which **~221 are target-game sealed
product**. That ratio is what drives the request strategy below.

## Data source: `products.json`, not HTML

Every listing is served by the standard Shopify JSON API, both store-wide
(`/products.json`) and per collection
(`/collections/<handle>/products.json?limit=250&page=N`). No HTML parsing is
needed and no JS rendering is involved. The payload carries everything we
need: `id`, `title`, `handle`, `product_type`, `tags`, `variants[].price`,
`variants[].available`, `images[].src`.

## Request efficiency — 5 requests/run

The store-wide feed is **not** usable at this cadence: ~5000 published products
= 20+ pages of 250, ~40 MB/run, to reach ~221 relevant items. Instead the
scraper reads five hand-picked collections, all single-game, all currently one
page each:

| handle | live count | why |
|---|---|---|
| `pokemon` ("Produits Pokémon") | 119 | the main Pokémon sealed shelf |
| `pokemon-japonais` | 82 | JP imports; **68 of them are in no other collection** |
| `pokemon-display-boosters` | 46 | 2 sealed items the two above miss |
| `pokemon-coffrets` | 45 | 1 sealed item the others miss |
| `one-piece` | 31 | superset of every One Piece sub-collection |

Union = **221 unique products** (190 Pokémon, 31 One Piece) for **5 requests**.
Verified during recon:

- `pokemon` ∪ `pokemon-japonais` alone = 187; the two extra display/coffret
  collections add exactly 3 more real sealed items (a 1999 Topps sticker
  booster, `Booster - Épée et Bouclier : Origine Perdue [EB11]`, and
  `Bundle - Méga-Évolution - Héros Transcendants [ME2.5]`).
- `one-piece` (31) is a strict superset of `display-boosters-one-piece`,
  `coffrets-one-piece`, `nouveautes-one-piece` and `precommandes-one-piece`
  (28 unique between them), so those four cost nothing to skip.
- `nouveautes-pokemon` (18) and `precommandes-pokemon` (1) are **fully
  contained** in `pokemon` — skipped, zero coverage loss.
- `a-ne-pas-rater` ("Pokémon - À ne pas rater") adds 4 items over the set
  above, and **all four are graded singles** (`Draco 048/128 - E-Series -
  Akatsu Grading 9.5`), not sealed product — skipped deliberately.

The scraper still paginates (via `scraper.shopify.iter_collection_products`), so
a collection growing past 250 costs one extra request rather than silently
truncating.

**A deliberate coverage-over-leanness call.** `pokemon-display-boosters` and
`pokemon-coffrets` are 2 of the 5 requests (~230 KB of the ~740 KB fetched per
run, ~66 MB/day at 288 runs) and contribute only those 3 unique products — 1.4%
of coverage for 40% of the request budget. They are kept anyway: the 3 items are
genuine sealed product, these two shelves are exactly where a new display or
coffret lands first, and the alternative is a permanent blind spot in the two
categories the project cares most about. Dropping them to 3 requests/run is the
obvious lever if this site ever needs trimming — noted here so the trade is a
decision on record rather than an oversight.

## Field mapping

| `Product` field | Source |
|---|---|
| `id` | `p["id"]` (Shopify numeric product id, stable) |
| `name` | `p["title"]` |
| `url` | `https://www.relictcg.com/products/{p["handle"]}` |
| `price` | cheapest **orderable** variant, `"{price} €"` — see gotcha #2 |
| `availability` | any variant `available` → `IN_STOCK`, else `OUT_OF_STOCK` — gotcha #1 |
| `image_url` | `p["images"][0]["src"]` |
| `category` | `"<game label> <product_type>"` — gotcha #3 |
| `release` | **not extracted** — gotcha #4 |

Language is left to the central `filters.is_french` heuristic: this is a French
store that lists French products as `- FR` and tags imports `- JPN` / `- EN` in
the title, exactly the shape that heuristic expects. **No `language_hint`** (the
catalogue is mixed, not import-only).

## Gotchas

### 1. The store exposes no usable pre-order signal

Product pages contain no "précommande" / "pre-order" wording at all (checked on
a live item from the store's own pre-order shelf), and there is no pre-order
tag. There *is* a `precommandes-1` ("Précommandes") collection, but it is
**stale**: it currently lists `Tri-Pack Méga-Évolution — Équilibre Parfait
[ME03]`, whose own description says *"disponible le 27 mars 2026"* — four
months in the past — and which is `available: true` and ships today. Labelling
that as `PREORDER` would tell a buyer "not yet shipped" about an item that
ships now, for no alerting gain (both `PREORDER` and `IN_STOCK` are orderable
and alert identically).

So availability is the two-state mapping above. This costs nothing in practice:
an unavailable item that later opens fires `BACK_IN_STOCK`, which alerts just
like `PREORDER_OPEN` would. Only 69 of 221 items are currently available, and
`config.NOTIFY_ONLY_ORDERABLE` keeps the other 152 out of the channels until
they become buyable.

### 2. Variants: colour options, so read *all* of them

Three live products are split into colour variants — `Pokébox - Choc Paradox`
(Serpente-eau / Vert-de-fer), `Coffret Dresseur d'Élite - Forces Temporelles
[EV05]`, `Coffret Dresseur d'Élite [EV01]` (Écarlate / Violet). Prices are
identical across the split today, but availability is per variant, so a box
still buyable in one colour must read as orderable. The scraper therefore takes
`available = any(variants)` and prices at the cheapest orderable variant, rather
than `variants[0]` (cf. `sites/vcollect.py`, where the same shortcut would have
overstated prices by 15-20 €).

### 3. `category` must carry the game — many titles never say it

The central `config.KEYWORDS` filter matches `name + category` against
`"pokemon"` / `"one piece"`, and a sizeable share of Pokémon titles here carry
no game word: `Display - Stars Étincelantes [EB09] - FR`, `Display - Star Birth
- S9 - JPN`, `Pokébox - Méga Ectoplasma - FR`, `Coffret Dresseur d'Elite -
Écarlate et Violet [EV01] - FR`. All five scraped collections are single-game by
construction, so the scraper injects the known game label into `category` and
pins `product.game`, exactly as `sites/hikaru.py` does.

`category` is `"<game label> <product_type>"`. The store's `product_type` values
are `""`, `"Jeux de cartes"`, `"Cartes à Collectionner"` and `"Pokémon
Japonais"` — none contain a `deal_alert` type keyword (display / dresseur / upc
/ duopack / booster bundle), so passing the type through cannot fabricate a
product-type claim. Raw `tags` are **not** passed through (they include
`display`, `tri-pack`, `booster`, `premium` — free-form merchandising labels
that would act as type claims the product's own name never makes; same rule as
hikaru).

### 4. No structured release date

There is no release-date field, and the dates that exist live in marketing prose
inside `body_html` (*"…l'extension Méga-Évolution – Équilibre Parfait,
disponible le 27 mars 2026…"*) — a sentence about the **set**, frequently
already in the past, repeated verbatim across every SKU of that set. Extracting
it would mostly produce stale dates, and nothing consumes `release` except
display, so it is left `None`.

### 5. JP displays and the estimated pack count

`config.DEAL_PACK_DEFAULTS` estimates **36** boosters for a Pokémon display,
which is the FR/EN box. JP boxes hold 30 or (increasingly) 20, and this site
carries ~40 of them, so the estimate is wrong on a large, recurring slice of the
catalogue. Two visible consequences, in opposite directions:

- **Below the floor** — `Display Pokémon - Battle Partners - SV9 - JPN` at 100 €
  estimates 2.78 €/booster, under `GREAT_DEAL_MIN` (3.0), so `deals` marks it
  implausible and withholds the 🔥 flag. Working as designed.
- **Above the floor, and louder** — `Display Pokémon - Black Bolt - SV11b - JPN`
  at 120 € estimates 3.33 €/booster and *does* get the 🔥 great-deal flag and
  the green embed, when a 20-pack box is really 6.00 €/booster: no deal at all.
  Expect a steady trickle of such flags in the Pokémon channel from this site's
  JP shelf.

Both are central-config behaviour (`DEAL_PACK_DEFAULTS` has no JP-specific
entry), not a scraper fault — the per-booster line always renders "≈ est." when
the count was guessed. Recorded here so it isn't later diagnosed as a bug in
this site. The fix, if wanted, is a language-aware pack default in `config.py`,
which would benefit every import-carrying site, not just this one.

## Fixture

`fixtures/relictcg.json` is a curated 6-product subset in the native
`{"products": [...]}` shape, one product per behaviour that matters:

| id | title | covers |
|---|---|---|
| 16318713430361 | Display - Pokémon - Méga-Évolution - Nuit Noire [ME05] - FR | FR display, `IN_STOCK`, game word present |
| 7815512621279 | Display - Stars Étincelantes [EB09] - FR | **no game word in title** (needs `category`), `OUT_OF_STOCK`, empty `product_type` |
| 15127726424409 | Display Pokémon - Battle Partners - SV9 - JPN | JP import (non-French), `IN_STOCK` |
| 8015495692511 | Coffret Dresseur d'Elite - Écarlate et Violet [EV01] - FR | multi-variant (2 colours), ETB deal-rule type, `OUT_OF_STOCK` |
| 16387140845913 | Booster - Legacy of the Master - OP12 - EN | One Piece, EN import, `IN_STOCK` |
| 16169056207193 | Display - Aventure sur l'ïle de Dieu - OP15 - FR | One Piece FR display, `OUT_OF_STOCK` |

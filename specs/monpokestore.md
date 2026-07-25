# Monpokestore — recon spec

- **Site**: https://www.monpokestore.fr
- **Scraper slug**: `monpokestore`
- **Platform**: Shopify (no bot challenge on the JSON API)
- **Recon date**: 2026-07-25
- **Fixture**: `fixtures/monpokestore.json` — curated 9-product subset of the live
  payload (see "Fixture" below)

## What the store sells

A French Pokémon-first shop (the name is the mission statement): **361 published
products**, of which **276 are tagged `POKEMON`** and 6 `One Piece`. The rest is
other games (Magic 8, Yu-Gi-Oh 6, Force of Will 15, Riftbound/LoL 6, Lorcana 3,
Altered 3) plus its own accessory line ("Phoenix Shield" sleeves, toploaders,
acrylic protections), figurines and plushes.

The Pokémon side is the full sealed range: displays, ETBs, coffrets, pokébox /
mini tins, duopacks/tripacks, blisters and bundles — i.e. exactly what the
project's deal rules target.

## Data source: `products.json`, not HTML

Standard Shopify JSON API, store-wide at `/products.json?limit=250&page=N`. No
HTML parsing, no JS rendering. The payload carries everything needed: `id`,
`title`, `handle`, `product_type`, `tags`, `variants[].price`,
`variants[].available`, `images[].src`.

## Request efficiency — 2 requests/run

The whole catalogue is 361 products = **2 pages of 250**, so the store-wide feed
is both the leanest *and* the most complete source: page 2 comes back short
(111 < 250), which is `scraper.shopify.iter_collection_products`'s stop signal,
so no third request is spent confirming the end.

Per-collection fetching was rejected: it would cost one request *per collection*
(the store has a dozen: `pokemon`, `display`, `etb`, `coffret`, …) to cover the
same items the root feed returns in two. ~2.9 MB/run of JSON, which is on the
lean end for this project (a paginated HTML site costs 25–35 requests).

If the catalogue grows past 500 products the loop simply spends a third request;
`MAX_PAGES = 20` bounds it.

## Field mapping

| `Product` field | Source |
|---|---|
| `id` | `p["id"]` (Shopify numeric product id, stable) |
| `name` | `p["title"]` |
| `url` | `https://www.monpokestore.fr/products/{p["handle"]}` |
| `price` | cheapest **orderable** variant, `"{price} €"` — see gotcha #3 |
| `availability` | any variant `available` → `IN_STOCK`, else `OUT_OF_STOCK` — gotcha #2 |
| `image_url` | `p["images"][0]["src"]` |
| `category` | game label **only**, from `tags` — gotcha #1 |
| `release` | **not extracted** — gotcha #4 |

Language is left to the central `filters.is_french` heuristic: this is a French
store that lists French products as `– VF` and tags imports `– EN` / `– JAP` in
the title, exactly the shape that heuristic expects (`_LANG_CODE_RE` already
covers both codes). **No `language_hint`** — the catalogue is
overwhelmingly French, not import-only.

## Gotchas

### 1. `category` carries the game label and NOT `product_type`

Two independent problems, one field.

**The game must be injected.** `config.KEYWORDS` matches `name + category`
against `"pokemon"` / `"one piece"`, and **39 of the 276 `POKEMON`-tagged
products never say so in the title**: `[DEFAUT]-Coffret Méga-Zygarde-Ex - VF`,
`Blister Nuit Noire (ME05) – VF`, `Tripack Écarlate et Violet…`. Without a label
they are silently dropped. The store's own `tags` are a reliable per-product
game claim (`POKEMON`, `One Piece`, and one tag per rival game), so the scraper
maps the tag to a game, writes the label into `category` and pins
`product.game`. A product with no target-game tag gets **no** label and falls
back to the central name-based detection, which is what keeps Magic / Yu-Gi-Oh /
Force of Will / Riftbound out.

**`product_type` must NOT be passed through.** Unlike relictcg (whose types are
innocuous strings like "Jeux de cartes"), this store's `product_type` vocabulary
is made of deal-rule type keywords *and* is imprecise:

| `product_type` | count | why it is unsafe |
|---|---|---|
| `Display` | 29 | includes 4 **bundles**, not displays — `Pokémon JCC – Bundle de 6 Boosters Chaos Ascendant (ME04)`, `Duo Bundle EV10.5`, `lot Bundle + Sleeve - IMPARFAIT` |
| `Duopack/Tripack` | 35 | asserts *both* `duopack` and `tripack` on every item, including `Lot 4 Tripacks Pokémon : 2x ME2.5 + 2x ME03` and `Pack 3 Boosters Reptincel` |
| `ETB` | 31 | includes `Lot Pokémon Nuit Noire (ME05) + Accessoires Protection Phoenix Shield` |
| `Booster/Blister/Deck`, `PokeBox/PokeBall/miniTins` | 63 | multi-type slash labels |

`deals.pack_count` and `deal_alert._matches_type` both read
`normalize(f"{name} {category}")`, so injecting the type:

- **fabricates booster counts.** `Pokémon JCC – lot Bundle + Sleeve - IMPARFAIT`
  (37,90 €, typed `Display`) has no count in its name; with the type appended it
  takes the Pokémon display default of **36 boosters** and publishes a 1,05 €
  per-booster line for a lot that contains no display. Verified in
  `tests/test_monpokestore.py`. `"Duopack/Tripack"` is the same failure with
  `estimated=False` — a *confident* wrong count of 2 or 3 on
  `Lot 4 Tripacks Pokémon : 2x ME2.5 + 2x ME03`.
- **mis-routes to the curated deals channel.** A typed-`Display` item matches the
  Pokémon display rule (cap 210 €) on the type alone. Two of today's four
  mislabelled items happen to be spared by *other* gates — the accessory guard
  (`Sleeve` ahead of the type signal) and the implausibility floor
  (79,90 € / 36 = 2,22 € < 3,00 €) — but that is incidental protection, not
  design: any of the 29 `Display`-typed items priced above the floor would be
  routed on the store's say-so rather than its own name.

This is the displayz/hikaru failure mode with a third source.

The names are fully descriptive here (only 6 of 361 titles lack their own type
word, and 5 of those are the mislabelled bundles above), so dropping
`product_type` costs nothing: the type comes from the product's own claim.

Cost of the tag-only label: one item, `[EB11] - Carton 36 Blister Origines
Perdues`, is Pokémon but carries **no tag and no game word**, so it is not
tracked. Asserting a game for untagged items is not possible on a mixed-game
feed — accepted, and it is a single out-of-stock item.

### 2. No usable pre-order signal

No `précommande` wording in any title, no pre-order tag, no pre-order
collection. Nine product *descriptions* mention "précommande", but as marketing
copy ("Pourquoi précommander Nuit Noire ?") on items that are `available: true`
and shipping — not a state we can read. So availability is the honest two-state
mapping of Shopify's own `available` flag (110 available / 251 not, at recon
time).

This costs nothing in alerting: an unavailable item that opens later fires
`BACK_IN_STOCK`, which alerts exactly like `PREORDER_OPEN` would, and
`config.NOTIFY_ONLY_ORDERABLE` keeps the unavailable ones out of the channels
until they are buyable.

### 3. Variants: three products are option-split

`Peluche Pokémon 20 cm` (6 plush characters), `Pokémon Re-Ment – Little Night
Collection` (6 figures) and a Magic commander deck are split into option
variants; the other 358 are `Default Title`. Prices are uniform within each
split today, but availability is per variant (`Evoli` sold out while `Pikachu`
ships), so the scraper reads **all** variants: `available = any(...)`, price =
cheapest orderable variant. Same rule as `sites/vcollect.py` and
`sites/relictcg.py`, where `variants[0]` would have mis-stated the price.

### 4. No structured release date

The feed exposes `published_at` / `created_at` (when the listing went up), never
a release date. Some titles carry a month — `Mini Tin Pokémon Illumis (Juin
2026)` — but inconsistently and without a day, so nothing reliable is parsed;
`release` is left `None`, as on most sites here.

### 5. `[DEFAUT]` / `[DÉFAUT]` prefixes are damaged-box listings

The store re-sells damaged-packaging items under a `[DEFAUT]` title prefix at a
discount (e.g. `[DEFAUT]-Coffret Méga-Zygarde-Ex - VF`). They are genuine sealed
product and are left in: the prefix is visible in the alert title, and the lower
price is real. Noted so a future "why is this coffret 15 € under the others"
question has an answer.

## Fixture

`fixtures/monpokestore.json` is a 10-product hand-picked subset of the live
payload, in the store's own response shape (`{"products": [...]}`), chosen to
cover every branch:

| id | why |
|---|---|
| `10912336478545` | FR display, in stock, `POKEMON` tag, `product_type: Display` |
| `10714981204305` | **bundle** typed `Display` — the gotcha #1 regression case |
| `8809748234577` | no tag, no game word — the accepted blind spot |
| `9148306096465` | One Piece **JAP** import, in stock |
| `10195164627281` | One Piece FR display, out of stock |
| `8997935939921` | Yu-Gi-Oh display — must be dropped by `is_target` |
| `9022285545809` | multi-variant (6 plush options, mixed availability) |
| `10912378618193` | ETB, out of stock |
| `10879521030481` | `POKEMON`-tagged title with **no game word** — needs the label |
| `10749072998737` | lot typed `Display` with no count in its name — the gotcha #1 pack-count regression |

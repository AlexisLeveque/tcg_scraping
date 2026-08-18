# Site spec: snooop

- **Base URL:** `https://snooop.gg`
- **Listing URL(s):** two Shopify collection JSON feeds —
  `https://snooop.gg/collections/trading-card-game-pokemon/products.json?limit=250&page=N`
  and `https://snooop.gg/collections/trading-card-game-one-piece/products.json?limit=250&page=N`.
- **Rendering:** JSON API (Shopify storefront `products.json`). No HTML parsing, no JS
  execution. Confirmed Shopify by the storefront markup (`//snooop.gg/cdn/shop/...`), the
  Shopify-generated `robots.txt` (UCP/MCP endpoints, `bots@shopify.com` contact), and the
  canonical `/collections/<handle>/products.json` shape.
- **robots.txt / rate limits:** standard Shopify robots.txt. `Allow: /` broadly; disallows
  `/cart`, `/checkout`, `/account`, `/orders`, `/services`, `/sf_*` and the usual crawl-trap
  query params (`*sort_by*`, `*filter*&*filter*`, `*preview_theme_id*`). `products.json` is
  **not** disallowed and no crawl-delay is specified. The robots preamble asks agents not to
  automate *checkout* — irrelevant here: this scraper only reads the public catalogue feed and
  never touches cart or payment. Fetching goes through the project's shared client, so the
  per-host delay plus the shared `shopify` throttle group apply.
- **Shop:** Snooop, a physical pop-culture/TCG shop in Bayonne (France) with a Shopify
  storefront. Prices in EUR. Mixed catalogue (Pokémon, One Piece, Magic, Lorcana, Yu-Gi-Oh!,
  Riftbound, Lego, figurines…), of which only the two tracked games matter here.
- **Games covered & how distinguished:** both tracked games, in **one collection each**
  (`trading-card-game-pokemon`, `trading-card-game-one-piece`), so the game is known per
  request — **no `game_hint`** (that is one game per scraper, and this site sells both).
  Titles almost always name the game (`"Display | Pokémon | Abyss Eye (m5) | 🇯🇵"`), but not
  always: 4/531 Pokémon and 10/164 One Piece titles don't (`"Inscription | Combat de Ligue |
  Vendredi 28 Août 2026"`, `"Booster | Star Wars | The 140 Card Collection | Topps"`), so the
  scraper injects the game label into `category` — see the `category` row below.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` from 1).

**Stop condition:** loop until a page returns fewer than 250 products (the shared
`scraper.shopify.iter_collection_products` helper does exactly this, bounded by its
`MAX_PAGES` cap). Measured 2026-08-19:

| collection | products | pages at `limit=250` |
|---|---|---|
| `trading-card-game-pokemon` | 531 | 3 (250 + 250 + 31) |
| `trading-card-game-one-piece` | 164 | 1 |

(The `collections.json` listing advertises `products_count` 578 / 172 — slightly above what
`products.json` returns, the usual Shopify count-vs-feed discrepancy for unpublished or
channel-restricted items. Not actionable.)

## Request budget

- **Listings to fetch per run:** **2** (one collection per game).
- **Max page size used:** `limit=250` — Shopify's hard cap.
- **Estimated requests per run:** **4** = 3 (Pokémon) + 1 (One Piece). The short-page stop
  condition means no wasted call to a known-empty page.
- **Redundant listings dropped:**
  - **`/products.json` (site-wide)** — would pull the whole shop (Magic, Lorcana, Lego,
    ~907 Rise singles, 2001 items in "Dernière Chance"), costing far more requests than the
    two game collections while adding nothing trackable. Dropped.
  - **`trading-card-game`** (1183 products, the parent collection) — a superset of the two
    game collections plus every other TCG. Dropped for the same reason.
  - **`nouveautes` / `ils-sont-de-retour` / `prix-casses`** — merchandising views of products
    already inside the game collections. They carry no field the game collections lack (the
    "new"/"restocked"/"discount" state is already on each product as a tag), so they would be
    pure extra requests. Dropped.
  - **No pre-order-only collection exists** on this store — pre-orders live *inside* the game
    collections and are marked in the title (see Availability). So there is no second
    "catch open pre-orders" listing to add.
- **Dedup note:** the two collection handles are static (hardcoded, not discovered from a nav
  page), and a product carries exactly one of `tcg.pokemon` / `tcg.one-piece`, so the two
  feeds do not overlap. No cross-listing dedup needed.

## Product container

Not applicable (JSON API). Iterate `data["products"]`.

Fixtures are **curated subsets** of the real feeds captured 2026-08-19, hand-picked to cover
every branch below, with each product's JSON left untouched:

- `fixtures/snooop_pokemon.json` — 11 products (in-stock FR & JP, multi-variant with the
  first variant sold out, multi-variant all sold out, two "A Paraitre" placeholder-priced
  items, an "A Paraître" item with a real price, an 🇬🇧 item, a flagless item, a `Tournoi`
  entry, and one whose release date sits in an *attributed* `<strong data-start=…>`).
- `fixtures/snooop_one_piece.json` — 6 products (both live `Précommande` items, an in-stock
  🇯🇵 display, a 🇨🇳 item, an in-stock 🇫🇷 deck, a `Tournoi` entry).

## Field mapping

Endpoint: `GET https://snooop.gg/collections/<handle>/products.json?limit=250&page=N`

| Product field | Source | Notes |
|---|---|---|
| `id` | `product.id` | Shopify's numeric product id, stringified. Stable across renames (see gotcha #2). |
| `name` | `product.title` | Pipe-separated (`"Type \| Game \| Set \| 🇫🇷"`). Kept verbatim — the type and any explicit booster count (`"Display (36 boosters)"`, `"Tripack"`) are what `scraper.deals.pack_count` reads. |
| `url` | `f"{base_url}/products/{product.handle}"` | Skip the product when `handle` is missing (a dead link is worse than no alert). |
| `price` | cheapest **orderable** variant's `price`, `"NN.NN €"` | **Not `variants[0]`** — see gotcha #1. `0.00` (the store's placeholder for an announced item) maps to `None`, not `"0.00 €"`. |
| `release` | `body_html`: `Date de sortie officielle : <date>` | Raw string (`"28/08/2026"`, `"14 novembre 2025"`, `"Juillet 2026"`). `"à confirmer"` yields `None`. Informational only — it never drives availability here. **Match on tag-stripped HTML**: the markup between the label and the date varies with the editor that wrote the description (bare `<strong>`, attributed `<strong data-start=…>` on 16/695 products, `<span>`), and matching the tags themselves silently dropped every attributed date — 15 dates parse across the live catalogue, 12 did before. |
| `availability` | title prefix + any-variant orderability | See the table below. |
| `image_url` | `product.images[0].src` | Absolute Shopify CDN URL already. |
| `category` | `f"{game_label} {product.product_type}"` | Game label from the collection being fetched (`"Pokémon"` / `"One Piece"`), so the ~2 % of titles that never name the game still pass `filters.is_target`; `product_type` is the store's own **per-product** type (`Display`, `Boosters`, `Coffret`, `Deck`, `Tournoi`), which is what `deals`/`deal_alert` need. Per-product type + game label is exactly the pattern `sites/hitndrop.py` uses. |
| `language` | flag emoji in the title | 🇫🇷→`fr`, 🇯🇵→`jp`, 🇬🇧→`en`, 🇨🇳→`cn`, 🇩🇪→`de`. No flag → `None` (fall back to the central name heuristic). See gotcha #3. |

## Availability mapping

The store encodes state in the **title prefix**, not in tags or a metafield:

| Title | Any variant `available` | → |
|---|---|---|
| starts with `Précommande` / `A Paraitre` / `A Paraître` | `true` | `PREORDER` |
| starts with `Précommande` / `A Paraitre` / `A Paraître` | `false` | `COMING_SOON` |
| anything else | `true` | `IN_STOCK` |
| anything else | `false` | `OUT_OF_STOCK` |

Notes:

- `A Paraitre` (unaccented, 18 items) is an *announced* product, almost always with a `0.00`
  placeholder price; `Précommande` (2 items) is one where the price is known. Both are
  "announced, orderability decided by the variant flag", so they share one branch — the
  distinction between them is the price, which the price field already carries.
- The **`rupture` tag** (529/695 products) is a perfectly redundant mirror of "no variant is
  available" (measured: 529 rupture ⇔ 529 all-unavailable, zero disagreements). Availability
  is read from the variant flags, which are the authoritative Shopify field; the tag is not
  used, and store tags are deliberately **not** joined into `category` (see the
  `category-carries-game-and-type` note in CLAUDE.md/memory — a free-form merchandising tag
  becomes a product-type claim).
- **The `PREORDER` branch is not exercised by live data today** — both current `Précommande`
  items are sold out (`available: false`), and every `A Paraitre` item is too. It is the
  correct forward-looking mapping (and the transition into it is exactly the
  `PREORDER_OPEN` event this project exists to catch), so it ships as specced and is
  covered by a unit test on the mapping function rather than by a fixture product.

## Gotchas

1. **`variants[0]` is not safe here.** 31/695 products are multi-variant (character/deck
   variants of a mini tin, blister boosters), and the first-listed variant can be the sold-out
   or the dearest one: `"Booster sous Blister | Pokémon | XY Évolutions (XY12) | 🇫🇷"` lists
   `Dracaufeu 259.90 (sold out)` first, then three orderable variants at `229.90`. Taking
   `variants[0]` would report it out of stock at a price you cannot pay. Availability is
   therefore `any(v.available)` and the price is the cheapest **orderable** variant (falling
   back to the cheapest listed price when nothing is orderable, which is the useful preview
   for a sold-out item). Same rule, same rationale as `sites/vcollect.py`.
2. **A `0.00` price is a placeholder, not a price.** Every "A Paraitre" item is listed at
   `0.00` until the shop sets its real price. Emitting `"0.00 €"` would fire a bogus
   `PRICE_APPEARED` immediately and a bogus "drop" later; it maps to `None` (the shared
   `scraper.shopify.parse_common_fields` makes the same call, for the same reason).
3. **The language marker is a flag emoji, not a word.** Titles carry 🇫🇷/🇯🇵/🇬🇧/🇨🇳/🇩🇪
   (measured: 487/136/46/7/1 of 695, 18 with no flag) and are otherwise written in French.
   `filters.is_french` only looks for language *words* and short codes (`JP`, `japonais`…),
   so without an explicit `Product.language` every Japanese display here would read as French
   and could reach the French-only curated deal channels. The scraper sets `language` from the
   flag; a title with no flag leaves it `None` so the central heuristic still applies.
4. **`Tournoi` products are event tickets, not products.** 11 items ("Inscription | Combat de
   Ligue | …", "Inscription | Avant-Première OP-17 | …") sit in the game collections with a
   `Tournoi` `product_type`. No scraper-side filtering is needed: `config.EXCLUDE_KEYWORDS`
   already contains `"tournoi"`, and it matches on `name + category` — which is precisely why
   `product_type` must be carried into `category` rather than dropped.
5. **A handful of products are mis-collected by the store**, e.g. `"Booster | Star Wars | The
   140 Card Collection | Topps"` sits in the Pokémon collection. Injecting the collection's
   game label into `category` means such an item is tracked (and routed) as Pokémon. This is
   the store's own classification; the alternative (trusting titles only) would drop the 14
   legitimate products whose titles never name the game. Accepted.
6. **A damaged variant can undercut the reported price** — *accepted, not fixed*
   (owner's call, 2026-08-19). One product in 695 (`"Booster sous Blister | Pokémon |
   Soleil et Lune | Tonnerre Perdu"`) lists a `Pierroteknik blister abimé` variant at
   99,90 € beside four intact ones at 119,90 €, so "cheapest orderable" reports 99,90 €
   whenever the damaged one is in stock and 119,90 € when it is not — a `PRICE_CHANGED`
   *drop* alert (drops are never suppressed) on a product whose real price never moved.
   Kept because the 99,90 € is a genuinely buyable price, so the alert is redundant
   rather than wrong, and because the alternative (skipping variants whose title marks
   damage) is a heuristic fitted to a single product that would quote an unbuyable price
   the day only the damaged one is left. Note the store's `sku` is useless as a condition
   signal: `"occasion"` appears on 333 products including brand-new sealed JP displays.
7. **`"Display (N Mini Tins)"` inherits the ×36 booster default** — *accepted, not fixed*
   (owner's call, 2026-08-19). Three products are displays *of* something other than
   boosters (`"Display (10 Mini Tins)"` ×2, `"Display (10 bundles)"`); `deals.pack_count`
   finds no explicit booster count in the name and falls back to
   `DEAL_PACK_DEFAULTS`' 36, so a 179,90 € mini-tin display scores 5,00 €/booster and is
   flagged 🔥 — and would route into the curated Pokémon deal channel under the display
   rule's 210 € cap if it came back in stock (both mini-tin ones are sold out today).
   This is **not fixable in the site plugin**: `pack_count` reads name + category, and the
   name legitimately leads with "Display", so the only levers are central
   (`deals.pack_count` for the 🔥 *and* `deal_alert._TYPE_KEYWORDS` matching for the
   routing, mirroring the existing "demi display" partial-qualifier rule). Deferred rather
   than bundled into a single-site PR.
8. **`limit`/`page` must both be sent.** `products.json` defaults to 30 products/page; the
   shared helper always sends `limit=250`.

## Verification

- Live fetch 2026-08-19: 531 Pokémon + 164 One Piece products over 4 requests, all 200 OK.
- The store is Shopify, so the scraper sets `throttle_group = "shopify"` and
  `impersonate = "chrome"` (enforced for every Shopify site by
  `tests/test_throttle_groups.py`).

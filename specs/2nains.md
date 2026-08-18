# 2nains.ch — scraper spec

Recon date: **2026-08-18**. Implemented in `sites/deuxnains.py`, tests in
`tests/test_2nains.py`, fixtures `fixtures/2nains_{pokemon,one_piece,pre_commandes}.json`.

Site id: **`2nains`** (the module is `sites/deuxnains.py` — a module name may not
start with a digit; `name` is what `config.SITES` and `state/<name>.json` use, and
it is unrelated to the file name, as with `shop-tcg` / `sites/shop_tcg.py`).

## Platform

Les 2 Nains (Yverdon-les-Bains, **Switzerland** — prices in **CHF**). A
WordPress / **WooCommerce** shop on Apache behind a NitroPack cache
(`x-nitro-cache: HIT`). The public, unauthenticated **Store API**
(`/wp-json/wc/store/v1/products`) serves the catalogue as JSON, so there is no
HTML to parse. Same endpoint family as `lantredepo`, `all4play`, `pokemoms`,
`lecercledujeu` and `lecoindesbarons`.

**No `impersonate`**: plain `requests` (urllib3's own TLS fingerprint, default
UA) got 200 and the full 32-product Pokémon listing, verified 2026-08-18.
Not Shopify, so **no `throttle_group`**.

**No `absence_means_unavailable`**: this shop does *not* hide sold-out products.
The Pokémon listing returns 9 items with `is_in_stock: false` (e.g. 96019
"Coffret Académie de Combat V3", 147325 "Mini Tin Héros Transcendants"), so a
sell-out flips the flag rather than removing the product — the default
"absence is a fetch gap" reading is the correct one here.

## Request budget — 3 requests/run

```
https://2nains.ch/wp-json/wc/store/v1/products
  ?category=pokemon            # then one-piece, then pre-commandes
  &orderby=id&order=asc
  &per_page=100&page=N
  &_fields=id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images
```

| Listing | Products | Game |
| --- | --- | --- |
| `pokemon` (term 74) | 32 | Pokémon — from the request |
| `one-piece` (term 953) | 23 | One Piece — from the request |
| `pre-commandes` (term 182) | 21 | read off the product, else left to the engine |

One page each (`X-WP-Total` 32 / 23 / 21), so 3 requests per run.

| Decision | Why |
| --- | --- |
| One request **per game** | Same reasoning as `lecoindesbarons`: the game is a property of the *request*, so it can never be un-derivable. Both listings fit one page, so a combined `category=pokemon,one-piece` OR would save nothing. |
| `per_page=100` | Server cap. `per_page=200` → HTTP 400 `rest_invalid_param`. |
| `orderby=id&order=asc` | Pagination safety: the default date/menu order can shift *between* two page requests and move a product across the page boundary. Ids are immutable. |
| `_fields=…` | 73.6 KB vs 171.5 KB untrimmed for the 32-product Pokémon page — worth it at 288 runs/day. |

**Pagination stop signal:** a page shorter than `per_page` is the last one
(`MAX_PAGES = 10` is a runaway guard, not an expected limit).
`X-WP-Total` / `X-WP-TotalPages` are exposed.

**An empty first page raises — except for `pre-commandes`.** Neither game
category is ever empty, so an empty one is a broken query or a cold cache and
should fail the site loudly. The pre-order term is different: "no pre-orders
open right now" is an ordinary state for a shop between releases, so treating
it as a failure would alarm every run *and* take the two game listings down
with it. It is logged and skipped instead — at **WARNING**, because an empty
listing is also the only symptom of the term being *renamed*. `PREORDER_SLUG`
does double duty (the listing fetched, and the term `_availability` reads), the
Store API answers an unknown slug with an empty array rather than an error, and
a rename would therefore make every pre-order on the site silently read as
`IN_STOCK` with nothing red on the status board.

### `_fields` gotcha — `images.src` silently empties the list

Same trap as `lecoindesbarons`, reproduced here 2026-08-18:
`_fields=id,images.src` returns 200 and `"images": []` for **every** product. It
looks like a 4× saving and is actually "no thumbnail in any Discord alert,
ever". `images` is therefore requested whole.

### Why the `pre-commandes` listing is fetched at all

Pre-orders are the whole point of this project, and on this shop the
`pre-commandes` term is the *only* pre-order signal (see below). Every one of
the 21 products in it today also carries its own game/type term
(`magic_the_gathering`, `riftbound`, `lorcana`, `pour_tous`), so in principle
the two game listings already cover any Pokémon pre-order. The third request is
insurance against the one failure that is invisible: a Pokémon pre-order filed
under `pre-commandes` **alone** would never be fetched, never alert, and leave
nothing in the log to show for it. One extra request per run is cheap for that.

Products from this listing are **deduplicated** against the game listings in
`fetch()` — a tracked game's pre-order is returned by both — with the game
listings dispatched first. That ordering is defensive rather than load-bearing:
the two copies are identical today, because a pre-order-listing product is
attributed from its own terms, which include the game term that put it in the
game listing. It is kept for the case where the shop grows child terms under a
game, which would leave the game term off the product itself.

**Anything not attributable to Pokémon or One Piece is dropped** — by the
product's own terms, else by its name (`filters.detect_game`). It is not left
to the runner's `KEYWORDS` gate, because that is not the only tracking gate:
`runner.py` keeps a product on `is_target(...) or matched_watchlist(...)`, and
a watchlist rule that omits its game — the shape a bare keyword typed into the
Discord status channel takes — matches on name alone. A rule like `display`
would otherwise start tracking this shop's MTG, Lorcana and Riftbound
pre-orders (e.g. 161245, 130.00 CHF, per-booster 4.33, so not even filtered as
implausible) and route them to the Pokémon channel, which routes everything
that is `not Game.ONE_PIECE`.

The honest limit of the insurance: it covers a stray pre-order whose *name*
carries its game — which is how this shop titles them — but not one filed
under the term alone *and* naming no game.

### Categories: only the terms that matter

The full term list has 88 entries. Two things checked, both 2026-08-18:

- `pokemon` (74) and `one-piece` (953) have **no child terms**, so nothing is
  hiding below them. (WooCommerce's taxonomy query includes children anyway.)
- The cross-game `display` term (1599, 83 products) and `pre-commandes` (182,
  21) contain **zero** Pokémon or One Piece products — `display` is entirely
  Lorcana / MTG / Star Wars Unlimited / Altered / Flesh & Blood / Yu-Gi-Oh /
  Riftbound / Sorcery / Gundam. So the two game terms hold the whole target
  catalogue; there is no third game listing to add.

## Field mapping

| `Product` | Source | Notes |
| --- | --- | --- |
| `id` | `id` | WooCommerce post id, stable. |
| `name` | `name` | HTML-unescaped (`&#8211;`, `&rsquo;`). |
| `url` | `permalink` | Absolute already; passed through `self.absolute`. |
| `price` | `prices.price` + `prices.currency_minor_unit` | Minor units → `"73.90 CHF"`. `0`/empty → `None`. |
| `game` | the listing that returned it (`pre-commandes`: its own terms, else its name; dropped if neither) | |
| `category` | game label + `", ".join(categories[].name)` | e.g. `"Pokémon, Pokémon"`, `"One Piece, Accessoires, One Piece, Rangement"`. |
| `availability` | `is_in_stock` / `is_on_backorder` / the `pre-commandes` term | See below. |
| `image_url` | `images[0].src` | Every product in all three listings has one. |
| `release` | — | Always `None` (below). |
| `language` | — | Always `None` — left to the engine (below). |

### Prices are CHF

`prices.currency_code: "CHF"`, `currency_minor_unit: 2`, and Switzerland writes
the decimal point as `.` (`currency_decimal_separator: "."`,
`currency_thousand_separator: "'"`). So `"7390"` renders as **`"73.90 CHF"`** —
the format `deals.parse_price` documents for CHF (`"120.00 CHF"`), which the
per-booster maths and the watchlist price caps both read (EUR/CHF judged 1:1,
no FX).

`prices.price` is `"0"` for 5 unpurchasable variable products (`is_purchasable:
false`, e.g. 116533 "Pokémon Deck Combat-Ex") — those get `price = None`, which
is what `PRICE_APPEARED` exists for. Variable products with a real price expose
`price_range` (122482: 16.90–17.90); `prices.price` is the **min**, which is the
right figure for an alert.

### The game label in `category`

`Product.category` is prefixed with the listing's game name (`"Pokémon"` /
`"One Piece"`), exactly as on `lecoindesbarons`, because `filters.is_target`
matches `KEYWORDS` (`["one piece", "pokemon"]`) against name + category. It
matters here: **160163 "Coffret premium Méga-Amphinobi"** and **154411
"Méga-Zygarde ex Premium Collection"** name no game at all and carry only the
`pokemon` term (whose *name* is "Pokémon", so the gate does pass on the term
alone — but the label makes that independent of the merchant renaming a term).

Only the **game label** is hardcoded, never a type word — a hardcoded per-listing
*type* is the `displayz` bug (a mystery box typed as a sealed display). The
merchant's own terms follow and carry the type where there is one. The test
asserts the labels contain no word from `deal_alert._TYPE_KEYWORDS`.

### Availability

Checked in this order:

| Signal | → | Evidence |
| --- | --- | --- |
| not `is_in_stock` and not `is_on_backorder` | `OUT_OF_STOCK` | 9 Pokémon / 7 One Piece products today |
| `pre-commandes` term on the product | `PREORDER` | see below |
| `is_on_backorder` | `PREORDER` | generic WooCommerce; not observed here |
| `is_in_stock` | `IN_STOCK` | `stock_availability: {"text": "En stock"}` |

**The `pre-commandes` term is this shop's only pre-order signal, and the
stock flag is checked first on purpose.** Pre-orders here are sold as ordinary
stock: all 21 carry `is_in_stock: true`, `is_on_backorder: false` and
`add_to_cart.text: "Ajouter au panier"` — identical to a stocked product. The
product page's only pre-order marking is its "Pré-Commandes" category link.
So the term is what has to be read.

Testing stock *first* is what keeps a stale or sold-out term honest: 158219
("Lorcana Quête des Illumineurs") sits in `pre-commandes` with
`is_in_stock: false`, and calling that `PREORDER` would advertise as orderable
something nobody can buy — and `NOTIFY_ONLY_ORDERABLE` would stop suppressing
it. `is_on_backorder` is still honoured after the term, so the generic
WooCommerce pre-order shape keeps working if the shop ever switches to it.

A term left behind after release costs one mislabelled embed (`PREORDER`
instead of `IN_STOCK`) on a product that is orderable either way, and emits a
`RELEASED` event when the merchant removes it — which is the right event.

### Release dates and language are not scraped

Both live only in `description`, and only for **board games**: the "Date de
Sortie" / "Langue" table is a publisher template (seen on the MTG pre-order
161245: `Date de Sortie: 02/10/2026`, `Langue: EN`). Of the 32 Pokémon
products, **0** carry either field. Requesting `description` costs +37.8 KB per
Pokémon page (73.6 → 111.4 KB) for nothing, so it is not requested;
`Product.release` stays `None`, as on `lantredepo` and `lecoindesbarons`.

`language` is likewise left `None` so the engine's `filters.is_french`
heuristic runs. It is the right call here: this shop tags imports **in the
title** with the bare code the heuristic already matches — "Pokémon EN :
Coffret Day 26", "One Piece EN – Deck ST 33 – Kuzan" (vs. "One Piece FR –
Deck ST 33 – Kuzan", untagged-means-French). Setting a per-product language
would mean re-deriving what `_LANG_CODE_RE` already gets right.

## Gotchas

- **Swiss shop, Swiss prices.** CHF is judged 1:1 against EUR by the deal rules
  and the watchlist, deliberately (no FX) — see `scraper/deal_alert.py`.
- **The catalogue is broad**: the two game terms include accessories (portfolios,
  sleeves, deck boxes, a 1000-piece Pikachu puzzle, a toploader). They pass the
  `KEYWORDS` gate because they are Pokémon/One Piece products, and are filtered
  no further — the same as every other site. Deal detection only prices items
  with a derivable pack count ≥ 2, so an accessory never reaches the curated
  channels.
- **`type: "variable"`** products (7 across the two games) are the ones whose
  `add_to_cart.text` is "Choix des options"; nothing special is needed, the
  Store API already reports a usable min price and stock flag for them.
- **`extensions`, `tags` and `attributes` are empty** on every product — there
  is no plugin metadata to read.

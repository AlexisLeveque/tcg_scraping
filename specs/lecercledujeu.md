# lecercledujeu.fr — recon spec

Recon date: 2026-08-06.

## Platform

WordPress / **WooCommerce** with the public, unauthenticated **Store API v1**
(`/wp-json/wc/store/v1/products`) fully exposed — same endpoint family as
`sites/lantredepo.py`, `sites/all4play.py`, `sites/pokemoms.py`. **No HTML parsing
needed.**

- Canonical host is **`lecercledujeu.fr`** — `https://www.lecercledujeu.fr/` answers
  `301` to the apex. Use the apex directly so every run skips a redirect.
- Plain `requests` works: no Cloudflare, no WAF, no TLS fingerprinting. HTTP/2 200 on
  the first try with an ordinary UA. **No `impersonate`, no `throttle_group`, no
  `render.py`.**
- Self-hosted WordPress (not Shopify), so it is on its own infrastructure and keeps
  full parallelism.

## Request efficiency

**1 request per run.** The Store API accepts a comma-separated `category` filter, and
both target categories fit in a single `per_page=100` page:

```
https://lecercledujeu.fr/wp-json/wc/store/v1/products?category=pokemon,one-piece&per_page=100&page=1
```

Response headers confirm the whole result set is one page:

```
x-wp-total: 25
x-wp-totalpages: 1
```

`per_page=100` is the Store API's server-enforced cap (`per_page=200` →
`400 rest_invalid_param`), and a short page is the stop signal. Pagination is kept in
the scraper anyway (capped at `MAX_PAGES = 10`) purely as headroom if the catalogue
grows — today it exits after page 1.

**The combined query is safe here.** The `all4play` scraper had to split its request
because two Pokémon accessories carried only a subcategory slug. Verified on this
store: **all 25 products carry their game's literal slug** (`pokemon` or `one-piece`)
on their own `categories` field, so game is read *per product* rather than fixed per
listing.

## Categories

From `/wp-json/wc/store/v1/products/categories?per_page=100` (58 categories):

| id  | slug        | name              | parent | count |
|-----|-------------|-------------------|--------|-------|
| 485 | `pokemon`   | Pokémon           | 463    | 19    |
| 484 | `one-piece` | One Piece (TCG)   | 463    | 6     |

Both sit under `jeux-de-cartes-a-collectionner` (463, "Jeux de cartes à collectionner",
184 products), which also holds Magic, Lorcana, Star Wars Unlimited, Riftbound,
Yu-Gi-Oh, Flesh and Blood, Altered, KeyForge, Naruto, Dragon Ball Super — none of them
targets.

Query by **slug** (`category=pokemon,one-piece`), not by numeric id: the slugs are
stable and readable, and the endpoint accepts them directly.

## Field mapping

Each item in the JSON array maps as:

| `Product` field | Source | Notes |
|---|---|---|
| `id` | `item["id"]` | WooCommerce post id, stable ints (e.g. `1751509`). Stringified. |
| `name` | `item["name"]` | **HTML-escaped** — `&#8211;` for the en dash, `&rsquo;`. Must run through `html.unescape`. |
| `url` | `item["permalink"]` | Already absolute (`https://lecercledujeu.fr/...`). |
| `price` | `item["prices"]["price"]` | **Minor units string** (`"2750"`), with `currency_minor_unit: 2`, `currency_code: "EUR"`. Format as `"27,50 €"`. |
| `image_url` | `item["images"][0]["src"]` | Absolute `wp-content/uploads` URL. May be an empty list. |
| `category` | `", ".join` of every `categories[].name` | Unescaped. Joining keeps **both** the game and the type signal (see gotchas). |
| `game` | per-product, from the `categories[].slug` | `pokemon` → `Game.POKEMON`, `one-piece` → `Game.ONE_PIECE`. |
| `release` | — | Not exposed anywhere in the API. Always `None`. |
| `availability` | see below | |

`prices["price"]` is the **current** price: on-sale items carry the discounted value
with the original in `regular_price` (id `17231`: `price=35960`, `regular_price=44950`
→ `"359,60 €"`). That is the right one to alert on.

## Availability mapping

This store runs a **real WooCommerce pre-order plugin**, so — unlike `lantredepo`,
which has to sniff a `"Précommande – "` name prefix — the pre-order state is an
explicit, structured field: **`add_to_cart.text`**.

Observed across all 184 products of the parent TCG category:

| `add_to_cart.text` | `stock_availability.class` | `is_in_stock` | `is_on_backorder` | n | → |
|---|---|---|---|---|---|
| `Ajouter au panier` | `in-stock` | True | False | 175 | `IN_STOCK` |
| **`Précommandez maintenant`** | `in-stock` | True | False | 5 | **`PREORDER`** |
| `Ajouter au panier` | `available-on-backorder` | True | True | 3 | `IN_STOCK` |

Rules, in order:

1. `add_to_cart.text` contains `précommand` (accent-insensitive) → **`PREORDER`** if
   `is_in_stock`, else **`COMING_SOON`**. Every observed pre-order is `is_in_stock:
   True` and so orderable now — the plugin renders a working buy button, which is what
   `PREORDER` means here, and it correctly reaches the curated deal channels. The
   `COMING_SOON` refinement (mirroring `lantredepo`) guards the case where the plugin
   keeps rendering the button after the allocation is exhausted: reporting `PREORDER`
   there would push an unbuyable product into the curated deal channels.
2. `is_in_stock` → `IN_STOCK`, else `OUT_OF_STOCK`.

Note the pre-order check must come **first**: a pre-order also reports `is_in_stock:
True`, so rule 2 would otherwise swallow it as an ordinary in-stock item.

`stock_availability.text` is presentational and **must not** be pattern-matched: it
varies with the stock count (`"En stock"`, `"Plus que 1 en stock"`, `"Plus que 4 en
stock"`, `"En stock (peut être commandé)"`, and one product with `""`). The `class`
field (`in-stock` / `available-on-backorder`) is the stable half, and
`is_in_stock` / `is_on_backorder` are stabler still — use those.

**Backorder maps to `IN_STOCK`, deliberately.** `"Disponible sur commande"`
(`is_on_backorder: True`) is purchasable right now — the project's rule is "can the
reader act on it", and here they can. It is not `PREORDER`: nothing about it is tied to
an unreleased product, it is an ordinary item the shop will restock on demand.

**`COMING_SOON` was not observed on this site** — every listed item is buyable, and an
unavailable one is absent rather than listed (see the gotcha below), so in practice a
pre-order appears already open. It is kept reachable only as the guard described in
rule 1, not because any live product currently maps to it.

## Gotchas

### 1. Out-of-stock products are hidden from the catalogue entirely

The single most important finding. WooCommerce's *"Hide out of stock items from the
catalog"* setting is on:

- All **25** target products: `is_in_stock: True`.
- All **184** products of the parent TCG category: `is_in_stock: True`.
- A **400-product** store-wide sample (`?per_page=100`, pages 1 and 7): `is_in_stock:
  True`, `stock_availability.class: in-stock` — **zero** exceptions.

So a sold-out product does not flip to `OUT_OF_STOCK` — **it disappears from the API
response.** The `is_in_stock` fallback in the scraper is defensive only; expect never
to see it fire.

**This does need special handling**, because it inverts the runner's reading of a
missing product. `runner.py` saves `{**previous, **snapshots}`: a product absent from a
run keeps its last snapshot, on the assumption that absence is a transient fetch gap
(a dropped page, a cache hiccup) and losing the entry would cost dedup history. On this
site that assumption is backwards — absence *is* the out-of-stock signal.

Carried forward verbatim, the failure is worse than a missing out-of-stock event:

1. Coffret is `IN_STOCK` at `27,50 €`; state records that.
2. It sells out at 14:00 and drops out of the API. `diff` only walks products present
   this run, so nothing fires (fine — an out-of-stock event alerts nobody).
3. It is restocked next day **at the same price**. Its stored snapshot still reads
   `in_stock` / `27,50 €`, so `diff_product` sees no change and emits **nothing** —
   no `NEW`, no `BACK_IN_STOCK`.

The restock is the highest-value alert this project sends, and it would be silent.

The fix is `BaseScraper.absence_means_unavailable` (opt-in, default `False`, so no
other site's behaviour changes): the runner rewrites a carried-over snapshot's
`availability` to `out_of_stock` rather than preserving it, which keeps the dedup
history *and* arms the transition — the return then fires `BACK_IN_STOCK`, or
`PREORDER_OPEN` if it comes back as a pre-order (`diff.py` allows both out of
`OUT_OF_STOCK`).

**The flag's cost, and the obligation it creates:** a silently truncated response would
mark the shortfall sold out, then alert the lot as `BACK_IN_STOCK` on the next run. So
`fetch()` must return the **complete** catalogue or raise — it raises on a non-JSON
body, a non-array body, an empty page 1, and on exhausting the page cap. That is
stricter than `lantredepo` / `all4play`, which treat a non-JSON body as the end of
pagination; that reading is only safe when state doesn't depend on completeness.
Failing loudly is also the better outcome on its own: a site that yields nothing while
*succeeding* stays 🟢 on the status board and never reaches the alarm channel, so it
goes dark indefinitely.

### 2. `name` is HTML-escaped

`&#8211;` (en dash), `&rsquo;`, `&amp;` all appear. Unescape it, or every alert title
is mangled and the deal-detection pack-count regexes read the wrong characters.

### 3. Join *all* category names into `Product.category`

Several products lead with a non-game category — id `59244` is
`['Accessoires', 'Dés', 'Jeux de cartes à collectionner', 'One Piece (TCG)']`, id
`53019` is `['Accessoires', 'Jeux de cartes à collectionner', 'Pokémon',
'Portfolios']`. Taking `categories[0]` would drop the game *and* the type. Joining all
names keeps both signals, which `Product.category`'s two consumers each need.

Note the One Piece category is named **`"One Piece (TCG)"`** — the substring
`"One Piece"` is intact, so the game-keyword fallback still matches.

### 4. `www.` redirects

`https://www.lecercledujeu.fr/` → `301` → `https://lecercledujeu.fr/`. Use the apex in
`base_url` and in the list URL to avoid paying a redirect on every run.

## Sample products (fixture)

Saved fixture: **`fixtures/lecercledujeu_pokemon_one_piece.json`** — the raw
25-element JSON array from the combined query above (2026-08-06), 99 KB.

Breakdown: **19 Pokémon + 6 One Piece = 25**, of which **2 are pre-orders**
(`1751509`, `1751506`).

Test anchors:

- `1751509` — pre-order. `"Pokémon – Coffret Illustration – Premiers partenaires –
  Série 3 (3 boosters + 1 booster promo – FR)"`, `27,50 €` (sale, from `28,50 €`),
  `add_to_cart.text = "Précommandez maintenant"` → `PREORDER`.
- `17231` — on sale. `"Pokémon : Pokémon Trading Card Game Classic EN"`,
  `price=35960` → `"359,60 €"` (`regular_price=44950`) → `IN_STOCK`.
- `59244` — multi-category One Piece accessory,
  `category = "Accessoires, Dés, Jeux de cartes à collectionner, One Piece (TCG)"`.

## Recommended scraper shape

Copy `sites/lantredepo.py` almost verbatim. Differences:

- `LIST_URL` host + `category=pokemon,one-piece`.
- Availability from `add_to_cart.text` (structured) instead of a name prefix.
- `absence_means_unavailable = True`, and therefore a `fetch()` that raises on any
  malformed/empty response instead of quietly ending pagination.

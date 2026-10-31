# lecoindesbarons.com — scraper spec

Recon date: **2026-08-06**. Implemented in `sites/lecoindesbarons.py`,
tests in `tests/test_lecoindesbarons.py`, fixtures
`fixtures/lecoindesbarons_{pokemon,one_piece}.json`.

## Platform

WordPress / **WooCommerce**, fronted by Cloudflare. The public,
unauthenticated **Store API** (`/wp-json/wc/store/v1/products`) serves the whole
catalogue as JSON, so there is no HTML to parse. Same endpoint family as
`lantredepo`, `all4play` and `pokemoms`.

Cloudflare started fingerprinting the TLS handshake on 2026-09-16, after a day of
origin read timeouts. Measured 2026-10-31: the Store API answers 403 to plain
`requests`, 200 to `curl_cffi` with a Chrome fingerprint, and headless Chromium
is still challenged. So **`impersonate = "chrome"` is the rung**, with a 10–15 min
`SITE_MIN_INTERVAL` band so passing the challenge does not mean full cadence on a
shop whose origin was struggling. Not Shopify, so **no `throttle_group`**.

## Request budget — 2 requests/run, one per game

```
https://lecoindesbarons.com/wp-json/wc/store/v1/products
  ?category=cartes-pokemon          # then cartes-onepiece
  &orderby=id&order=asc
  &per_page=100&page=N
  &_fields=id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images
```

| Decision | Why |
| --- | --- |
| One request **per game** | 83 + 28 products, one page each. `category` *does* take a comma-separated OR (both → 111 in 2 requests), but then the game must be read back off each product — which is not always possible. See below. |
| Only the two **top-level** terms | WooCommerce's taxonomy query **includes child terms**, so each covers its game's tree whole (`display-pokemon`, `booster-one-piece`, `case-etb-pokemon…`). A sub-category sweep would be ~30 extra requests for zero extra products. |
| `per_page=100` | Server cap. `per_page=200` → HTTP 400 `rest_invalid_param`. |
| `orderby=id&order=asc` | Pagination safety, not presentation. The default order is date/menu-order, which a merchant edit can shift *between* two page requests — moving a product across the page boundary, so it is fetched twice or not at all. Ids are immutable. |
| `_fields=…` | The untrimmed payload is ~11.5 KB/product. At 288 runs/day that is worth trimming: a full page is **51 KB gzipped** untrimmed vs **26 KB** without `description`. |

### Why per-game rather than one combined request

Reading the game off the product is not reliable here. Two child terms of the
queried categories **name no game at all** — `coffret-dresseur-delite` (4
Pokémon ETBs) and `collection-de-cartes` (6 One Piece items) — so neither the
top-level slugs nor a substring match on the slug can attribute them. Today
every product in those terms also carries its parent slug, but this shop
demonstrably files products under a subcategory *alone*: **id 170781**
("Pokémon – Pack – 1 display ME03 + …") carries only `pack-pokemon`.

A product filed under one of those two terms alone would be fetched every run,
attributed to no game, and dropped — a missed alert with nothing in the log to
show for it. Fetching per game makes the game a property of the **request**, so
it can never be un-derivable. It costs nothing: both listings fit in one page.

(Found by `/code-review`, 2026-08-06. The first implementation used the
combined OR with a substring fallback on category slugs.)

**Pagination stop signal:** a page shorter than `per_page` is the last one
(`MAX_PAGES = 10` is a runaway guard, not an expected limit).
`X-WP-Total` / `X-WP-TotalPages` are exposed if ever needed.

### `_fields` gotcha — `images.src` silently empties the list

Nested field selection is *accepted* (`_fields=…,images.src` returns 200 and
drops the payload to ~1 KB/product) but the Store API returns `"images": []`
for **every** product. It looks like a 4× saving and is actually "no thumbnail
in any Discord alert, ever". `images` is therefore requested whole — it is the
bulk of the 26 KB, and worth it.

### Release dates are not scraped

They live only in `description`, which doubles the payload, and the data is
poor: of 111 products 33 carry a `Date de sortie prévue pour le : …` line, and
those 33 include a month-only value (`Mars 2026`), two rows whose date sits
outside the sentence, and one corrupted by a price (`5 Juin 15,992026`).
`Product.release` stays `None`, as on `lantredepo`.

## Field mapping

| `Product` | Source | Notes |
| --- | --- | --- |
| `id` | `id` | WooCommerce post id, stable. |
| `name` | `name` | HTML-unescaped (`&#8211;`, `&rsquo;`). |
| `url` | `permalink` | Absolute already; passed through `self.absolute`. |
| `price` | `prices.price` + `prices.currency_minor_unit` | Minor units → `"22,99 €"`. `0`/empty → `None`. |
| `game` | the listing that returned it | Never guessed — see above. |
| `category` | game label + `", ".join(categories[].name)` | e.g. `"Pokémon, Display Pokémon, Pokémon"`. See below. |
| `availability` | `is_on_backorder` / `is_in_stock` | See below. |
| `image_url` | `images[0].src` | Every product in the catalogue has one. |
| `language` | parsed from `name` | See below. |
| `release` | — | Always `None` (above). |

### The game label in `category`

`Product.category` is prefixed with the listing's game name (`"Pokémon"` /
`"One Piece"`) before the merchant's own terms. `Product.category` is read by
two consumers that need different halves of it:

- the **keyword gate** (`filters.is_target`) matches `KEYWORDS` against
  name + category, so a product whose taxonomy is only "Collection de cartes"
  and whose title omits the game would never be tracked;
- **deal detection** needs the product *type*, which the merchant's terms
  supply ("Display Pokémon", "Coffret One Piece").

Only the **game label** is hardcoded per listing — never a type word. A
hardcoded per-listing *type* is the `displayz` bug: labelling a whole category
"Display Pokémon" typed a 29,90 € mystery box cross-listed there as a sealed
display. `tests/test_lecoindesbarons.py` asserts the labels contain no word
from `deal_alert._TYPE_KEYWORDS`.

Verified the prefix changes no deal outcome: curated-channel routing is the
same 6 products before and after, with identical per-booster figures.

### Availability

| Signal | → | Evidence |
| --- | --- | --- |
| `is_on_backorder: true` | `PREORDER` | See below |
| else `is_in_stock: true` | `IN_STOCK` | |
| else | `OUT_OF_STOCK` | Never observed — see "hidden" below |

**Backorder means pre-order *on this site*.** This diverges from the generic
WooCommerce reading ("buyable now, ships late" → `IN_STOCK`) and from
`lecercledujeu`, so it was checked directly:

- The theme renders its own **`Précommande <date>` badge** on exactly these
  products (`<p><strong>Précommande </strong>28 Aug</p>`).
- They carry a **negative stock level** (`stocklevel: -500`, `-60`) and
  `stockstatus: onbackorder` in the page's analytics payload.
- Their product page **omits** the `<p class="stock in-stock">En stock</p>`
  line an ordinary product shows (`stock_availability.text` is `""`, class
  `available-on-backorder`).
- **Control:** an in-stock display whose description *does* carry a release
  date (id 174569) shows no badge anywhere on its page — so the badge tracks
  the backorder flag, not the date.

Mapping these to `IN_STOCK` would print "En stock" in Discord for an item the
shop itself sells as a 28 August pre-order.

Note the order in the code: **backorder is tested first**, because a
backordered product *also* reports `is_in_stock: true`.

`add_to_cart.text` — the structured pre-order signal on some WooCommerce shops
— is useless here: `"Ajouter au panier"` for backordered and stocked products
alike (no pre-order plugin). The boolean is the only signal.

### Sold-out products are hidden from the catalogue

WooCommerce's "hide out of stock items" setting is on. Tell: a **100-product
store-wide sample** (all categories, not just ours) returned `is_in_stock: true`
with **zero** exceptions; 29 of those were backorders. A sold-out product
*vanishes* from the API rather than flipping to out-of-stock.

This scraper therefore sets **`absence_means_unavailable`** (added to
`BaseScraper` on 2026-08-06 with `lecercledujeu`, the same situation).

The naive reading — "a vanished product is pruned from state, so its return
fires `NEW`" — is **wrong**, and it is worth spelling out because it is the
tempting one. `runner._run_one` *carries* the snapshot of any previously-seen
product missing from a run, so that a transient fetch gap doesn't lose dedup
history. Here that inverts the meaning: the sell-out becomes invisible **and the
restock is silenced** — the product returns at its old price, diffs equal to its
stale `in_stock` snapshot, and emits nothing at all. That is the single most
valuable alert this project sends, lost silently.

With the flag the runner records a missing product `OUT_OF_STOCK`, which arms
`BACK_IN_STOCK` for its return.

**The flag's price:** a truncated response would mark the shortfall sold out and
alert the lot as `BACK_IN_STOCK` the next run. So `fetch()` **raises** rather
than yielding a partial catalogue — on a non-JSON body (a WAF challenge or a
cached error page), on a non-list JSON body, on an empty *first* page (neither
tree is ever empty), and on hitting the page cap. A later empty page is ordinary
pagination and still just ends the listing.

With one listing per game this cuts both ways: a failed Pokémon request must not
let the 28 One Piece products stand as "the catalogue" and bury the other 83. The
runner materialises `fetch()` with `list()`, so a raise part way through discards
what was already yielded and saves no state; the site fails loudly instead (red
on the status board, alarm channel after `ALARM_MIN_FAILING_HOURS`).

This is deliberately stricter than the sibling `lantredepo` / `all4play`
scrapers, which treat a non-JSON body as the end of pagination — safe only for a
site whose state does not depend on the catalogue being complete.

### Language — the Korean trap

The shop names the language in the title (`… en français`, `… en coréen`) on 89
of 111 products, and sells **14 Korean displays** — sealed 30-booster boxes at
64–129 €, exactly the shape the curated deal channels look for.

`filters.is_french` covers English / Japanese / Chinese and **not Korean**, so
all 14 read as French. Verified: before the fix, every one of them was routed
into the French-only curated deal channel (18 products routed; 6 after).

So `language` is derived per product from the title —
`français|francais → fr`, `anglais → en`, `coréen/coreen → kr`,
`japonais → jp`, `chinois → cn` — the same per-product approach `kairyu` and
`onepiece-cards` use, rather than widening the shared regex in `filters.py`.

A title with **no** language tag leaves `language = None` on purpose, so the
core heuristic still runs: it is what reads
`One Piece CG – Starter Deck – ST14 3D2Y – EN` as an import, and
untagged-means-French is the right default for the other 21.

Distribution: `fr` 64, untagged 22, `kr` 14, `en` 8, `cn` 2, `jp` 1.

### Single cards are dropped

`cartes-a-lunite-pokemon` (159 single cards) is a **child** of `cartes-pokemon`,
so the query pulls it in. It returns 0 products today — every single is sold out,
and sold-out products are hidden — but a restock would put up to 159 individual
cards into one run as `NEW`, and singles are not what this project tracks. They
are dropped per-product on that slug; the Store API has no parameter to exclude
a term server-side.

## Live verification (2026-08-06)

`python run.py --site lecoindesbarons --dry-run` → **111 products, 111 tracked,
0 errors**, 2 requests. Games: 83 Pokémon / 28 One Piece. Availability: 106
`IN_STOCK`, 5 `PREORDER` (all One Piece OP16/OP17). Every product has a price
and an image, and every one passes the keyword gate.

Curated deal channel: 6 products routed, none of them a Korean import.

## Known interaction — accepted, not fixed here

**`Pokémon – Display Mini-Tin – 2026 – ME03 / ME04` (129,99 €) gets a false 🔥.**
`config.DEAL_PACK_DEFAULTS` lists the `display` rule (36 boosters) *before* the
`mini tin` rule (2), and first match wins, so this display **of mini tins**
scores 36 boosters → 3,61 €/booster → flagged a great deal and routed to the
curated channel. Its real content is ~10 tins × 2 boosters ≈ 20, i.e. ~6,50 €.

The fix belongs in `DEAL_PACK_DEFAULTS` (ordering, plus a `mini-tin` hyphen
variant — `normalize` does not fold hyphens, so the `mini tin` rule could never
win here even if it came first), which is **shared config affecting all 50
sites**. The owner reviewed this on 2026-08-06 and chose to leave it: one
product is affected today, and re-scoring every site's tin/display products
deserves its own change rather than riding along with a new site.

It is a live false alert, not a cosmetic one: 🔥 great deal **and** routed to
the curated Pokémon deal channel as a per-product message.

For contrast, the machinery that *does* work: `Display Pokémon : Académie de
combat 2022` (23,99 €) also scores 36 → 0,67 €/booster, falls below
`GREAT_DEAL_MIN`, and is correctly marked implausible — 🔥 withheld and kept out
of the curated channels.

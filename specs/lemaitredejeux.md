# shop.lemaitredejeux.ch — recon spec

Recon date: 2026-08-18. Le Maître de Jeux is a Swiss (Lausanne) **general
board-game shop** whose catalogue happens to include a collectible-card
section. Prices are in **CHF**.

## Platform

WordPress / WooCommerce on Apache (no Cloudflare, no bot manager). The public,
unauthenticated **Store API** answers everything we need, so there is no HTML
to parse:

```
https://shop.lemaitredejeux.ch/wp-json/wc/store/v1/products
```

Plain `requests` gets a 200 — no `impersonate`, no `throttle_group` (not
Shopify, own infrastructure). Same endpoint family as `sites/lecercledujeu.py`,
`sites/lecoindesbarons.py`, `sites/lantredepo.py`, `sites/all4play.py`.

## Request efficiency

**3 requests per run**, each a single page (`X-WP-TotalPages: 1`):

| # | Query | Items (2026-08-18) | Why |
|---|-------|--------------------|-----|
| 1 | `category=jeux-de-cartes` | 58 | the whole collectible-card tree |
| 2 | `search=pokemon` | 11 | catches Pokémon products filed under **no** category |
| 3 | `search=one+piece` | 0 | same, for the other tracked game |

`per_page` caps at 100 (`per_page=200` → HTTP 400 `rest_invalid_param`), and
`orderby=id&order=asc` is set so pagination can never skip/duplicate a product
if the merchant edits one between two page requests. `_fields` trims the
payload — the untrimmed body carries `description` + `short_description` (full
marketing copy); trimmed, the 58-product card listing is ~150 KB.

**Why a category request *and* two searches.** WooCommerce's taxonomy query
includes child terms, so `category=jeux-de-cartes` (id 25, "Jeux de cartes à
collectionner") covers `pokemon`, `disney-lorcana`, `magic-the-gathering`,
`yu-gi-oh`, `flesh-and-blood`, `altered`, `sorcery`, `riftbound`,
`star-wars-unlimited` in one request — including any game category the merchant
adds later (there is **no One Piece category today**). But a category query
cannot see a product the merchant forgot to file: id 21949 ("Pokémon : EV10.5 –
Tripack Flamme Blanche FR") carries `"categories": []` and is invisible to
every category query on the site. The `search` queries are what recover it
(search covers title + excerpt + content, so it also matches a product whose
category is missing *and* whose game is only named in the description).

The three listings overlap by construction (10 of the 11 search hits are
already in the card tree); the scraper dedupes on `id`.

An empty first page is tolerated **only** for `search=one+piece` (the shop
genuinely sells none). The card tree and `search=pokemon` raise instead: the
first holds 58 products, and the second is the only path to the uncategorized
ones, so a search that silently starts answering `[]` would drop exactly what
the request exists to catch while the site still reported green. Verified
2026-08-18 that a wrong category slug returns `200 []` rather than falling back
to the whole catalogue, so that guard really does fire on a broken query.

## Categories

`products/categories` returns 55 terms. The relevant subtree:

```
jeux-de-cartes (25) "Jeux de cartes à collectionner"   58 products
├── pokemon (127) "Pokemon"                            10
├── flesh-and-blood (129)                              19
├── altered (175)                                      11
├── yu-gi-oh (126)                                      8
├── disney-lorcana (159)                                4
├── magic-the-gathering (125)                           3
├── star-wars-unlimited (165) / sorcery (179) /
    riftbound (187)                                      1 each
```

Everything else in the shop is ordinary board games (`jeux-de-societe`, 988),
children's games, chess, RPG books, accessories.

No One Piece anywhere: `search=one+piece` returns 0 and no term names it.

Non-target games are **not** filtered in the scraper — `config.KEYWORDS`
(`["one piece", "pokemon"]`) drops them centrally, and leaving them in means a
watchlist entry for, say, a Lorcana display still works.

## Field mapping

| `Product` | Store API | Notes |
|-----------|-----------|-------|
| `id` | `id` | immutable WordPress post id |
| `name` | `name` | **HTML-escaped** (`&#8211;`, `&rsquo;`, `&amp;`) — unescape |
| `url` | `permalink` | absolute, `https://shop.lemaitredejeux.ch/produit/<slug>/` |
| `price` | `prices.price` | minor units as a string + `currency_minor_unit` → `"49.90 CHF"` |
| `image_url` | `images[0].src` | full-size; `images` must be requested **whole** (see gotchas) |
| `category` | `categories[].name` joined | may be empty (uncategorized products) |
| `game` | — | left to the engine (`filters.detect_game` on name + category) |
| `release` | — | not exposed by the Store API; stays `None` |
| `language` | — | left to `filters.is_french`: the shop tags imports `EN` in the title ("… display EN"), which the shared uppercase-code regex already reads |

`prices.price` is the *current* price (already discounted on a sale item;
`regular_price` holds the original). Currency is `CHF` store-wide, decimal
separator `.`.

## Availability mapping

Sampled the **whole store** (1333 products, 14 requests, 2026-08-18):

| `is_in_stock` | `is_on_backorder` | `stock_availability.class` | count |
|---|---|---|---|
| `True` | `False` | `in-stock` | 1054 |
| `False` | `False` | `out-of-stock` | 279 |

Cart labels: `"Ajouter au panier"` (1052), `"Lire la suite"` (280),
`"Choix des options"` (1, a variable product).

So the shop has exactly **two** states, and:

- **Sold-out products stay in the catalogue** (279 of them), tagged
  `out-of-stock` with the text "Bientôt de retour". So
  `absence_means_unavailable` must stay **off** — absence here really is a
  fetch gap, and the runner's carry-forward is the right reading.
- **There is no pre-order mechanism at all.** No pre-order plugin
  (`search=précommande` → 0 results, nothing in the page markup), no product on
  backorder anywhere in the store, and the cart label never varies beyond the
  stock/no-stock pair. An upcoming product is simply listed out of stock.
  ⇒ no `PREORDER` / `COMING_SOON` state occurs today, and the value the site
  brings the project is `BACK_IN_STOCK` on restock.

Mapping:

```
is_on_backorder  -> PREORDER      # checked FIRST: a backordered item also
                                  # reports is_in_stock True
is_in_stock      -> IN_STOCK
otherwise        -> OUT_OF_STOCK
```

The backorder branch is unused today, so its mapping is a judgement call rather
than an observation, and the sibling scrapers split on it with evidence each way
(`lecercledujeu` → IN_STOCK for its "Disponible sur commande"; `lecoindesbarons`
→ PREORDER for items its theme badges "Précommande <date>"). PREORDER is the
cheaper way to be wrong here: this shop has *no* pre-order mechanism, so if one
ever appears it will most likely be this flag (allowing backorders is the
standard WooCommerce way to open a pre-order). Reading that as IN_STOCK would
print "En stock" on an unshipped item and make `PREORDER_OPEN` unreachable for
the site; reading an ordinary ships-late backorder as PREORDER only mislabels an
alert that fires either way, both states being orderable.

Never match on `stock_availability.text`: it is presentational ("En stock",
"Bientôt de retour", and `""` on at least one product — id 21038).

## Gotchas

### 1. Uncategorized products

Id 21949 has `"categories": []`. A category-scoped query cannot see it; the
`search=` listings are the only way it reaches the scraper. Its
`Product.category` is `""`, so the game is detected from the name alone —
which works because the merchant always writes "Pokémon"/"Pokemon" in the
title.

### 2. `_fields=images.src` silently empties `images`

Nested field selection is accepted (200) but returns `"images": []` for every
product. Request `images` whole. (Same trap as `lecoindesbarons`.)

### 3. `name` is HTML-escaped

`"Pokemon ME 2.5 &#8211; Héros Transcendants &#8211; Mini tin display FR"` —
`html.unescape` it, or every alert (and the deal-detection pack count, which
parses the name) reads the entity.

### 4. Prices are CHF

Format as `"49.90 CHF"`: `scraper/deals.py::parse_price` keys off the literal
`"CHF"` in the string, and `config.GREAT_DEAL_THRESHOLD["CHF"]` (6.4) then
judges the item against the Swiss market instead of the euro one.

### 5. `per_page=200` is rejected

HTTP 400 `rest_invalid_param`; 100 is the cap.

## Sample products (fixture)

`fixtures/lemaitredejeux_jeux_de_cartes.json` (58 items) and
`fixtures/lemaitredejeux_search_pokemon.json` (11 items), both captured
2026-08-18 with the exact production query.

| id | name | price | state |
|----|------|-------|-------|
| 24042 | Pokémon : Collection Premium Méga‑Amphinobi‑ex FR | 49.90 CHF (sale, was 59.90) | in stock |
| 24040 | Pokemon ME 2.5 – Héros Transcendants – Mini tin display FR | 189.90 CHF | in stock |
| 23688 | Pokemon EV10 : Rivalités destinées display FR | 269.90 CHF | out of stock |
| 23690 | Pokemon EV10 : Rivalités destinées display EN | 299.90 CHF | out of stock (import → not French) |
| 21949 | Pokémon : EV10.5 – Tripack Flamme Blanche FR | 22.90 CHF | out of stock, **no category** |

## Recommended scraper shape

`sites/lemaitredejeux.py`, one `BaseScraper` subclass, `name =
"lemaitredejeux"`, `base_url = "https://shop.lemaitredejeux.ch"`. No
`game_hint` (multi-game shop, several games in one listing), no `impersonate`,
no `throttle_group`, no `absence_means_unavailable`. Iterate the three
listings, paginate to a short page, dedupe on `id`, and leave game detection
and keyword filtering to the engine.

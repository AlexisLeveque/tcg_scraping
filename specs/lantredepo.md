# Site spec: lantredepo

- **Base URL:** `https://lantredepo.com` (both `https://lantredepo.com` and
  `https://www.lantredepo.com` return HTTP 200 directly with no redirect — either works,
  apex chosen to match `robots.txt`'s `Sitemap:` line, which also uses the apex host)
- **Listing URL(s):** JSON API — no HTML listing needed.
  `https://lantredepo.com/wp-json/wc/store/v1/products?category=pokemon,one-piece&per_page=100`
- **Rendering:** JSON API — WooCommerce **Store API** (`wp-json/wc/store/v1`), the same
  public, unauthenticated REST layer documented for `all4play`/`pokemoms`/`fuji_store`.
  Plain `requests` gets a clean 200 (`x-powered-by: PHP/8.2.30`, `platform: hostinger`) —
  no Cloudflare/WAF, no TLS-fingerprint concern. No headless browser needed.
- **robots.txt / rate limits:** `https://lantredepo.com/robots.txt` disallows only
  `/wp-admin/`, WooCommerce log/upload paths (`wc-logs`, `woocommerce_transient_files`,
  `woocommerce_uploads`), and `?add-to-cart=` URLs — none of that applies to the Store API
  reads used here (`/wp-json/...` is not disallowed). No documented rate limit; this plan
  is **1 request/run** against the site's own host.
- **Games covered & how distinguished:** WooCommerce product **category slug**, read from
  each product's own `categories[].slug` field (not just the query filter — see Request
  budget for why this is safe here, unlike `all4play`). `pokemon` (term id 138, 7 products)
  and `one-piece` (term id 134, 8 products). A single combined request
  (`category=pokemon,one-piece`) is used; game is derived per-product from its own
  `categories` list rather than set via `game_hint`, since one request covers both games.

## Pagination

Standard WordPress REST pagination: `page=N` (1-indexed), `per_page=100` (the real
server-enforced cap — verified: `per_page=200` returns HTTP 400 `rest_invalid_param`,
*"per_page doit être compris entre 1 (inclus) et 100 (inclus)"*). The combined
Pokémon+One Piece request returns `X-WP-Total: 15`, `X-WP-TotalPages: 1` — one page covers
the whole target catalogue today. Implement the loop generically (`page` starting at 1,
stop when `page > X-WP-TotalPages` from the first response, or a page returns fewer than
`per_page` items) so growth past 100 combined products is handled automatically, but
expect exactly one iteration at recon time.

## Request budget

- **Listings to fetch per run:** **1** — the combined category request
  `?category=pokemon,one-piece&per_page=100`. Verified: returns exactly the union of the
  two per-category requests (15 = 7 Pokémon + 8 One Piece, zero overlap, zero missing
  ids), and — critically, unlike `all4play`'s combined-query rejection — **every one of
  the 15 products' own `categories` field contains the literal `pokemon` or `one-piece`
  slug** (no accessory/subcategory-only product slips through under a generic parent
  category), so game can be read cleanly per-product from `categories[].slug` with no
  fragile substring inference. Confirmed by diffing the combined response's id set against
  the two separate per-category responses (`/tmp/pokemon.json` ids `{3042,3056,4298,4301,
  4373,4498,4501,5071,5083,5084,5085,5086,5358,5361,5362}` minus the One Piece 8 = exactly
  the Pokémon 7, no drift).
- **Max page size used:** `per_page=100` — the server-enforced maximum (verified: 200 is
  rejected with 400 `rest_invalid_param`). Irrelevant at today's volume (15 total) but
  keeps the request future-proof as the catalogue grows.
- **Estimated requests per run:** **1** = 1 page (`X-WP-Total: 15`, `X-WP-TotalPages: 1`)
  for the combined Pokémon+One Piece category request. No discovery request needed — both
  category slugs (`pokemon`, `one-piece`) are stable, found once via
  `GET /wp-json/wc/store/v1/products/categories?per_page=100` (not needed at runtime).
- **Redundant listings dropped:**
  - Two separate per-game requests (`category=pokemon&per_page=100` +
    `category=one-piece&per_page=100`, 2 req/run) were tested first and work, but the
    combined single-category-list request returns the identical union with no data-quality
    gap (see above) — so the combined request is strictly better and is the plan.
  - No separate "Précommande" / new-arrivals listing exists on this site: there is no
    dedicated `precommande` WooCommerce category (checked
    `/wp-json/wc/store/v1/products/categories?per_page=100` — full 8-category list has no
    such term). Open/pending pre-orders are just ordinary Pokémon/One Piece category
    products whose **name** carries a `"Précommande – "` prefix (see Availability mapping),
    so they are already included in the one combined request — nothing to add.
  - A homepage/`nouveautes` HTML scrape was considered and dropped: it would duplicate the
    same 15 products (confirmed the homepage's linked Pokémon/One Piece products are a
    subset of the category listing) for zero additional coverage, at HTML-parsing cost
    instead of a clean JSON field.
- **Dedup note:** not applicable — no URLs are discovered dynamically; the one listing URL
  is a hardcoded constant fetched exactly once per run.

## Product container

Not HTML — the "container" is one JSON object per array element in the response body (a
top-level JSON array of product objects).
- `fixtures/lantredepo_pokemon_one_piece.json` — full combined-category response, 15
  products (7 Pokémon + 8 One Piece), pretty-printed.
- `fixtures/lantredepo.html` — raw HTML of the `/categorie-produit/pokemon/` category page,
  saved to confirm the platform (WooCommerce markers: `woocommerce`, `product_cat-*`,
  `add_to_cart_button`; product names — "Flammes Obsidiennes", "Reshiram" — appear
  server-rendered, confirming this isn't JS-only). **Not used by the scraper** — the JSON
  API above is the actual data source.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, cast to str) | `"5362"` | WooCommerce product id — stable & unique site-wide. |
| name          | `html.unescape(product["name"])` | `"Précommande – One Piece Card Game OP-17 – Display de 24 Boosters (FR)"` | Raw name is HTML-entity-escaped (`&#8211;` → `–`); unescape it. |
| url           | `product["permalink"]` | `"https://lantredepo.com/one-piece-card-game-op-17-display-de-24-boosters-fr/"` | Already absolute — no `self.absolute()` needed, but harmless to apply. Note the permalink **slug does not carry the "précommande" prefix** — only the display `name` does. |
| price         | derived from `product["prices"]` (see below) | `"249,98 €"` | `prices.price` is a minor-unit integer string (e.g. `"24998"`); format as `f"{euros},{cents:02d} €"` using `prices.currency_minor_unit` — same technique as `sites/all4play.py`. Every sampled target-category product has a real, non-zero price (no "coming soon, no price" example observed here — see Availability mapping). |
| release       | — | `None` | No release-date field or free-text pattern found in `short_description`/`description` on the one live pre-order sample (`5362`) or any other target-category product. Leave `None`. |
| availability  | derived (see mapping below) | `COMING_SOON` (id `5362`) | See Availability mapping. |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://lantredepo.com/wp-content/uploads/2026/03/Display_One_Piece_OP_17.webp"` | Plain `wp-content/uploads` URL, already absolute. |
| category      | `product["categories"][0]["name"]` | `"One Piece"` | Every sampled product has exactly one category (either `"Pokémon"` or `"One Piece"`) — no umbrella/generic-name filtering needed, unlike `pokemoms`. |
| game          | derived from `product["categories"][].slug` | `Game.ONE_PIECE` | `"pokemon"` slug → `Game.POKEMON`, `"one-piece"` slug → `Game.ONE_PIECE`. Set explicitly per product rather than via `game_hint`, since the one combined request covers both games. |

## Availability mapping

This store has **no dedicated "Précommande" WooCommerce category or taxonomy** (checked
the full category list — 8 categories, none named/slugged `precommande`). Instead it marks
an announced pre-order purely via a **`"Précommande – "` name prefix**, refined by the
Store API's own stock signal — the same `is_in_stock` boolean documented for
`all4play`/`fuji_store`/`pokemoms`:

- Name starts with `"Précommande"` **and** `is_in_stock == False` → `Availability.COMING_SOON`
  (pre-order **announced, not yet orderable**). Confirmed live example: id `5362`
  "Précommande – One Piece Card Game OP-17 – Display de 24 Boosters (FR)" —
  `is_in_stock: false`, `is_purchasable: true` (still `true`! see note below),
  `stock_availability: {"text": "Rupture de stock", "class": "out-of-stock"}`,
  `add_to_cart.text: "Lire la suite"` (not an add-to-cart button — a "read more" link, i.e.
  not actually orderable from the grid despite `is_purchasable` reading `true`), price
  present and non-zero (`24998` = 249,98 €).
- Name starts with `"Précommande"` **and** `is_in_stock == True` → `Availability.PREORDER`
  (pre-order **open — orderable now**). **No live example exists within the Pokémon/One
  Piece categories at recon time** (the one `Précommande`-prefixed item in-scope, id
  `5362`, is currently pending). Cross-validated the *rule* on a non-target-game product
  from the same store/API: id `5219` "Précommande – Display Riftbound : Vendetta (EN)" —
  `is_in_stock: true`, `stock_availability: {"text": "2 en stock", "class": "in-stock"}`,
  price `11998` non-zero — i.e. the identical name-prefix pattern, with `is_in_stock`
  flipped to `true`, is confirmed live elsewhere on this exact store/theme. This is the
  transition to watch for on `5362` (or any future Pokémon/One Piece pre-order) on later
  runs.
- Name has **no** `"Précommande"` prefix and `is_in_stock == True` → `Availability.IN_STOCK`.
  The majority case, e.g. id `5361` "Coffret Pokémon Méga-Amphinobi (FR)" — `is_in_stock:
  true`, `stock_availability.text: "5 en stock"`, `add_to_cart.text: "Ajouter au panier"`.
- Name has **no** `"Précommande"` prefix and `is_in_stock == False` → `Availability.OUT_OF_STOCK`.
  E.g. id `5083` "Display Pokémon : EV10 Rivalités Destinées (FR)" — `is_in_stock: false`,
  `stock_availability.text: "Rupture de stock"`. Also every One Piece product except `5362`
  in the current catalogue (older/older-set displays and boosters, out of stock, not
  pre-orders).

**Orderability signal (state which field decides it):** `product["is_in_stock"]` (boolean)
is the base signal; the `"Précommande"` name prefix is what distinguishes a pre-order
context from an ordinary release, splitting `is_in_stock`'s two states into
`COMING_SOON`/`PREORDER` (pre-order) vs `OUT_OF_STOCK`/`IN_STOCK` (ordinary). Do **not**
use `is_purchasable` — it reads `true` on both the pending pre-order (`5362`,
"Lire la suite", not actually addable) and every in-stock product; it does not distinguish
orderable from not. The `add_to_cart.text` field (`"Lire la suite"` vs `"Ajouter au
panier"`) is a secondary, corroborating signal for the same `is_in_stock` split — not
needed as a primary rule but useful if `is_in_stock` is ever missing/null.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Confirmed on
> this site exactly as this warning describes: id `5362` already has a real, non-zero price
> (`249,98 €`) while `is_in_stock` is `false` and there is no working add-to-cart button
> (`"Lire la suite"` only). That product is `COMING_SOON`, not `PREORDER` — a price alone
> does not make it orderable. Once this store restocks it (or any future Pokémon/One Piece
> `"Précommande – "` item) with `is_in_stock: true`, it becomes `PREORDER` and the
> `COMING_SOON → PREORDER` transition fires the `PREORDER_OPEN` Discord alert — the whole
> point of tracking this site every 5 minutes.

## Implementation notes / gotchas

- **Not Shopify** — this is WooCommerce (confirmed via `wp-content`/`woocommerce_uploads`
  in `robots.txt`, WooCommerce Store API response shape, and WooCommerce CSS classes in the
  HTML fixture: `product_cat-*`, `add_to_cart_button`, `woocommerce-Price-amount`). Do
  **not** set `throttle_group` or `impersonate` — plain `requests` via `self.get_json()`
  works fine (verified with both `curl` and a plain `requests`-equivalent call from the
  same host, both clean 200s, no WAF/Cloudflare headers).
- **HTML-entity names.** `product["name"]` comes HTML-entity-escaped (`&#8211;` for the
  en-dash, `&#8217;` for the curly apostrophe in "Kami's Island") — unescape with
  Python's `html.unescape()` before using it, same as `all4play`/`pokemoms`.
- **Price is minor-unit cents, not a formatted string.** `prices.price` is `"24998"`
  (i.e. 249.98 €) — divide by `10 ** prices.currency_minor_unit`, do **not** treat it as
  euros directly. `price_html` also exists (pre-formatted HTML with `&nbsp;`/`&euro;`
  entities) but the cleaner path is formatting `prices.price` directly, matching
  `sites/all4play.py`'s existing helper.
- **`categories[0]` is safe here** — unlike `pokemoms`, no product in the target
  categories carries more than one category, and none needs umbrella-name filtering.
  Don't over-engineer a `_pick_category` helper for this site; a plain `categories[0]`
  (guarded for an empty list) is enough. Re-check this assumption if the catalogue grows
  and multi-category products start appearing.
- **Small catalogue, thin pre-order coverage today.** Only 15 Pokémon+One Piece products
  exist site-wide at recon time (2026-07-31), and exactly one carries the `"Précommande"`
  prefix (currently pending, not open). This is a small store; expect a quiet scraper
  until new sets are announced. The combined single-request plan scales automatically if
  the catalogue grows (still under the `per_page=100` cap for a long time).
- **www vs apex:** both hosts return `200` directly with **no redirect** either way (301 or
  otherwise) — no extra round-trip to avoid. Apex (`lantredepo.com`) is used for
  consistency with `robots.txt`'s `Sitemap:` line.

## Suggested skeleton

```python
"""lantredepo scraper — WooCommerce Store API JSON, no HTML scraping.

Single combined-category request covers both target games; game and category
are read per-product from each item's own `categories` field. See specs/lantredepo.md.
"""

from __future__ import annotations

import html
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PAGE_SIZE = 100
MAX_PAGES = 10  # generous headroom; today's catalogue is 1 page

LIST_URL = (
    "https://lantredepo.com/wp-json/wc/store/v1/products"
    "?category=pokemon,one-piece&per_page={page_size}&page={page}"
)

_SLUG_TO_GAME = {"pokemon": Game.POKEMON, "one-piece": Game.ONE_PIECE}


@register
class Lantredepo(BaseScraper):
    name = "lantredepo"
    base_url = "https://lantredepo.com"
    # No throttle_group/impersonate — plain requests, not Shopify, no WAF (see spec).

    def fetch(self) -> Iterable[Product]:
        page = 1
        while page <= MAX_PAGES:
            batch = self.get_json(
                LIST_URL.format(page_size=PAGE_SIZE, page=page)
            )
            if not batch:
                break
            for item in batch:
                product = self._parse_item(item)
                if product is not None:
                    yield product
            if len(batch) < PAGE_SIZE:
                break
            page += 1

    def _parse_item(self, item: dict) -> Product | None:
        categories = item.get("categories") or []
        game = Game.OTHER
        category_name = ""
        for c in categories:
            category_name = category_name or c.get("name", "")
            if c.get("slug") in _SLUG_TO_GAME:
                game = _SLUG_TO_GAME[c["slug"]]
        if game is Game.OTHER:
            return None  # shouldn't happen given the query, but guard anyway

        name = html.unescape(item.get("name", ""))
        prices = item.get("prices") or {}
        price_minor = prices.get("price")
        price = None
        if price_minor is not None:
            minor_unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(price_minor), 10 ** minor_unit)
            price = f"{euros},{cents:02d} €"

        in_stock = bool(item.get("is_in_stock"))
        is_preorder_named = name.strip().lower().startswith("précommande")
        if is_preorder_named:
            availability = Availability.PREORDER if in_stock else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK

        images = item.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=str(item["id"]),
            name=name,
            url=item.get("permalink", ""),
            game=game,
            category=category_name,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "lantredepo" to SITES in config.py
- [ ] Write sites/lantredepo.py per field mapping above
- [ ] Add tests/test_lantredepo.py asserting parse of
      `fixtures/lantredepo_pokemon_one_piece.json` (15 products: 7 Pokémon + 8 One Piece)
- [ ] Verify: `.venv/bin/python run.py --site lantredepo --dry-run`
- [ ] Confirm pre-order states are split: `"Précommande"`-prefixed name + `is_in_stock:
      false` -> COMING_SOON, `"Précommande"`-prefixed name + `is_in_stock: true` ->
      PREORDER (so the COMING_SOON -> PREORDER flip on id `5362`, or any future
      Précommande-prefixed Pokémon/One Piece item, fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget: **1 request**
      (`category=pokemon,one-piece&per_page=100`), no separate per-game requests, no
      redundant HTML/homepage fetch

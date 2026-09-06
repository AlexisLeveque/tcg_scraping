# Site spec: minotaurejeux

- **Base URL:** https://minotaurejeux.ch
- **Listing URL(s) (JSON API, not HTML):**
  - `https://minotaurejeux.ch/wp-json/wc/store/v1/products?category=pokemon&orderby=id&order=asc&per_page=100&page=1&_fields=<FIELDS>`
  - `https://minotaurejeux.ch/wp-json/wc/store/v1/products?category=one-piece&orderby=id&order=asc&per_page=100&page=1&_fields=<FIELDS>`
- **Rendering:** JSON API — WooCommerce **Store API** (`/wp-json/wc/store/v1/products`). No HTML parsing needed at all.
- **Platform:** WordPress + WooCommerce (confirmed via `<meta name="generator" content="Advanced Coupons for WooCommerce…">` and the `woocommerce` class markers on the homepage). **Not Shopify** — no `throttle_group`/`impersonate` needed.
- **robots.txt / rate limits:** `User-agent: *` / `Crawl-delay: 10`, no `Disallow` lines at all (verified — the whole site, including `/wp-json/`, is crawlable). No Cloudflare: server header is plain `Apache`, and a vanilla `requests.get()` (no browser TLS fingerprint) returned 200 in the project venv — confirmed with `.venv/bin/python`, not just curl. Only 2 requests/run are needed (see Request budget), so the 10s crawl-delay advisory is easily respected even without extra sleeps.
- **Games covered & how distinguished:** the shop has two **leaf** WooCommerce product categories directly under "Jeux de cartes à collectionner" (`jeux-de-cartes`, id 19): `pokemon` (id 319, 17 products) and `one-piece` (id 429, 7 products). Neither has any child category (checked the full `/wp-json/wc/store/v1/products/categories?per_page=100` listing for `parent == 319` / `parent == 429` — none), so `category=pokemon` / `category=one-piece` each already cover their whole game tree with **one request apiece**. The game is therefore a property of *which request returned the item* (pass it in explicitly), exactly like `sites/lecoindesbarons.py` — never inferred from the product's own category list, which is occasionally sloppy (see gotchas).

## Pagination
Store API pagination is `per_page` (server-enforced max is **100** — `per_page=200` is rejected with HTTP 400 `rest_invalid_param`) and `page`. Stop when a page returns fewer than `per_page` items (or the response is empty). In practice **both game listings fit on page 1**: Pokémon has 17 products, One Piece has 7 — verified via the `X-WP-Total`/`X-WP-TotalPages` response headers (`x-wp-total: 17` / `x-wp-totalpages: 17` for `per_page=1`, i.e. 17 total items). `scraper/woocommerce.py`'s `iter_products()` already implements this loop (page-size cap, non-JSON guard, non-array guard, empty-first-page guard) — use it rather than re-deriving.

`orderby=id&order=asc` should be included on the URL template even though today's catalogue is one page each: it makes pagination stable if the catalogue grows past 100 items (default ordering is by date/menu-order, which a merchant edit could shift a product across a page boundary between two requests — ids are immutable).

## Request budget
- **Listings to fetch per run:** 2 — one Store API request for `category=pokemon`, one for `category=one-piece`. This is the whole covering set: each category is a leaf term (no children to miss), and both games are 100% covered by their own category.
- **Max page size used:** `per_page=100`, the server's real cap (confirmed: `per_page=200` → HTTP 400). Both listings fit in that one page (17 and 7 items), so no second page is ever fetched today.
- **Estimated requests per run:** **2** (1 listing × 1 page, for each of 2 games). No discovery request is needed — the two category slugs are fixed and known (`pokemon`, `one-piece`), so nothing has to be scraped from a nav page first.
- **Redundant listings dropped:** a combined `category=pokemon,one-piece` OR-query was tested and does work (Store API accepts a comma-separated list) — it would return the same union in one request instead of two. It is **not** recommended, for the same reason `lecoindesbarons` rejects it: the game would then have to be read back off each product's own `categories` list, and at least one Pokémon product in this catalogue (`id 22981`, "Coffret Dresseur d'Élite ME03") is filed under `jeux-de-role` + `pokemon` rather than a clean tree — harmless here since `pokemon` is still present, but the general failure mode (a product filed under a *type* subcategory alone, with no game term) is exactly what bit `lecoindesbarons`. Fetching one category per game makes the game a property of the request, never a guess. The cost of NOT combining is nil: 2 requests instead of 1, both trivially small.
- **Dedup note:** not applicable — no URLs are dynamically discovered from a nav/HTML page here; the two category slugs are hardcoded constants in the scraper (`pokemon`, `one-piece`), verified stable and leaf-level above.

## Product container
No HTML container — the Store API returns a **JSON array** of product objects, one per product. 17 objects in `fixtures/minotaurejeux_pokemon.json`, 7 in `fixtures/minotaurejeux_onepiece.json` (both saved with `page=1&per_page=100`, so each fixture is the **complete** current catalogue for its game).

Recommended `_fields` (trims the ~11 KB/product untrimmed payload — mainly `description`/`short_description`, which carry no usable release date on this shop, see gotchas):
```
_fields=id,name,permalink,prices,is_in_stock,is_on_backorder,is_purchasable,categories,images,add_to_cart
```
(`images` must be requested **whole**, not `images.src` — the nested form is silently accepted and returns `"images": []` for every product, per the standing WooCommerce quirk documented in `scraper/woocommerce.py`.)

## Field mapping
| Product field | JSON path | Sample value | Notes |
|---------------|-----------|--------------|-------|
| id            | `id`      | `22054`      | Numeric WordPress post id — already stable & unique, no regex needed. `str(item["id"])`. |
| name          | `name`    | `"Pokémon: Nessecaire du Dresseur 2025"` | HTML-unescape (`&#8211;`, `&rsquo;` appear routinely — `scraper.woocommerce.parse_common_fields` already does this). |
| url           | `permalink` | `"https://minotaurejeux.ch/produit/pokemon-nessecaire-du-dresseur-2025/"` | Already absolute; still safe to run through `self.absolute()`. |
| price         | `prices.price` (minor units) + `prices.currency_code` | `"4490"` / `"CHF"` → `"44.90 CHF"` | Use `scraper.woocommerce.format_price(item["prices"], default_currency="CHF")` — **pass `default_currency="CHF"`**, this is a Swiss shop, not `"EUR"`. No-price wording: `prices.price == "0"` (see availability). |
| release       | — (none available) | `None` | No release-date field anywhere in the Store API payload, and `description`/`short_description` (fetched separately, not in the trimmed listing) carry no explicit release date either — spot-checked product 22054's full description, which is AI-generated marketing copy with no date. Leave `release=None`, same as `lecoindesbarons`/`lantredepo`. |
| availability  | derived from `is_purchasable` / `is_on_backorder` / `is_in_stock` | `PREORDER` | See mapping below — **check `is_purchasable` first**, then `is_on_backorder`, then `is_in_stock`. |
| image_url     | `images[0].src` | `"https://i0.wp.com/minotaurejeux.ch/wp-content/uploads/2025/12/pokemon-kit-de-construction-du-dresseur-premium.jpg?fit=1024%2C1024&ssl=1"` | Jetpack/`i0.wp.com`-proxied original upload; already absolute. `images` can be `[]` — guard with `images[0] if images else None`. |
| category      | `", ".join(c.name for c in categories)`, **with the game label prepended** | `"Pokémon, Jeux de cartes à collectionner, Pokémon"` style | Prepend the game label (`"Pokémon"` / `"One Piece"`) the same way `lecoindesbarons` does — it is what survives into the keyword gate if a listing's own category names happen to omit the game term (see gotchas: product 22981 is filed under `jeux-de-role` + `pokemon`, so the raw category text alone still contains "pokemon" here, but do not rely on that in general). |

## Availability mapping
This shop **hides out-of-stock products from the catalogue entirely** (WooCommerce "hide out of stock items" setting) — see gotchas for the evidence — so there is no live wording for a plain "out of stock, still listed" state to sample. What *is* directly observed on the live catalogue (site-wide sweep of ~2,100 of ~2,110 total products, not limited to Pokémon/One Piece, since the mechanism is generic WooCommerce/theme behaviour and not category-specific code):

- `is_purchasable == false` (regardless of `is_on_backorder`) → **`Availability.COMING_SOON`** — pre-order pending / announced but not actually orderable yet. Live example: product id `17068` ("Fairy Tile") carries the pre-order stock badge text `"Disponible sur commande"` and `is_on_backorder: true`, **but** `is_purchasable: false`, `prices.price: "0"`, and `add_to_cart.text` is `"Lire la suite"` ("Read more" — a link to the product page, not an add-to-cart button) instead of the normal `"Ajouter au panier"`. This is the tell that the badge/backorder flag alone is **not** enough — a shop can show "sur commande" wording on something you genuinely cannot buy yet.
- `is_purchasable == true` **and** `is_on_backorder == true` → **`Availability.PREORDER`** — pre-order open, orderable now. Live examples (site-wide, e.g. ids `21746`, `18130`, `953`, and 139 more found in one sweep): `stock_availability.text == "Disponible sur commande"`, `is_in_stock: true`, `is_on_backorder: true`, `is_purchasable: true`, a real positive price, and `add_to_cart.text == "Ajouter au panier"` (a working add-to-cart button). No Pokémon/One Piece item is in this state today (the current 17+7 are all plain in-stock), but the mechanism is store-wide WooCommerce/theme behaviour, not per-category code, so it will apply to a future TCG pre-order the same way.
- `is_purchasable == true` **and** `is_on_backorder == false` **and** `is_in_stock == true` → **`Availability.IN_STOCK`**. All 24 current Pokémon/One Piece products are in this state (verified in both fixtures).
- Product **missing** from a run that previously saw it → **`Availability.OUT_OF_STOCK`**, via `absence_means_unavailable = True` (see below) — this shop does not keep a sold-out product in the listing with `is_in_stock: false`; it disappears instead. A store-wide sweep across ~2,100 products (categories `jeux-de-societe`, `peinture`, `warhammer-40-000`, `the-old-world`, `soldes`, and more) found **zero** products with `is_in_stock: false`, and the site's four `product-sitemap*.xml` files list **3,264** product URLs total against only **2,110** items the Store API's own `X-WP-Total` reports store-wide — a ~1,150-product gap consistent with sold-out products being excluded from the API catalogue rather than flipped to an out-of-stock state.

**Orderability signal (state which field decides it):** `is_purchasable` is the deciding boolean — **not** `is_on_backorder` and **not** the stock-status text. A product can carry the "sur commande" wording/flag and still be `is_purchasable: false` (the pending state); only `is_purchasable: true` together with `is_on_backorder: true` is the open, buy-now pre-order. Corroborating signal: `add_to_cart.text` is `"Ajouter au panier"` when orderable and `"Lire la suite"` when not — useful as a sanity check but `is_purchasable` alone is sufficient and simpler.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Do not map `is_on_backorder == true` straight to `PREORDER` without also checking `is_purchasable` — product 17068 on this exact shop proves the two can disagree (backorder flag true, purchasable false), and collapsing them would mean the `COMING_SOON → PREORDER` transition (and the `PREORDER_OPEN` alert) never fires when it actually opens.

## `absence_means_unavailable`
**Set `absence_means_unavailable = True`** on this scraper. Evidence: (a) zero `is_in_stock: false` products found in a ~2,100-product sweep across many categories, and (b) the product-sitemap URL count (3,264) substantially exceeds the Store API's total item count (2,110) — the gap is products WooCommerce has hidden from the catalogue because they are out of stock and not backordered. Since a sold-out product simply vanishes from `category=pokemon`/`category=one-piece` rather than reappearing with `is_in_stock: false`, a product missing from a run must be read as sold out, not carried forward unchanged — otherwise a sell-out is invisible and the eventual restock is silenced (it would return at its old price/availability and diff as unchanged). This requires `fetch()` to raise rather than yield a partial catalogue on any fetch problem (both listings must succeed in full) — follow the `lecoindesbarons` pattern: `iter_products(..., strict=True, allow_empty=False)` per game listing.

## Implementation notes / gotchas
- **Not Shopify, not behind Cloudflare.** Plain Apache, no TLS-fingerprint block: a vanilla `.venv/bin/python -c "import requests; requests.get(...)"` returned 200 directly (not just curl), so no `impersonate` is needed and no `throttle_group` applies.
- **Prices are Swiss francs.** `prices.currency_code == "CHF"` on every sampled product. Call `scraper.woocommerce.format_price(item["prices"], default_currency="CHF")` — do **not** leave the default `"EUR"`, or a partial/edge-case `prices` block could mislabel a CHF price as EUR (this matters for `scraper.deals.parse_price`, which reads the currency back off the formatted string to pick the right great-deal threshold).
- **Category text is occasionally sloppy.** Product id `22981` ("Pokémon: Coffret Dresseur d'Élite ME03 Méga-Évolution Équilibre Parfait") is filed under `jeux-de-role` (role-playing games!) + `pokemon`, not under `jeux-de-cartes` + `pokemon` like its siblings. Harmless for this scraper (we fetch by category and set `game` from the request, we don't infer it from this list), but do not assume `jeux-de-cartes` is always present.
- **Coverage is measured, not inferred from the taxonomy** (2026-09-06). Because the two category listings are the *whole* of what this scraper sees, a product that ever loses its game term is invisible — and with `absence_means_unavailable` a *tracked* one that loses it is reported sold out rather than merely missed. Since id 22981 proves the shop is not disciplined about its terms, the claim was checked against a name-based sweep of the catalogue rather than left as a taxonomy argument: `?search=pokemon` returns `X-WP-Total=17` and `?search=one+piece` returns `X-WP-Total=7`, and **every returned id is already in the corresponding category listing — zero products outside the two categories**. If this is ever re-verified and the search totals exceed the category totals, the difference is exactly the products the scraper is blind to, and the fix is to add a listing rather than to widen the parse.
- **`_fields` trimming works, but only with the underscore-prefixed param** (`_fields=...`, the Store API's actual parameter name — a plain `fields=...` is silently ignored and returns the full untrimmed object). Verified: `_fields=id,name,...` returned exactly the requested keys plus `_links`.
- **`images` must stay whole.** `_fields=...,images.src,...` is accepted by the API but returns `"images": []` for every product (documented WooCommerce Store API quirk, already called out in `scraper/woocommerce.py`'s module docstring) — request the full `images` field and read `images[0].src` yourself.
- **No release date is available anywhere** in this API (checked a full `description` fetch on one product — AI-generated marketing copy, no explicit release date sentence like other WooCommerce shops sometimes have). Leave `release=None` always; don't fetch `description`/`short_description` in the listing request (would roughly double payload size for a field this site never populates usefully).
- **`robots.txt` crawl-delay (10s) vs. the project's default 1s per-host throttle**: with only 2 requests per run, actual per-run load is trivial regardless, but worth knowing this isn't a site with an explicit `Disallow`/anti-bot posture — it's a small shop being polite by default.
- **Only 24 Pokémon/One Piece products exist on this shop today** (17 + 7) — a genuinely small catalogue among a much bigger general hobby-game store (~2,110 products site-wide, mostly Warhammer/board games). Coverage is still complete and correct; there is just very little to alert on until this shop lists more TCG pre-orders.

## Suggested skeleton
```python
"""minotaurejeux scraper — WooCommerce Store API JSON, no HTML scraping.

Modelled closely on sites/lecoindesbarons.py: one Store API request per game
category (both are leaf categories, no children to miss), games attributed
from the request rather than the product's own (occasionally sloppy)
category list, and absence_means_unavailable because sold-out products are
hidden from the catalogue rather than flipped to is_in_stock=False.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, format_price, iter_products, parse_common_fields

LIST_URL = (
    "https://minotaurejeux.ch/wp-json/wc/store/v1/products"
    "?category={slug}"
    "&orderby=id&order=asc"
    f"&per_page={{page_size}}&page={{page}}&_fields={FIELDS}"
)

LISTINGS: tuple[tuple[str, Game, str], ...] = (
    ("pokemon", Game.POKEMON, "Pokémon"),
    ("one-piece", Game.ONE_PIECE, "One Piece"),
)


@register
class MinotaureJeux(BaseScraper):
    name = "minotaurejeux"
    base_url = "https://minotaurejeux.ch"
    absence_means_unavailable = True  # sold-out products vanish, they don't flip

    def fetch(self) -> Iterable[Product]:
        for slug, game, label in LISTINGS:
            yield from self._fetch_listing(slug, game, label)

    def _fetch_listing(self, slug, game, label):
        for item in iter_products(
            self, LIST_URL, params={"slug": slug},
            strict=True, allow_empty=False, what=slug,
        ):
            product = self._parse_item(item, game, label)
            if product is not None:
                yield product

    def _parse_item(self, item, game, label):
        fields = parse_common_fields(item, self, default_currency="CHF")
        if fields is None:
            return None

        if not item.get("is_purchasable"):
            availability = Availability.COMING_SOON
        elif item.get("is_on_backorder"):
            availability = Availability.PREORDER
        elif item.get("is_in_stock"):
            availability = Availability.IN_STOCK
        else:
            availability = Availability.OUT_OF_STOCK

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            category=", ".join(filter(None, [label, fields.category])),
            price=fields.price,
            release=None,
            availability=availability,
            image_url=fields.image_url,
        )
```
Note: `scraper.woocommerce.parse_common_fields(item, scraper, *, default_currency=...)` **does** accept and forward `default_currency` to `format_price` (confirmed by reading `scraper/woocommerce.py`) — the call above, `parse_common_fields(item, self, default_currency="CHF")`, is correct as written. Just don't drop the keyword argument, since the module's own default is `"EUR"`.

## Ready-to-go checklist for the implementation agent
- [ ] Add "minotaurejeux" to `SITES` in `config.py`
- [ ] Write `sites/minotaurejeux.py` per field mapping above — call `parse_common_fields(item, self, default_currency="CHF")` (not the module's `"EUR"` default), since every price on this shop is in Swiss francs
- [ ] Set `absence_means_unavailable = True` and make `fetch()` raise (not yield partial) on any listing failure — use `iter_products(..., strict=True, allow_empty=False)`
- [ ] Add `tests/test_minotaurejeux.py` asserting parse of `fixtures/minotaurejeux_pokemon.json` (17 products) and `fixtures/minotaurejeux_onepiece.json` (7 products) — read with `json.loads(Path(...).read_text(encoding="utf-8"))`, no BeautifulSoup needed (this is JSON, not HTML)
- [ ] Verify: `.venv/bin/python run.py --site minotaurejeux --dry-run` — expect 24 tracked products, all `IN_STOCK`, all priced in CHF (e.g. `"44.90 CHF"`)
- [ ] Confirm pre-order states are split: `is_purchasable=false` -> COMING_SOON, `is_purchasable=true and is_on_backorder=true` -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN) — no live Pokémon/One Piece example exists today, but the site-wide mechanism (see availability mapping) is directly observed and will apply the same way to a future TCG pre-order here
- [ ] Confirm the per-run request count matches the Request budget: exactly 2 requests/run (one per game category, each fitting in a single `per_page=100` page today)

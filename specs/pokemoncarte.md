# Site spec: pokemoncarte (REBUILD, 2026-12-18)

The theme was replaced (PrestaShop 1.6 "footwear" -> PrestaShop 1.7-style). The old
`div.ajax_block_product` / `?n=60&orderby=quantity&orderway=desc` design is dead
(`n`, `orderby`, `orderway`, `p` are all ignored now). Everything below was measured live on 2026-12-18.

- **Base URL:** https://www.pokemoncarte.com
- **Listing URL(s):** the same four category grids as before (ids unchanged), now fetched as JSON:
  - `/34-booster-pokemon` (453 products total)
  - `/14-coffret-pokemon` (317)
  - `/13-pokebox-pokemon` (125)
  - `/15-starter-pokemon` (109)
  Query: `?resultsPerPage=60&order=product.quantity.desc`, headers `Accept: application/json` + `X-Requested-With: XMLHttpRequest`.
- **Rendering:** server-rendered HTML, and the same URL returns a **JSON listing** (PrestaShop 1.7 "ajax" listing) with those headers. JSON route recommended (HTTP 200, `Content-Type: application/json`, ~520-560 KB per 60-product page; the HTML page is ~490 KB so JSON costs nothing extra and is more robust). Plain `requests` with browser UA worked on every request (rung 1; no Cloudflare/challenge, no `impersonate` needed).
- **robots.txt / rate limits:** standard PrestaShop auto-generated robots.txt (200), no `Crawl-delay` line (grep'd), disallows only cart/account/search-type paths. ~25 requests during recon, spaced 3-4 s, no throttling seen. Earlier (2026-10-04) the site once answered nginx 502; treat HTTP errors as failures.
- **Games covered & how distinguished:** Pokemon only (no One Piece on this shop). Titles often lack the word "Pokémon" -> `game_hint = Game.POKEMON` stays.

## Pagination
- `resultsPerPage` accepts **12, 24, 60** (the `products-per-page` dropdown offers exactly those). 60 verified: 60 products returned. Use 60 (modest; do NOT try larger values, other shops 403 on huge ones).
- Page param: `&page=N` (JSON `pagination.pages` lists the urls; `pagination.pages_count`, `total_items`, `current_page`, `items_shown_from/to`). Default page size without the param is 16.
- **Hidden-but-working stock sort:** `order=product.quantity.desc`. It is NOT in the sort dropdown (`sort_orders` offers sales, position, name, price, reference, date_add only, and the JSON reports `sort_selected: false` for it), yet PrestaShop applies it. Evidence (add_to_cart present = X): `/34...order=product.quantity.desc` -> `XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX.....................` (39 X then only sold-out). Cross-check: a full 8-page scan of /34 sorted by `date_add.desc` found exactly 39 orderable products, the same 39. By contrast `date_add.desc` scatters orderable items over pages 1-3 (in-stock restocks of old products), and `sales.desc` scatters them everywhere. So the quantity sort is the only cheap window. Hidden sorts are fragile: the implementation must verify it (below).
- **Stop condition:** sorted orderable-first, stop when the last product of a page is not orderable; follow `pagination.pages` next (`type == "next"`) only while the last product is orderable. Today every grid fits on page 1.

## Request budget
- **Listings to fetch per run:** 4 category grids (34, 14, 13, 15), page 1 each, `resultsPerPage=60&order=product.quantity.desc`.
- **Max page size used:** 60 (dropdown cap; `?resultsPerPage=60` returns 60).
- **Orderable counts on page 1 today:** /34 = 39, /14 = 27, /13 = 5, /15 = 14 (all < 60, so one page each). Union after dedup by id = **76** orderable products (/14 adds 20 not in /34, /13 adds 3, /15 adds 14), so all four grids earn their request.
- **Estimated requests per run:** 4 (+1 per grid only if >= 60 orderable items in it; each extra page is guarded by the stop rule). ~2 MB downloaded per run.
- **Redundant listings dropped:** `/nouveaux-produits` (mixes singles; 492 KB for 16 default), `/12-*` singles, `/24` portfolios, `/16` figurines; per-set categories (e.g. `/mega-evolution-30e-anniversaire`) are subsets of these four. Could drop /13 (only 3 unique) to save a request, but pokeboxes are a hot product line; keep it.
- **Dedup note:** URLs are static; dedup products by id across the 4 grids in `fetch()` (grids overlap heavily). Visit most specific grid first (13, 15, 14, 34) if `category` names the type.

## Product container
JSON: `response["products"]` (list, <= 60). Companion HTML in `response["rendered_products"]` holds `article.product-miniature.js-product-miniature[data-id-product]` tiles (title `h3.product-title a`, price `span.price`, flags `ul.product-flags li.out_of_stock`, `button.add-cart` + class `disabled`). The JSON is enough; the HTML is only a cross-check. HTML fallback (no headers): same URL gives the full page, 16 tiles by default, 60 with `resultsPerPage=60`; note the page has 4 extra sidebar/slider `product-miniature` tiles (64 total on a 60 page) so select inside `#js-product-list` / use JSON.
Fixture: `fixtures/pokemoncarte.json` (JSON route; trimmed live response of `/34-booster-pokemon?resultsPerPage=60&order=product.quantity.desc`, 42 products: 39 orderable then 3 sold out, plus matching `rendered_products` tiles, `pagination`). **The old `fixtures/pokemoncarte.html` is the dead PS1.6 theme; delete it** (and rewrite `tests/test_pokemoncarte.py`).

## Field mapping (per entry of `products`)
| Product field | Rule | Sample value | Notes |
|---|---|---|---|
| id | `str(p["id_product"])` (equivalently regex `/(\d+)-[^/]*\.html$` on `link`) | "11483" | same PrestaShop ids as the old theme -> state/history stay valid |
| name | `p["name"]` | "Booster sous blister Pokémon - Méga-Évolution – Nuit Noire - FR" | not truncated in JSON (unlike the old grid) |
| url | `p["link"]` | "https://www.pokemoncarte.com/booster-pokemon/11483-1-booster-sous-blister-...-0196214142909.html" | already absolute. **Do NOT use `p["url"]`: it is the add-to-cart URL** (`/panier?add=1&id_product=...&token=...`) |
| price | `p["price"]` (string with NBSP) / `p["price_amount"]` float | "8,60 €" (8.6) | use the string with `\xa0` normalised to space; `regular_price` / `has_discount` for promos. Sold-out items still carry a price |
| release | none | None | no date field in the grid (descriptions sometimes say "Sortie prévue le 27/11" as free text; do not parse) |
| availability | derived, see below | IN_STOCK | |
| image_url | `p["cover"]["bySize"]["home_default"]["url"]` | "https://www.pokemoncarte.com/13814-home_default/1-booster-...jpg" | |
| category | `p["category_name"]` is "Booster Pokémon" for /34; or set per grid ("Pokémon Pokébox", etc. as the old scraper did) | | must contain the game word "Pokémon" (CLAUDE.md category guardrail); keep the old scraper's `f"Pokémon {type_word}"` scheme |

## Availability mapping
- `p["add_to_cart_url"]` is a non-empty string -> Availability.IN_STOCK
- `p["add_to_cart_url"]` is `null` (tile shows flag "Rupture de stock", `button.add-cart.disabled`) -> Availability.OUT_OF_STOCK
- **Pre-orders:** none exist. Evidence: grep of `précommande|pre-order` over all ~2.6 MB of JSON from the four grids = 0 hits; no product has `allow_oosp`/backorder behaviour (add_to_cart_url null <=> out_of_stock flag <=> disabled button, **0 mismatches over 240 tiles** in /34, /14, /13, /15); product 11685's page has `schema.org/OutOfStock` and the "Sortie prévue le 27/11" text is only free-text description of a release that already happened (11685 is currently sold out). `COMING_SOON`/`PREORDER` are unreachable today. If a "précommande" wording appears in `name`/`description_short` of an orderable product, map to PREORDER (defensive only; do not map pending). Note in-stock product descriptions may say "REASSORT PREVU FIN OCTOBRE" (id 11663, sold out): ignore.
- JSON `quantity`, `availability`, `availability_message` keys are **absent** (null) on listing products; do not read them. The product-page `schema.org` availability is not needed.

**Orderability signal (state which field decides it):** `add_to_cart_url != null` (JSON) == `button.add-cart` without class `disabled` == absent `li.out_of_stock` flag.

> Reserve `PREORDER` for pre-orders you can order now; none exist at recon time.

## absence_means_unavailable: keep it, with the window guards
Design is the old one re-based on `order=product.quantity.desc`: orderable items are first, the ~1,000-item sold-out archive is never read, so a product that sold out may drop off the window and only absence reveals it -> keep `absence_means_unavailable = True`. Guards required (any doubt raises, never yields fewer):
1. Parse `pagination.total_items`; raise if the JSON lacks `products`/`pagination` (HTML/502/challenge page) or `products` is empty.
2. Sort check: an orderable product after a sold-out one on the same page means the hidden sort was dropped -> raise. Also raise if page 1 of a grid has **zero** orderable items while the grid has previously had some (the empty-catalogue guard also covers the all-zero case). (Today: 39/27/5/14.)
3. Keep paging while the last product of the page is orderable; cap at e.g. 4 pages and raise if the cap is hit with orderable products still coming.
4. Optional sanity: `pagination.total_items` should be >= 100 per grid (/13 = 125 is the smallest; a sudden tiny count = wrong response).
5. A product whose `link` has no parsable id: skip (non-fatal).

## Implementation notes / gotchas
- Send the JSON headers; check `Content-Type`/`json()` and raise on non-JSON. `self.get(url, headers={...})` — check `BaseScraper.get` signature for header support; otherwise fall back to the HTML tiles (the same selectors listed above, `article.product-miniature[data-id-product]`, `a.product-thumbnail`/`h3.product-title a` href, `span.price`, `button.add-cart` class `disabled`) — works with plain GET and `resultsPerPage=60&order=product.quantity.desc` too (HTML ignores nothing here: same params).
- Prices contain NBSP; `deals.parse_price` should be fed a normalised string.
- Non-TCG items sit on these shelves (builders, board games, stationery); let the core filter decide, no plugin keyword gate. Singles live only under `/12-*` (never fetched). Imports: none (titles untagged = FR, the language default is right).
- `p["url"]` is the cart link (trap); `p["link"]` / `canonical_url` is the product page.
- Hidden sort risk: PrestaShop may later whitelist sorts; guard 2 turns that into a loud failure instead of a silent gap. Fallback if it breaks: `date_add.desc` pages 1-3 (orderable restocks reached page 3 on 2026-12-18; would need ~8 req/run and is not guaranteed), so alarm and re-recon rather than silently switching.

## Suggested skeleton
```python
@register
class PokemonCarte(BaseScraper):
    name = "pokemoncarte"; base_url = "https://www.pokemoncarte.com"
    game_hint = Game.POKEMON; absence_means_unavailable = True
    LISTINGS = [("/13-pokebox-pokemon","Pokébox"),("/15-starter-pokemon","Starter"),
                ("/14-coffret-pokemon","Coffret"),("/34-booster-pokemon","Booster")]
    QS = "?resultsPerPage=60&order=product.quantity.desc"
    HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    def fetch(self):
        seen=set()
        for path,t in LISTINGS:
            url=base+path+QS
            for _ in range(MAX_PAGES):
                data=self.get(url, headers=HEADERS).json()   # raise if not dict with products
                prods=data["products"]; ...guards...
                parsed=[parse(p,t) for p in prods]; yield deduped
                nxt=[v["url"] for v in data["pagination"]["pages"].values() if v["type"]=="next" and v["clickable"]]
                if parsed[-1].availability is not IN_STOCK or not nxt: break
                url=nxt[0]
            else: raise RuntimeError("page cap")
```

## Ready-to-go checklist for the implementation agent
- [ ] `config.SITES` already has pokemoncarte (rebuild only)
- [ ] Rewrite sites/pokemoncarte.py per above (JSON route, guards, dedup)
- [ ] Delete fixtures/pokemoncarte.html; rewrite tests/test_pokemoncarte.py on fixtures/pokemoncarte.json (42 products: 39 IN_STOCK, 3 OUT_OF_STOCK; first id 11483 "8,60 €" url must be `link`, not the cart url; sort-violation test raises)
- [ ] Verify: `.venv/bin/python run.py --site pokemoncarte --dry-run` -> expect ~76 products orderable after dedup (+ sold-out in-window items), 4 requests
- [ ] Pre-order states: none exist; nothing to split today
- [ ] Confirm 4 requests/run, no duplicates; old state ids (PrestaShop id_product) unchanged, so no reseed/prefix needed

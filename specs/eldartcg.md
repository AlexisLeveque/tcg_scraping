# Site spec: eldartcg (REBUILD, 2026-11-04: WooCommerce -> Shopify)

- **Base URL:** https://eldartcg.com
- **Listing URL(s):** Shopify collection JSON (three):
  1. `/collections/produits-scellees-pokemon/products.json?limit=250` (Pokémon sealed + accessories, 81 products)
  2. `/collections/produits-scellees-one-piece-cg/products.json?limit=250` (One Piece sealed + sleeves, 14)
  3. `/collections/les-pepites-deldon/products.json?limit=250` (« Les pépites d'Eldon », multi-game collector shelf, 101: 44 Pokémon, 26 One Piece, 28 Yu-Gi-Oh, 2 MTG, 1 Riftbound; zero overlap with 1 and 2)
- **Rendering:** JSON API (Shopify storefront `products.json`). Platform confirmed by robots.txt header ("Shopify storefront"), cdn.shopify.com images, `server: cloudflare`.
- **robots.txt / rate limits:** `Allow: /`, no crawl-delay. BUT `products.json` is rate-limited by a Shopify/Cloudflare edge rule answering `429 local_rate_limited` (`retry-after: 60`, body text/plain 18 bytes). Seen on 3 plain-`requests`/curl hits ~3 to 20 s apart (the first one after only a single prior request). After a ~60 s idle, the same URL via `curl_cffi impersonate="chrome"` answered 200, and 3 further spaced (8 s) requests were all 200. Plain curl was not re-tried after the pause, so whether TLS impersonation or only the idle gap made the difference is NOT proven; per project rules every Shopify site uses `impersonate="chrome"` + `throttle_group="shopify"` anyway. `collections.json` answered 200 to plain curl.
- **Anti-bot rung that worked:** rung 2 (`curl_cffi` chrome), after a 60 s cool-down. No JS challenge, no Cloudflare interstitial.
- **Games covered & how distinguished:** per-game sealed collections (game fixed per request) + tags `licence:pokemon` / `licence:one-piece-cg` (also `licence:yu-gi-oh`, `riftbound`...). The pépites shelf mixes games: tags are `cat:les-pepites-d-eldon` + `sous-cat:pokemon|one-piece|yu-gi-oh|magic-the-gathering|riftbound`; every title is game-prefixed ("Pokémon - ...", "One Piece - ...", "Yu-Gi-Oh! - ...", "MTG - ...").

## Pagination
`?limit=250&page=N`; stop when the returned `products` array has fewer than 250 items (or is empty). Largest listing is 101, so every listing is exactly 1 page; still use `scraper/shopify.py`'s guarded loop. Last-known page size cap: 250.

## Request budget
- **Listings to fetch per run:** 3 collections (sealed Pokémon, sealed One Piece, pépites).
- **Max page size used:** `limit=250` (Shopify cap); all listings < 250.
- **Estimated requests per run:** 3 (3 listings x 1 page). Lower bound alternative: `/products.json` (whole shop) would be thousands of Magic/Yu-Gi-Oh singles (collections.json shows 250+ collections, sets with 100-500 products each) = dozens of pages: rejected.
- **Redundant listings dropped:** `/collections/pokemon` and `/collections/one-piece-single` (singles included, huge); `nouveautes-eldar-novembre` (5 products: YGO/Riftbound, subset of other shelves); `accessoires-generaux`, `boosters-pokemon`, `coffrets-pokemon` etc. (sub-shelves of produits-scellees-*: all products carry `gamme:produits-scelles` + `parente:pokemon`). The pépites shelf earns its request: it is filed outside both game collections (zero id overlap measured) and holds 70 Pokémon/One Piece collector items.
- **Dedup note:** no dynamic URL discovery. Dedup by product id anyway (a product could be in two collections).

## Product container
JSON: `response["products"][i]` (81 / 14 / 101 in the fixtures `fixtures/eldartcg_pokemon.json`, `eldartcg_one_piece.json`, `eldartcg_pepites.json`).

## Field mapping
| Product field | Rule | Sample value | Notes |
|---|---|---|---|
| id | `"s" + str(product["id"])` recommended (see ID section) | "s16120535417167" | numeric Shopify product id, 14-17 digits |
| name | `title` | `Pokémon - Display - ME05 "Nuit Noire" - FR` | game-prefixed, language suffix FR/JPN/Chinois/EN |
| url | `/products/{handle}` via `self.absolute()` | /products/pokemon-ultra-pro-portfolio-9-cases-lucario | |
| price | cheapest orderable variant price (`scraper/shopify.py cheapest_orderable_price`); all fixtures are single-variant "Default Title" | "216.00" | EUR; no `compare_at_price` seen |
| release | none structured. Only free text in `body_html` for the French pre-orders: `PRÉCOMMANDE ! Date de sortie officielle : 17 juillet 2026` (3 of 196 products, both are already out) | "17 juillet 2026" | optional; regex after stripping tags |
| availability | `variants[].available` (see below) | IN_STOCK | |
| image_url | `images[0].src` | https://cdn.shopify.com/s/files/1/1003/2588/4239/files/...jpg?v=... | |
| category | tag `licence:*` / `sous-cat:*` + `type:*` tag (e.g. `type:displays`) | "Pokémon / displays" | MUST contain the game (see CLAUDE.md category warning); `product_type` is empty on every product |

## Availability mapping
- `any(v.available)` true -> `IN_STOCK`. This was true for **196 of 196** products across the three listings.
- `available` false -> `OUT_OF_STOCK` (never observed).
- **Pre-order tell: none structural.** No `Preorder` tag, no `product_type`, `inventory_policy` not exposed in products.json, titles never say "précommande". The only signal is body text "PRÉCOMMANDE ! Date de sortie officielle : <date>" on 3 products (all dated before today, i.e. already released). Recommended: if that phrase is present AND the parsed date is in the future AND `available` -> `PREORDER`; if the phrase is present with a future date and `available` false -> `COMING_SOON`; else IN_STOCK/OUT_OF_STOCK. This is unverified against a live open pre-order (none exists today); ship it as the best available guess and document that.
- **Orderability signal:** Shopify variant `available` (cheapest_orderable_price logic for multi-variant).

> Reserve `PREORDER` for pre-orders you can order now (available true + future release text); an announced-but-unavailable one is `COMING_SOON`.

**Out-of-stock handling:** 196/196 products available, including a shelf (pépites) that was ~95% sold out under WooCommerce (8 of 151 in stock). This strongly suggests sold-out products are hidden from the collections/products.json (or the catalogue was freshly re-imported in-stock only; all `published_at` dates of 2026-11-03/04 on the newest items and `updated_at` today). Not proven (no sold-out product ever observed). Recommendation: set `absence_means_unavailable = True` (Shopify path forces strict mode per memory "absence flag needs hidden stock") — a product vanishing then reappearing fires BACK_IN_STOCK. Re-check after a day: if an `available:false` product ever shows, drop the flag.

## IDs
New ids are Shopify product ids: min 15976237007183, max 16451242525007 (≈1.6e13). Old WooCommerce ids span 6152..649004. **No numeric collision possible** (7 orders of magnitude apart; none of the 196 new ids is < 1e13). A prefix is still recommended for safety and to match the shop-tcg precedent only if the implementer wants old state/history cleanly separated: since the old and new ids can never be equal, they would NOT merge in history.db, but the old 653 state entries would linger as carried snapshots and (without `absence_means_unavailable` handling) stay stale. Recommend: prefix `"s"` anyway and set the old state file aside / reseed silently (`--no-notify`) per memory "Re-enable needs a silent reseed", because old Woo products that vanish would otherwise sit in state forever. Note `name` collisions: history.db groups by (site, id), so old and new rows of the same physical product appear as two listings of eldartcg until the old ones go stale.

## Implementation notes / gotchas
- `impersonate="chrome"` and `throttle_group="shopify"` (enforced by tests/test_throttle_groups.py). Use `scraper/shopify.py` iter_products.
- Pokémon/One Piece collections also include accessories (sleeves, classeurs, tapis, deckbox; tags `type:classeurs|sleeves|tapis|deckbox|divers`). The old plugin dropped accessory-only products at the source; consider excluding `type:` in {classeurs, sleeves, tapis, deckbox, divers} (Pokémon 21/81; One Piece 3/14 are sleeves). Scope is sealed product only.
- Pépites: filter nothing at the plugin level (core is_target drops YGO/MTG/Riftbound since titles carry the game); game hint from `sous-cat:*` tag where present.
- Also includes Chinese/Japanese imports ("Chinois", "JPN", "Chinese"): set `language` per title suffix if the framework supports it (memory: import regex missing Korean/Chinese).
- Prices have no currency symbol: format as "216.00 €".
- Old fixtures `eldartcg_*_p?.json` and the homepage `eldartcg.html` were deleted; old tests/sites file reference them and must be rewritten by the implementer.

## Suggested skeleton
```python
@register
class EldarTcg(BaseScraper):
    name="eldartcg"; base_url="https://eldartcg.com"
    impersonate="chrome"; throttle_group="shopify"; absence_means_unavailable=True
    LISTINGS=[("produits-scellees-pokemon",Game.POKEMON),("produits-scellees-one-piece-cg",Game.ONE_PIECE),("les-pepites-deldon",None)]
    def fetch(self):
        for handle,game in LISTINGS:
            for p in iter_products(self, f"/collections/{handle}/products.json"): ...
```

## Ready-to-go checklist
- [ ] SITES entry already exists in config.py (rebuild, not new)
- [ ] Rewrite sites/eldartcg.py on scraper/shopify.py, id prefix "s"
- [ ] Rewrite tests/test_eldartcg.py against fixtures/eldartcg_{pokemon,one_piece,pepites}.json
- [ ] `--dry-run --site eldartcg`: expect ~81+14+101 fetched, ~95 Pokémon/OP sealed+accessory + ~70 from pépites tracked
- [ ] Silent reseed (`--no-notify`) before merging; set aside old state
- [ ] Requests per run = 3

## Implementation notes (2026-11-04, post-review)

- The pépites shelf carries **no `type:` tags** and is mostly accessories: 74 of its
  101 products are sleeves / playmats (≈50 of the 70 Pokémon/One Piece ones). Untagged
  products are therefore excluded by an accessory **title token** (`sleeves`, `tapis`,
  `playmat`, `classeur`, `deck box`, `portfolio`), leaving 14 Pokémon + 6 One Piece
  sealed items there.
- No per-collection "empty ⇒ fail": with sold-out items hidden, the 14-item One Piece
  collection can legitimately be empty. A vanished handle 404s and raises under
  `strict=True`; a blank site trips the runner's `EmptyCatalogue` guard.

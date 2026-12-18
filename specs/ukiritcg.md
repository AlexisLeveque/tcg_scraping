# Site spec: ukiritcg (REBUILD: WooCommerce -> Shopify)

- **Base URL:** https://ukiritcg.com  (`www.` 301s to the apex; use the apex)
- **Listing URL(s):** `https://ukiritcg.com/products.json?limit=250&page=1` (whole shop)
- **Rendering:** JSON API (Shopify storefront `products.json`, public). Rung: `curl_cffi` `impersonate="chrome"` (project convention for every Shopify site).
- **robots.txt / rate limits:** `Allow: /`, no crawl-delay, no Disallow on products.json. It carries Shopify's boilerplate "agent instructions" comments; nothing there binds us. **Observed:** a first plain-curl hit (Firefox UA) to `/products.json` got `HTTP 429 local_rate_limited` right after a robots.txt fetch (2 s apart). After a 45 s pause, `curl_cffi` chrome got 200 (38 KB). Keep the Shopify group clock; never retry a 429 inline.
- **Games covered & how distinguished:** Pokémon AND One Piece now (the old WooCommerce shop was Pokémon-only). Tags `jeu-pokemon` / `jeu-one-piece`; `vendor` is `Pokémon` / `One Piece` (one gift product has vendor `UKIRI TCG`, no `jeu-` tag). Titles for Pokémon sealed often omit the word "Pokémon" ("Display Règne Delta (ME06) – Français"), so `game_hint` must NOT be a blanket Pokémon any more: derive the game from the `jeu-*` tag (fallback vendor) and put it in `category`.

The old WooCommerce fixture is **replaced** by `fixtures/ukiritcg.json` (raw Shopify `products.json` response, 20 products, captured 2026-12-18). The old Store API (`/wp-json/wc/store/v1/products`) is dead (404 since 2026-12-12).

## Pagination
`limit=250` is Shopify's cap; the shop has 20 products, so page 1 is short and `shopify.iter_collection_products(self)` (root, no handle) stops without requesting page 2.

## Request budget
- **Listings to fetch per run:** 1 (root `/products.json`, whole catalogue).
- **Max page size used:** `limit=250` (Shopify cap; 20 products returned).
- **Estimated requests per run:** 1 listing x 1 page = **1**. Costs 2 s on the Shopify group clock.
- **Redundant listings dropped:** per-collection / per-game collections (`pokemon`, `one-piece`, `nouveautes`...) would only duplicate the root feed; singles are filterable in-feed (below), so no collection is needed.
- **Dedup note:** no discovered URLs.
- Watch growth: if the catalogue passes 250 products the loop paginates by itself (still ~2 requests).

## Product container
JSON object `{"products": [...]}`; 20 products in `fixtures/ukiritcg.json`. Use `scraper/shopify.py` helpers, `impersonate = "chrome"`, `throttle_group = "shopify"`.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` (via `parse_common_fields`) | "10994104762696" | 14-digit Shopify ids; cannot collide with the old Woo ids (1226, 1430...). A prefix is NOT needed; recommend none. But old `state/ukiritcg.json` holds Woo ids that will never reappear: reseed silently (`--no-notify`) before enabling, and expect history.db to treat the new rows as new products (old ones just stop updating). |
| name | `p["title"]` | "Display Aura Seeker (M7) – Japonais" | |
| url | `https://ukiritcg.com/products/<handle>` | | via `parse_common_fields` |
| price | `variants[].price` -> `cheapest_orderable_price(variants)` | "59.99" | every product currently has exactly 1 variant ("Default Title"), but use the helper, never variants[0] by hand. Format as `"59,99 €"` per other Shopify plugins. |
| release | none structured | None | `body_html` prose only ("sortie en France le 6 novembre 2026", "sortie au Japon le 27 novembre 2026"); unreliable, skip |
| availability | see below | | |
| image_url | `images[0].src` | | via helper |
| category | `"<Game> <product_type>"` e.g. `"Pokémon Display"`, `"One Piece Booster"` | | game from tag `jeu-pokemon`/`jeu-one-piece`, type from `product_type` (or `type-*` tag). Must include the game (`filters.is_target` + pack-count typing read it) |
| language | tags `langue-francais` / `langue-japonais` | | set `Product.language` ("fr"/"jp"); also in titles ("– Japonais") |

## Singles / non-sealed exclusion
Product types seen (counts): Display 4, Coffret 4, Pack promo 2, Blister 2, Booster 2, Produit collector 2 (Livrets), Bundle 1, Cadeau 1, Set de cartes 1, **Carte à l'unité 1**. Singles carry `product_type == "Carte à l'unité"`, tag `type-carte-a-l-unite`, tag `collection-cartes-a-l-unite` (e.g. "Carte promo Monkey D. Luffy (ST29-001) – Japonais", id 10905896255816). Rule: drop when `product_type` is "Carte à l'unité" or tag `type-carte-a-l-unite` is present (robust to a missing/renamed type); a graded-slab type likely mirrors it (collection `carte-pokemon-gradee` exists, 0 products now; tag name unknown — also drop tags matching `*gradee*`, and keep `filters.is_card_product(title)` as a backstop, as in japondemande). "Set de cartes" (promo card pack of 3) and "Cadeau" ("Booster aléatoire offert", 5,90 €, vendor UKIRI TCG, no game tag) are not singles; the gift item will have no game; the core decides (consider dropping `product_type == "Cadeau"`, it is a free-gift line item, not a release).
Counts: total 20 / singles 1 / sealed-ish 19 (Pokémon 9 incl. 1 per vendor; One Piece 10 incl. the 1 single).  Per game after dropping the single and gift: Pokémon 9, One Piece 8 + 1 set-de-cartes.

## Availability mapping
No pre-order signal exists in the payload. Evidence: 0 tags contain "precommande/preorder"; `product_type` has no pre-order value; no `collection` for pre-orders (`/collections.json`: pokemon, one-piece, nouveautes, display-*, booster-*, coffret-*, cartes-*, ...); no title prefix; no "précommande" wording in any `body_html` (bodies only say "sortie ... le <date>", all dates in the past or the Japan release of 27 Nov 2026, already out); `variants` expose no `inventory_policy`/`inventory_quantity` on this endpoint. Variant `available`: 17 products True, 3 False.
- any variant `available: true` -> Availability.IN_STOCK
- all variants `available: false` -> Availability.OUT_OF_STOCK (Display Règne Delta ME06 10977766867272, Display OP-18 10905926140232, Tripack 30e Anniversaire 10989869105480)
- COMING_SOON / PREORDER: never emitted. Stock-only site; PREORDER_OPEN cannot be detected. If the shop starts using a tag/collection for pre-orders, revisit (re-run recon).

**Orderability signal:** `any(v["available"] for v in variants)`.

> Reserve `PREORDER` for pre-orders you can actually order now; nothing on this shop qualifies today, so none is emitted.

## Implementation notes / gotchas
- **Sold-out products are kept** (3 of 20 listed with `available:false`), so do NOT set `absence_means_unavailable`.
- Multi-variant: none today (all 20 are single "Default Title"); still use `any(available)` + `cheapest_orderable_price`.
- `game_hint`: remove the old `Game.POKEMON` blanket hint; the shop is now two-game. Yield the gift product's game as unknown (no hint) rather than Pokémon.
- Titles may carry non-ASCII dashes ("–") and accents; no HTML entities seen in this JSON.
- Replace the whole WooCommerce plugin: drop `woocommerce` imports, `_SINGLE_SLUGS`, the Woo `_category` title-regex type guessing (product_type now gives the type), keep `_language`'s approach or just use the `langue-*` tag.
- `base_url` -> `https://ukiritcg.com`; update `config.SITES` throttle test expectations (`impersonate="chrome"`, `throttle_group="shopify"` are enforced by `tests/test_throttle_groups.py`). Likely a 10-15 min `SITE_MIN_INTERVAL` is NOT needed at 1 request, but owner's call.
- Old `tests/test_ukiritcg.py` asserts the Woo fixture (65 items, ids 1226/1430): rewrite for the Shopify fixture (20 items, singles dropped, 10994104762696 IN_STOCK "59,99 €", 10977766867272 OUT_OF_STOCK "199,99 €").

## Suggested skeleton
```python
@register
class UkiriTCG(BaseScraper):
    name = "ukiritcg"; base_url = "https://ukiritcg.com"
    impersonate = "chrome"; throttle_group = "shopify"
    def fetch(self):
        for p in iter_collection_products(self):          # root /products.json, limit 250
            tags = set(p.get("tags") or [])
            if p.get("product_type") in ("Carte à l'unité", "Cadeau") or "type-carte-a-l-unite" in tags: continue
            f = parse_common_fields(p, self.base_url)
            if f is None: continue
            game = "One Piece" if "jeu-one-piece" in tags else "Pokémon" if "jeu-pokemon" in tags else ""
            avail = IN_STOCK if any(v.get("available") for v in p["variants"]) else OUT_OF_STOCK
            yield Product(id=f.id, name=f.name, url=f.url, price=<cheapest_orderable_price formatted>,
                          availability=avail, image_url=f.image_url,
                          category=f"{game} {p['product_type']}".strip(), language=<from langue-* tag>)
```

## Ready-to-go checklist for the implementation agent
- [ ] "ukiritcg" already in SITES; keep it, but silent-reseed (`--no-notify`) before merge (state holds old Woo ids)
- [ ] Rewrite sites/ukiritcg.py per the mapping above
- [ ] Rewrite tests/test_ukiritcg.py against fixtures/ukiritcg.json
- [ ] Verify: `.venv/bin/python run.py --site ukiritcg --dry-run` (expect ~17 tracked of 20, both games)
- [ ] Pre-order split: not applicable (no signal; stock-only)
- [ ] Confirm exactly 1 request per run, no absence_means_unavailable

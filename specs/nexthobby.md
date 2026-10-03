# Site spec: nexthobby

- **Base URL:** https://nexthobby.fr
- **Listing URL(s):** WooCommerce Store API, one category per game (ids are the *parent* game terms, which include all child terms):
  - Pokémon: `https://nexthobby.fr/wp-json/wc/store/v1/products?category=1384&orderby=id&order=asc&per_page=100&page={page}&_fields=<woocommerce.FIELDS>` (slug `pokemon-cartes-a-collectionner`, X-WP-Total 166 -> 2 pages)
  - One Piece: same with `category=1385` (slug `one-piece-cartes-a-collectionner`, X-WP-Total 84 -> 1 page)
- **Platform:** WordPress + WooCommerce (HTML has `woocommerce`/`wp-content` throughout; Store API answers 200 JSON). Use `scraper/woocommerce.py` (`iter_products`, `parse_common_fields`, `FIELDS`). NOT Shopify, so no `impersonate`/`throttle_group` (nothing in the repo requires them for WooCommerce); plain `requests` fetched fine with a Firefox UA.
- **Rendering:** JSON API (Store API). No HTML scraping.
- **robots.txt / rate limits:** robots.txt only disallows `/wp-content/uploads/wc-logs/`, `woocommerce_transient_files`, `woocommerce_uploads`, `*add-to-cart=`, `/wp-admin/`. API not restricted. **The site DOES rate-limit: after ~15 requests in a few minutes (all from me, incl. robots/homepage/categories/payload pulls) a request was answered `HTTP 429 Too Many Requests` (HTML page).** So keep to the 3-request plan, rely on the per-host `RATE_LIMIT_DELAY`, and do not add extra listings. `iter_products(strict=True)` rejects the non-JSON 429 body (good: fails loudly, no partial state).
- **Games covered & how distinguished:** by the listing (request) — category 1384 = Pokémon, 1385 = One Piece. Set `Product.game` from the listing and prepend the game label to `category` (names like "Deck Let's Play Kit du dresseur" or "Starter Deck ... ST-08" don't always say the game; many One Piece names do not contain "One Piece" ... verify against `filters.is_target`; prefix `"Pokémon, "` / `"One Piece, "` as `lerepairedelexie` does).

## Pagination
`&page=N` with `per_page=100` (server cap). Stop at the first page shorter than 100 (`iter_products` does this). Pokémon: page 1 = 100, page 2 = 66. One Piece: page 1 = 84. Use `orderby=id&order=asc` (stable across pages).

## Request budget
- **Listings to fetch per run:** 2 (category 1384, category 1385).
- **Max page size used:** `per_page=100` (Store API cap; 200 -> HTTP 400).
- **Estimated requests per run:** Pokémon 2 pages + One Piece 1 page = **3**.
- **Redundant listings dropped:** the 10 `produits-scelles-*` child terms (already inside the parent terms: 26+22+50+43+25 = 166 Pokémon, 24+2+9+45+4 = 84 One Piece, matching X-WP-Total exactly); `search=pokemon` / `search=one piece` (273/133 hits but, diffed against the category tree, everything outside it is merch/sleeves/Funko/binders — no sealed product is missed by the category query); the `precommandes` term (id 1871, 6 items today — Final Fantasy and Yu-Gi-Oh! only, all of which are also filed under their game term). A combined `category=1384,1385` is 250 products = 3 pages too, so no saving; keep two so the game is a property of the request.
- **Dedup note:** no dynamic discovery. Dedupe on `id` across the two listings anyway (a product could be in both terms); fixed listing ids are hardcoded (they are term ids, stable).
- Cost knob if the 429 recurs: add a `SITE_MIN_INTERVAL` band (e.g. 10-15 min) in config rather than dropping coverage.

## Product container
JSON array of Store API product objects (no HTML). Fixture: `fixtures/nexthobby.json` (17 products, a real subset of the live listings, trimmed to exactly `woocommerce.FIELDS` = `id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images`, first image only). Live sample: 250 products across both listings (234 `simple`, 16 `variable`), 250 unique ids, 0 overlap.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(item["id"])` (via `parse_common_fields`) | "113" | |
| name | `html.unescape(item["name"])` | "Pokémon sv3 Ruler of the Black Flame – DIsplay 30 Boosters (Japonais)" | out-of-stock ones carry a literal ` (Rupture)` suffix (84 of 90 OOS); strip it with a regex `\s*\(Rupture\)\s*$` or leave — the stock flag is authoritative |
| url | `item["permalink"]` | "https://nexthobby.fr/produit/pokemon-sv3-ruler-of-the-black-flame-display-30-boosters-japonais/" | |
| price | `prices.price` minor units via `format_price` | "139,90 €" | variable products: `prices.price` is the lowest variant; `price_range` gives min/max (e.g. 7990..9990). Always a price, even sold out |
| release | none | None | not exposed in the API (description only; not fetched) |
| availability | see mapping | IN_STOCK | |
| image_url | `images[0].src` | "https://i0.wp.com/nexthobby.fr/wp-content/uploads/2024/04/sv3_display.jpg?fit=1284%2C1284&ssl=1" | |
| category | `"<Pokémon|One Piece>, " + ", ".join(category names)` | "Pokémon, Pokémon, Produits scellés (JP)" | category names carry the language: `Produits scellés (FR/EN/JP/KR/CN)`; consider `language` from that / from the `(Japonais)`/`(Chinois)`/`(Coréen)`/`(Anglais)` name suffix if the Product has such a field/hint |

## Availability mapping
Evidence (250 live products): the only flag combinations are `(is_in_stock True, is_on_backorder False, "Ajouter au panier")` x145, `(True, False, "Choix des options")` x15 [variable], `(False, False, "Lire la suite")` x89, `(False, False, "Choix des options")` x1. `is_on_backorder` is **never** true. **Sold-out products stay listed** (89 of 250 are OOS, with price) — so do NOT set `absence_means_unavailable`.

- OOS: `is_in_stock == False` -> Availability.OUT_OF_STOCK
- In stock: `is_in_stock == True` -> Availability.IN_STOCK
- Pre-order: **no Pokémon/One Piece product is a pre-order today** (0 of 250 carry a pre-order marker; the `precommandes` term holds 6 products, all Final Fantasy/Yu-Gi-Oh!). The shop's pre-order convention, observed on those 6 (category 1871, evidence from a live pull): a **title prefix** + the `precommandes` category term, and the stock flag then splits the two states:
  - `[À Venir] ...` (e.g. id 30999 "[À Venir] Final Fantasy Opus 31 Symphony of Heroes Display 18 Boosters", `is_in_stock False`, "Lire la suite", price 67,90 €) -> **COMING_SOON** (announced, not orderable)
  - `[Précommande] ...` (e.g. id 30227 "[Précommande] Yu-Gi-Oh! Magnificent Maestros – Tuckbox 3 Booster", `is_in_stock True`, "Ajouter au panier", 32,90 €) -> **PREORDER** (open)
  - Suggested mapping order (stock flag first, so a sold-out pre-order never reads as orderable): not `is_in_stock` -> if name starts with `[À Venir]` or `[A Venir]` (case-insens.) or has slug `precommandes` -> COMING_SOON else OUT_OF_STOCK; `is_in_stock` -> if name starts with `[Précommande]`/`[Precommande]` or has slug `precommandes` -> PREORDER else IN_STOCK. `is_on_backorder` true -> PREORDER defensively.

**Orderability signal:** `is_in_stock` (with the `[Précommande]`/`[À Venir]` title prefix / `precommandes` term identifying the pre-order class). Confidence on the pre-order tell is moderate: observed on other games only, not yet seen on Pokémon/OP, so the implementation must not over-rely on it; the COMING_SOON->PREORDER flip would be the prefix changing from `[À Venir]` to `[Précommande]` together with `is_in_stock` going True (the owner should watch the first real Pokémon/OP pre-order here).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** `[À Venir]` items are priced but not orderable (`is_in_stock false`) -> `COMING_SOON`. Price alone proves nothing.

## Implementation notes / gotchas
- **Singles / merch leak into the sealed terms.** Everything in 1384/1385 is `Produits scellés` except a handful of products *also* filed there with a second, unwanted term. Exclude by slug (any of): `cartes-a-lunite`, `pokemon-jp-cartes-a-lunite`, `one-piece-jp-cartes-a-lunite`, `pokemon-kr` (this is a child of the singles term; e.g. 31032 "Mega Festa 2026 Magikarp 040/M-P", 20389 "Yu Nagaba Eeveelution Promo Pack", 29530/29831 One Piece promo cards), `cartes-gradees`; merch/accessory: `toys-goodies`, `goodies`, `papeterie`, `accessoires`, `protections-et-expositions` (22406 plush blind box, 27380 manga "Chopper's Tome 1 + Promo", 3555 anniversary set sold as a display protector). Fixture ids covering each: 20389, 31032, 29530, 22406, 27380, 3555. Resulting expected count: ~245 of 250 (sample: 5-8 excluded by those slugs).
- Note 12522 "SV09 Journey Together Display 36 Boosters (Anglais) -Abîmé-" is a damaged-box sealed display (also in `promos`); it is sealed product, keep it (name says Abîmé).
- Several sealed items are decks / starter decks / world-championship decks (sealed product, keep) and `variable` products (16) with options: price = cheapest variant via `prices.price`; `is_in_stock` is the aggregate. `cheapest`-style variant handling is not needed with the Store API.
- Language lives in the name suffix `(Japonais|Coréen|Chinois|Anglais)` and the `Produits scellés (XX)` term; French products have neither. Many are imports (JP 88, CN 33, KR 18, EN 22 as of today), so set `language` if available.
- Names are HTML-escaped (`&#8211;`, `&rsquo;`); `parse_common_fields` unescapes.
- Do not use `_fields` with nested subfields; use `woocommerce.FIELDS` exactly (images whole).
- Approx. product count: **~166 Pokémon + ~84 One Piece = 250 sealed listings (about 245 after slug exclusions)**; ~161 in stock, ~89 sold out.

## Suggested skeleton
```python
@register
class NextHobby(BaseScraper):
    name = "nexthobby"
    base_url = "https://nexthobby.fr"
    LIST_URL = ("https://nexthobby.fr/wp-json/wc/store/v1/products?category={cat}"
                "&orderby=id&order=asc&per_page={page_size}&page={page}&_fields=" + FIELDS)
    LISTINGS = ((1384, "Pokémon", Game.POKEMON), (1385, "One Piece", Game.ONE_PIECE))
    EXCLUDED_SLUGS = frozenset({...as above...})

    def fetch(self):
        seen = set()
        for cat, label, game in LISTINGS:
            for item in iter_products(self, LIST_URL, params={"cat": cat},
                                      strict=True, allow_empty=False, what=f"category={cat}"):
                f = parse_common_fields(item, self)
                if f is None or f.slugs & EXCLUDED_SLUGS or f.id in seen: continue
                seen.add(f.id)
                yield Product(id=f.id, name=strip_rupture(f.name), url=f.url, price=f.price,
                              availability=self._availability(item, f), image_url=f.image_url,
                              category=f"{label}, {f.category}", game=game)
```
Model on `sites/lerepairedelexie.py` (same two-category structure).

## Ready-to-go checklist for the implementation agent
- [ ] Add "nexthobby" to SITES in config.py
- [ ] Write sites/nexthobby.py per field mapping above (no impersonate/throttle_group: WooCommerce)
- [ ] Add tests/test_nexthobby.py asserting parse of `fixtures/nexthobby.json` (17 items; check: 480 and 30992 OUT_OF_STOCK, 113 IN_STOCK, 11147 variable price 79,90 €, exclusions 20389/31032/29530/22406/27380/3555, game per listing; add a synthetic `[Précommande]`/`[À Venir]` case for the pre-order mapping)
- [ ] Verify: `.venv/bin/python run.py --site nexthobby --dry-run` (tracked ≈ 245; watch for 429)
- [ ] Confirm pre-order states are split: `[À Venir]`/not in stock -> COMING_SOON, `[Précommande]`/in stock -> PREORDER
- [ ] Confirm 3 requests per run, no duplicate fetches; consider `SITE_MIN_INTERVAL` if 429s appear

# Site spec: mgsshop

- **Base URL:** https://mgs-shop.fr
- **Platform:** WordPress / WooCommerce (Store API public, answered 200 JSON through Cloudflare with a plain browser UA). Use `scraper/woocommerce.py`.
- **Listing URL(s):** two Store API queries (see Request budget)
  - A: `https://mgs-shop.fr/wp-json/wc/store/v1/products?category=48,264&stock_status=instock&orderby=id&order=asc&per_page={page_size}&page={page}&_fields=<woocommerce.FIELDS>`
  - B: `https://mgs-shop.fr/wp-json/wc/store/v1/products?category=48,264&orderby=id&order=desc&per_page=100&page=1&_fields=<woocommerce.FIELDS>` (page 1 only, newest 100)
- **Rendering:** JSON API (Store API). HTML not needed. `fixtures/mgsshop.html` is only the homepage (nav/category tree).
- **robots.txt / rate limits:** `robots.txt` has `Disallow: /wp-json/` (Yoast block) plus WooCommerce add-to-cart disallows. The Store API is nevertheless the same endpoint ~13 other sites in this project use; flag to owner as a policy note. No rate-limit hints; Cloudflare in front but no challenge seen. Requests were spaced 2 s apart.
- **Games covered & how distinguished:** Category tree: `jcc-pokemon` (id 48, 499 products incl. children), `jcc-one-piece` (id 264, 69 products). Also sells Lorcana, Yu-Gi-Oh, Riftbound, Naruto Kayou, goodies, figurines (ignored by querying only 48 + 264). Product names start "Pokémon - …" / "One Piece - …" and the category names carry the game, so `filters` game detection works. Pokémon products also have `chinese` (id 1169) category = Chinese-language imports (names carry 🇨🇳); French = 🇫🇷, 🇬🇧 for English One Piece.

## Pagination
Store API: `per_page` cap is 100, `page=N`; stop on a page shorter than 100 (`iter_products` does this). With `category=48,264` (comma = OR, verified: total 568 = 499 + 69). Use `orderby=id` for stable paging.

## Request budget
- **Listings to fetch per run:** 2 Store API requests.
  - **A (in-stock):** `stock_status=instock` — verified param works: 30 products (29 Pokémon-side in stock + chinese, 0 One Piece), all pages=1. Catches every orderable item, including old catalogue items that restock.
  - **B (newest 100):** `orderby=id&order=desc&per_page=100&page=1`. The shop is ~85% sold-out archive (≈470 of 499 Pokémon are `is_in_stock:false`, never change). The only out-of-stock items that matter are the announced pre-orders not yet orderable (COMING_SOON), and those are always new, so they sit at the top of the id order. Verified: all 14 `precommande-pkm` products (ids 48690–50983) are within the newest 100 (only 27 Pokémon products have id ≥ 48690); newest 100 also includes 6 One Piece items.
- **Max page size used:** `per_page=100` (Store API cap; 200 rejected, see `woocommerce.PAGE_SIZE`).
- **Estimated requests per run:** 2 (A: 1 page, since 30 < 100; B: 1 page, fixed). A full crawl would be 6 (Pokémon 5 pages + One Piece 1) — rejected, 4 of those requests re-read static sold-out archive.
- **Redundant listings dropped:** full category crawl; per-set/per-type subcategories; HTML category pages. Do not use `category=670` (precommande-pkm): it returned only 1 of its 14 products (server-side quirk), so it is unreliable. Do not use `category=264` alone (nothing in stock; folded into the comma query).
- **Dedup note:** A and B overlap (in-stock items among the newest); dedupe by id (keep one, e.g. dict by id) before yielding. No dynamic URL discovery.
- **If A ever reaches 100 items**, `iter_products` paginates automatically (max_pages guard). B must not be paginated (deliberately a window).

## Product container
JSON array of Store API product objects (A: 30 in fixture `fixtures/mgsshop_instock.json`; B: 100 in `fixtures/mgsshop_newest.json`; One Piece full category 69 in `fixtures/mgsshop_onepiece.json`, all out of stock). Fixtures were fetched with `_fields=id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images,add_to_cart` (add_to_cart is extra, only for evidence; `woocommerce.FIELDS` omits it and that is fine).

## Field mapping
Use `woocommerce.parse_common_fields(item, self)` for the shared fields.
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(item["id"])` | "50983" | stable post id |
| name          | `item["name"]` html-unescaped | "[PRECOMMANDE] Pokemon - Display - 30th Celebration (M6A) - Chinese 🇨🇳" | contains `&#038;` etc, helper unescapes |
| url           | `item["permalink"]` | https://mgs-shop.fr/boutique/jcc-pokemon/precommande-pkm/pokemon-display-30th-celebration-m6a-chinese-cn/ | |
| price         | `format_price(item["prices"])` | "139,00 €" | `"0"` price (e.g. in-stock "Display Mini Tin EV10.5", id 44986; ~62 OOS products) -> `None` |
| release       | none | None | no date in the API; names occasionally carry "(Août 2026)" — leave None |
| availability  | derived (below) | PREORDER | |
| image_url     | `images[0].src` | https://mgs-shop.fr/wp-content/uploads/2023/01/displat-op03.jpg | |
| category      | all category names joined (helper) | "Chinese, Display, Precommande" | carries game + type; do not trim |
| language      | category slug `chinese` or name flag 🇨🇳 -> "cn" | | per memory note: set `Product.language` for CN imports |

## Availability mapping
Evidence (live API, 2026-10-03): the pre-order tell is the **category term `precommande-pkm`** (id 670, name "Precommande", 14 products) — name prefix `[PRECOMMANDE]` / `[Precommande]` is usually also there but one pre-order (49256, "Booster Blister Chaos Ascendant ME04") has the category and no tag, and one sold-out old product (EV09 tripack) still has "[Précommande]" in its name with no category, so **use the category, not the name**. All 14 are `is_on_backorder:false`; stock is a plain `is_in_stock` boolean.
Observed pre-order states: `is_in_stock:true`, `add_to_cart.text:"Ajouter au panier"` (e.g. 49536 Display Nuit Noire ME05, 22900 -> 229,00 €; 50983) vs `is_in_stock:false`, `"Lire la suite"` while already priced (e.g. 49532 ETB Nuit Noire ME05 79,90 €; 49546 Bundle 6 Boosters ME05 49,00 €; 48699 ETB Chaos Ascendant ME04).
- slug `precommande-pkm` in categories AND `is_in_stock` false -> Availability.COMING_SOON  (pre-order announced/priced but not orderable; note it may also be a sold-out pre-order — the API cannot distinguish; accept)
- slug `precommande-pkm` AND `is_in_stock` true -> Availability.PREORDER  (open, "Ajouter au panier")
- no pre-order category, `is_in_stock` true -> Availability.IN_STOCK
- no pre-order category, `is_in_stock` false -> Availability.OUT_OF_STOCK

**Orderability signal:** `item["is_in_stock"]` (cross-check `add_to_cart.text == "Ajouter au panier"`). No backorder use on this shop (`is_on_backorder` false for all 568 products). 3 variable products show "Choix des options" with `is_in_stock:false` — treat as OUT_OF_STOCK.

> Reserve `PREORDER` for orderable-now. A price alone does not mean open: 6 of the 14 pre-orders are priced but `is_in_stock:false`.

## Implementation notes / gotchas
- **Set `absence_means_unavailable = True` and `strict=True`** in `iter_products`: query A returns only in-stock items, so a sell-out removes a product from both A and (if older than the newest 100) B; absence is the signal (see `absence-flag-needs-hidden-stock` memory: on a strict-guarded fetch). The ~470 archive OOS items never enter state; fine. Use `allow_empty=False` for B (never empty); A may legitimately be empty -> `allow_empty=True`.
- **Truncation guard:** B is a fixed window of 100; it cannot truncate silently into a wrong answer, but if the shop adds >100 products in a hurry the oldest pre-order could scroll out and then be marked OUT_OF_STOCK via absence; unlikely (the shop adds ~25 products per year).
- **Singles / non-sealed:** category 48/264 contain no `cartes-a-l-unite` singles (those live in another branch of the tree, not under jcc-pokemon). They do contain some accessories (Ultra Pro Deck Box, Portfolios, plumier, decks World Championship) and 4 One Piece "Premium Card Collection" products tagged `accessoires` (all sold out). Yield everything; core filters/types them. Do not re-implement `is_target`.
- One Piece is entirely sold out today (68 of 69 OOS; the other is a "Choix des options" variable); 6 of them sit in the newest 100. Do not drop the 264 branch: a new OP display drop would appear in B/A.
- Do not use the `category=670` filter (returns 1/14). Don't rely on `_fields` with nested `images.src` (see memory note); `FIELDS` from the helper is safe.
- No `throttle_group` (own WordPress host behind Cloudflare, not Shopify). Standard per-host delay is enough; 2 requests/run.
- No impersonation needed (plain Firefox UA got 200 JSON); add `impersonate = "chrome"` only if 403 appears.
- Price: `prices.price` minor units, EUR, `currency_minor_unit` 2.
- Names contain flag emoji for language: 🇫🇷 (472 of 499 Pokémon), 🇨🇳 (21), 🇬🇧; consider `language_hint`/per-product `language="cn"` for 🇨🇳 / slug `chinese`.
- Approx sealed-product count visible: Pokémon 499 listed (30 in stock/orderable, 14 pre-order-tagged of which 8 orderable, rest are sold-out archive); One Piece 69 (0 orderable). Excluding accessories/decks roughly 450 Pokémon sealed + ~65 One Piece sealed listed.

## Suggested skeleton
```python
@register
class MgsShop(BaseScraper):
    name = "mgsshop"
    base_url = "https://mgs-shop.fr"
    absence_means_unavailable = True
    URL_IN_STOCK = base_url + "/wp-json/wc/store/v1/products?category=48,264&stock_status=instock&orderby=id&order=asc&per_page={page_size}&page={page}&_fields=" + woocommerce.FIELDS
    URL_NEWEST = base_url + "/wp-json/wc/store/v1/products?category=48,264&orderby=id&order=desc&per_page=100&page=1&_fields=" + woocommerce.FIELDS

    def fetch(self):
        seen = set()
        for tmpl, empty_ok in ((URL_IN_STOCK, True), (URL_NEWEST, False)):
            for item in iter_products(self, tmpl, strict=True, allow_empty=empty_ok, max_pages=...):  # B: page 1 only (template has page fixed, returns after 1 full page -> set max_pages=1 and tolerate the cap warning, or fetch B with self.get + json.loads + isinstance guard)
                cf = parse_common_fields(item, self)
                if not cf or cf.id in seen: continue
                seen.add(cf.id)
                preorder = "precommande-pkm" in cf.slugs
                in_stock = bool(item.get("is_in_stock"))
                avail = (PREORDER if in_stock else COMING_SOON) if preorder else (IN_STOCK if in_stock else OUT_OF_STOCK)
                yield Product(id=cf.id, name=cf.name, url=cf.url, price=cf.price, availability=avail,
                              image_url=cf.image_url, category=cf.category,
                              language="cn" if "chinese" in cf.slugs else None)
```
Note on B: `iter_products` with `max_pages=1` and a full page will log/raise the "hit the cap" failure (strict raises). Implementer should fetch B directly (`json.loads(self.get(url))` with the same non-JSON/non-array guards) or call `iter_products(..., strict=False, max_pages=1)`.

## Ready-to-go checklist for the implementation agent
- [ ] Add "mgsshop" to SITES in config.py
- [ ] Write sites/mgsshop.py per field mapping above (use scraper/woocommerce.py)
- [ ] Add tests/test_mgsshop.py asserting parse of fixtures/mgsshop_instock.json, mgsshop_newest.json, mgsshop_onepiece.json
- [ ] Verify: `.venv/bin/python run.py --site mgsshop --dry-run`
- [ ] Confirm pre-order states are split: `precommande-pkm` + OOS -> COMING_SOON, + in stock -> PREORDER (e.g. 49536 PREORDER, 49532 COMING_SOON)
- [ ] Confirm 2 requests per run (A one page + B one page), A/B deduped by id
- [ ] `absence_means_unavailable = True`; no `category=670` query

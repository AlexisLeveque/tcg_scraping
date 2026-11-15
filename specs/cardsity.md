# Site spec: cardsity

- **Base URL:** https://cardsity.com  (Shopify; vendor "Cardsity"/"CARDSITY"; French, EUR)
- **Listing URL(s):** Shopify collection JSON, all with `?limit=250`:
  1. `/collections/pokemon-produits-scelles/products.json` (390 products, 2 pages)
  2. `/collections/boosters/products.json` ("POKEMON Boosters", 229 products, 1 page)
  3. `/collections/one-piece-cg/products.json` ("ONE PIECE", 62 products, 1 page)
- **Rendering:** JSON API (Shopify `products.json`). No headless browser needed.
- **Client rung that works:** plain `curl` with a Firefox UA got **429** on two requests (18-byte body). `curl_cffi`
  `impersonate="chrome"` then returned 200 on all ~25 requests (spaced 3 s). The 429 was the TLS fingerprint, not
  volume (first request of the session). **Use `impersonate = "chrome"`** (mandatory for Shopify sites anyway).
- **robots.txt / rate limits:** `User-agent: *  Allow: /` plus the standard Shopify disallows. No crawl-delay.
  Standard Shopify per-IP throttling: set `throttle_group = "shopify"`.
- **Games covered & how distinguished:** by *collection*, not by field. `product_type` is `""` on every product.
  The store also sells MTG, Lorcana, Rise TCG, Yu-Gi-Oh, etc. (2,000+ products store-wide, 8+ pages of 250),
  so the root `/products.json` is the wrong listing.

## Pagination
`?limit=250&page=N`; stop when a page returns fewer than 250 products (use `scraper/shopify.py`
`iter_collection_products(self, handle)`, which already caps pages and guards non-JSON).
- `pokemon-produits-scelles`: page 1 = 250, page 2 = 140 -> stop.
- `boosters`: page 1 = 229 -> stop. **229 is close to the 250 cap**: it will need a 2nd page soon (loop handles it).
- `one-piece-cg`: page 1 = 62.
`/collections.json` counts agree (391 / 230 / 62).

## Request budget
- **Listings to fetch per run:** 3 collections: Pokémon sealed (2 pages), Pokémon boosters (1), One Piece (1).
- **Max page size used:** `limit=250` (Shopify hard cap, verified: 250 returned).
- **Estimated requests per run:** 2 + 1 + 1 = **4**. No discovery request (handles are fixed).
- **Redundant listings dropped:**
  - Store-wide `/products.json`: 2,000+ products over 8+ pages, mostly MTG/Lorcana/Rise/graded/singles.
  - `/collections/pokemon` (618 products, 3 pages): union of the two Pokémon collections plus ~25 non-sealed items
    (graded cards, promo cards, art books), and it omits 9 "Valisette" coffrets that are in
    `pokemon-produits-scelles`. Same 4-request cost, worse scope.
  - `nouveautes`, `nouveautes-1`, `re-stock`, `a-venir` (4 MTG items): subsets, no extra coverage.
  - `pokemon-cartes-a-lunite`, `carte-gradee-psa`, `cartes-gradees-sfg`, `boxbreak`: singles/graded/live breaks, out of scope.
- **Dedup note:** handles are fixed, not discovered. A product can still sit in two collections (212 of the 229
  `boosters` items are NOT in `pokemon-produits-scelles`, so overlap is small but real): dedupe by product `id`.

## Product container
Each element of the response's `["products"]` list. The fixture `fixtures/cardsity.json` is a trimmed sample:
`{"collections": {"pokemon-produits-scelles": [81 products], "boosters": [40], "one-piece-cg": [62]}}`
(each list is the raw Shopify product dicts; the sealed list includes the one multi-variant product).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "15777711980868" | via `parse_common_fields` |
| name | `p["title"]` | "Pokémon – Coffret Collection Premium – Métamorph – 30ème Anniversaire – en français" | |
| url | `{base}/products/{handle}` | https://cardsity.com/products/pokemon-coffret-collection-premium-metamorph-30eme-anniversaire-en-francais | |
| price | `variants[0].price` + " €" (or `cheapest_orderable_price`) | "99.00 €" | VAT-inclusive, see check 1 |
| release | none | None | no release date anywhere; `published_at` is the listing creation date, not a release date |
| availability | `variants[].available` | IN_STOCK / OUT_OF_STOCK | see mapping |
| image_url | `images[0].src` | https://cdn.shopify.com/s/files/1/0550/7101/5098/files/Cartes-a-collectionner-Pokemon-30A-Coffret-Premium-Metamorph-8-boosters.jpg?v=1794249250 | |
| category | game label (from the collection) + tag | "Pokémon Coffret Dresseur d'Elite" / "One Piece" | see below |

### The four requested checks
1. **VAT: prices are TTC, no client-side tax.** On the product page of the Métamorph coffret: JSON-LD
   `"price": "99.00","priceCurrency": "EUR"`, `og:price:amount 99,00`, cart JS `price":9900`; `products.json`
   `variants[0].price = "99.00"`. All equal. (`taxable: true` is just Shopify's flag.) Use the JSON price as is.
2. **Multi-variant:** 451 of 452 products in the three collections have one "Default Title" variant. The only
   exception is "Gift Box Soleil & Lune Eevee GX / EXCLU CHINE / Coffret en CHINOIS": 5 colour variants, all 199.90 €,
   all sold out. No booster-unit + display bundling. Still use `any(v.available)` for availability.
3. **Body language/date:** the body does not state `Langue :` (1 of 452 bodies mentions the word) nor a release date;
   bodies are empty or a short blurb. Language must come from the **title**: of 452 titles ~327 say FR/Français/VF,
   82 JP/Japonais, 49 EN/Anglais, 6 CN, 2 Korean, 215 say nothing. No per-collection `language_hint`: the sealed
   collection mixes FR/JP/EN/CN.
4. **Structured fields vs titles:** `product_type` is empty everywhere, `vendor` is only "Cardsity"/"CARDSITY". `tags`
   hold a product-type label (Boosters, Coffret Dresseur d'Elite, Coffret, Pokebox, Coffret Premium, Display Japonaise,
   Display Française, Duo Pack, Tri Pack, Tin Box, Blisters, Valisette...) and are empty for the One Piece collection.
   **Tags contradict titles**: "Display de 36 boosters - EV09 ... - FR" is tagged `Display Japonaise`; "Pokemon
   Display Mini Tin's 151 DESCELLÉ" is tagged "Coffret Dresseur d'Elite"; "Pokemon 30 ans - Coffret Figurine
   Mew" is tagged ETB. Tags are a type hint at best, never a language source; the title wins.

### Category (must carry game + type)
`category` feeds game detection and pack-count typing. Build it as `"<game label> <tag>"` where the game label comes
from the collection (`"Pokémon"` for the two Pokémon collections, `"One Piece"` for `one-piece-cg`) and the tag is
`tags[0]` when present. Never emit the bare tag. Caveat: skip the tags `Display Japonaise` / `Display Française`
(they contradict titles, and would inject a wrong language word); the title already says "Display".

## Availability mapping
Shopify `variants[].available` is the only stock signal.
- `any(available)` true -> Availability.IN_STOCK
- all false -> Availability.OUT_OF_STOCK
- COMING_SOON / PREORDER: **no pre-order tell exists in the feed.** No tag, product_type or handle marks a
  pre-order (the only titles with "Pré..." are two stale 2025 items, both `available:false`: "Coffret
  Super-Premium - PRE : EV08.5" 229.90 € and "EV8.5 - Coffret Rangement - FR Précommande" 60.00 €). The theme's
  settings do contain an "Article en précommande" badge ("sera expédié à sa date de sortie"), but what triggers it is
  not exposed in `products.json` (likely a metafield). Nothing to map: do not invent COMING_SOON.
  Optional safety net: a title matching `précommande|pre-?order` with `available` true -> PREORDER (none today).

**Orderability signal:** `variants[].available`.

> ⚠️ Cardsity is a reseller listing mostly already-released stock; 130 of 250 sampled products are
> `available:false` but stay listed, so sold-out items are visible and **`absence_means_unavailable` must NOT be set**.
> A restock shows as OUT_OF_STOCK -> IN_STOCK (BACK_IN_STOCK). Brand-new OP17 items (Display, Booster, Blister,
> Double Pack) are all `available:false` today; they may be pending, but the feed cannot say so, so they stay
> OUT_OF_STOCK. The PREORDER_OPEN flip is not available on this site.

## Scope-outs (sealed only)
- **Graded cards:** 7 One Piece titles start "Carte gradée : ..." inside `one-piece-cg` (tags empty). Drop them
  with `filters.is_card_product(title)` and/or a `Carte gradée` title prefix. `pokemon-produits-scelles` and `boosters`
  contain 0 graded cards.
- Singles, promo cards, art books, boxbreaks live in other collections that are not fetched. The 55 non-graded items of
  `one-piece-cg` are all sealed (decks, boosters, displays, blisters, double packs, gift/premium sets).
- Loose "Booster illustration ... non pesé non trié" packs in `boosters` are sealed boosters: in scope.

## Implementation notes / gotchas
- `impersonate = "chrome"` and `throttle_group = "shopify"` (CI test enforces the latter).
- Dedupe by `id` across collections; prices come out as "99.00 €".
- Do not re-implement `is_target`: yield everything the three collections give (minus graded cards).

## Suggested skeleton
```python
@register
class Cardsity(BaseScraper):
    name = "cardsity"; base_url = "https://cardsity.com"
    impersonate = "chrome"; throttle_group = "shopify"
    COLLECTIONS = (("pokemon-produits-scelles", "Pokémon"), ("boosters", "Pokémon"), ("one-piece-cg", "One Piece"))
    def fetch(self):
        seen = set()
        for handle, game in self.COLLECTIONS:
            for p in iter_collection_products(self, handle):
                f = parse_common_fields(p, self.base_url)
                if not f or f.id in seen or is_card_product(f.title):   # graded cards
                    continue
                seen.add(f.id)
                variants = p["variants"]
                avail = IN_STOCK if any(v.get("available") for v in variants) else OUT_OF_STOCK
                tag = next(iter(p.get("tags") or []), "")
                if tag.startswith("Display "): tag = ""        # contradicts title language
                yield Product(id=f.id, name=f.title, url=f.url,
                              price=cheapest_orderable_price(variants) or f.price,
                              availability=avail, image_url=f.image_url,
                              category=f"{game} {tag}".strip())
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "cardsity" to SITES in config.py
- [ ] Write sites/cardsity.py per field mapping above (3 collections, dedupe by id, drop graded cards)
- [ ] Add tests/test_cardsity.py asserting parse of fixtures/cardsity.json (`fixture["collections"][handle]`)
- [ ] Verify: `.venv/bin/python run.py --site cardsity --dry-run` (expect 4 requests, ~450 sealed products)
- [ ] Availability is IN_STOCK/OUT_OF_STOCK only (no pre-order tell found; say so in the PR)
- [ ] Confirm per-run request count is 4 and that `boosters` (229/250) paginates if it passes 250

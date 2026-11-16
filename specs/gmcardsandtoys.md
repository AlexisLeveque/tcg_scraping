# Site spec: gmcardsandtoys

- **Base URL:** https://gmcardsandtoys.com  (storefront also served under `/fr-fr/...`)
- **Listing URL(s):** `https://gmcardsandtoys.com/products.json?limit=250` (store-wide root feed)
- **Rendering:** JSON API (Shopify `products.json`); no HTML needed
- **robots.txt / rate limits:** Shopify default; `Allow: /`, no crawl-delay, sitemap at /sitemap.xml. **Rate-limit tell:** a plain client (curl, Firefox UA) got `429` with the literal body `local_rate_limited` on the first two requests (root and /fr-fr products.json). `curl_cffi impersonate="chrome"` returned 200 on every request (spaced >=4 s). **Rung that works: `impersonate = "chrome"`** (already the rule for every Shopify site). Plain was not retried after a pause, so treat it as failing.
- **Games covered & how distinguished:** Pokémon + Lorcana + accessories on one store-wide feed. **There is no One Piece product in the catalogue** (grep of titles and bodies: zero hits). Game appears only in titles/tags, so `category` must carry it (see notes).

## Pagination
`/products.json?limit=250&page=N`; 71 products total, so page 1 is short (<250) and is the last. Use `scraper.shopify.iter_collection_products(self)`, which stops on a short page: exactly 1 request.

## Request budget
- **Listings to fetch per run:** 1 (root `/products.json`)
- **Max page size used:** `limit=250` (Shopify cap)
- **Estimated requests per run:** 1 listing x 1 page = **1**
- **Redundant listings dropped:** `/fr-fr/products.json` (identical response: 89,811 bytes both, same price 69.00 EUR); `/collections/pokemon/products.json` (51 items, strict subset); `/collections/chiques` (the "Précommandes" nav target) returns 0 products; the `/collections/chiques/PRECO` tag page is HTML-only and listed no products.
- **Dedup note:** no dynamically-discovered URLs.

## Product container
JSON: `response["products"][i]`; 71 products in `fixtures/gmcardsandtoys.json` (saved via curl_cffi chrome).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---|---|---|---|
| id | `str(p["id"])` | "10884410999130" | numeric id. Do NOT use handle (frozen slug, wrong) |
| name | `p["title"]` | "EV6 - Mascarade Crépusculaire - ETB - FRANCAIS" | |
| url | `{base}/products/{handle}` (`parse_common_fields`) | https://gmcardsandtoys.com/products/ev6-mascarade-crepusculaire-etb-francais | root path is fine |
| price | `variants[0].price` | "69.00" -> "69,00 €" | single variant on all 71, so safe; `cheapest_orderable_price` is fine too |
| release | none | None | no structured date; body_html empty; some handles end in a date but handles are stale, don't parse |
| availability | derived | | see below |
| image_url | `images[0].src` | | all 71 have images |
| category | derived in plugin | "Pokémon Display" | MUST contain the game |

## Checks requested
1. **VAT / currency:** EUR everywhere (`Shopify.currency.active = "EUR"`, `priceCurrency EUR`). `taxable = true` on all 71. Storefront page `/fr-fr/products/ev6-mascarade-crepusculaire-etb-francais` shows `og:price:amount = 69,00` and JSON-LD price 69.00 = the products.json value, so **the feed price is the TTC shelf price; no adjustment**. Root and `/fr-fr` feeds are identical: read the root.
2. **Multi-variant:** none. Every product has exactly 1 variant ("Default Title"). Booster / bundle / display / caisse are separate products. `compare_at_price` unused.
3. **Body text:** `body_html` is empty on nearly all products; no language labels, no release dates, no stale pre-order banners. "Précommandes" appears only in the HTML nav (link to tag `PRECO`), never in JSON. Stray body lines ("Achat de 12 : Caisse scellée", "Si prise de 3 Duo -> caisse scellée") are irrelevant.
4. **Structured fields vs titles:** `product_type` empty on all; `vendor` always "GM Cards & Toys" (useless). `tags` is one of `Articles scellés`, `Accessoires`, `LORCANA`, `defaut` (damaged), or empty (1 sealed ETB: "EB6 - Règne de Glace - ETB sous plexi mou"). Tags are reliable for accessory / Lorcana / damaged, but `Articles scellés` also covers English Harry Potter displays, and the empty-tag item is genuine sealed. Use titles for game/language/type. **Handles are frozen and contradict titles**: handle `me5-nuit-noire-display-francais-17-07-26` is the *Bundle*; `me5-nuit-noire-etb-francais-17-07-26-cop…` is the *Display*; `me5-nuit-noire-caisse-scellee-de-12-trip…` is "Coffret Méga Amphinobi". Trust the title, never the handle.

## Availability mapping
There is **no pre-order currently visible**: no product has a "précommande" tag/title/body, and the PRECO tag page lists nothing. The only hint is the nav link "Précommandes" -> tag `PRECO`, so a future pre-order would carry tag `PRECO` (compare case-insensitively). One product has a leftover handle `preco` (DUO Pokébox Méga-Ectoplasma ET Méga-Mélodelfe, available=true, button "Ajouter au panier", no PRECO tag): handle is a frozen slug, not a tell.
- tag `PRECO` and all variants `available == false` -> Availability.COMING_SOON
- tag `PRECO` and any variant `available == true` -> Availability.PREORDER
- no PRECO tag, `available == true` -> IN_STOCK
- no PRECO tag, `available == false` -> OUT_OF_STOCK

**Orderability signal:** Shopify variant `available`. Sold-out items stay in products.json with `available:false` (22 of 71), so absence is not a sell-out signal: leave `absence_means_unavailable` unset.

> ⚠️ Reserve `PREORDER` for orderable-now pre-orders; a PRECO product with `available:false` is `COMING_SOON` so the COMING_SOON -> PREORDER flip fires `PREORDER_OPEN`. The PRECO path has zero live examples; test it with a synthetic product.

## Implementation notes / gotchas
- `throttle_group = "shopify"`, `impersonate = "chrome"` (plain 429'd immediately).
- **Scope out:** tag `Accessoires` (9: sleeves, toploaders, acrylic protections), tag `defaut` (4 damaged, titles start "AVEC DEFAUT"/"AVEC PETIT DEFAUT"), tag `LORCANA` (6; the core would drop them anyway), and titles containing "Harry Potter" (2 English displays, not Pokémon). These are class-scoping filters, not target decisions.
- **Game/category:** titles rarely say "Pokémon" ("ME5 - Nuit Noire - Display - FRANCAIS", "UPC Sulfura - FRANCAIS", "Coffret partenaires série 2"); a category without the game would make `filters.is_target` drop them (the kairyu failure). Set `category = "Pokémon"` plus the type word from the title ("Pokémon Display", "Pokémon ETB", "Pokémon Bundle", ...), so both game detection and pack-count typing see it. Check the suggested mapping against both consumers when implementing.
- **Language:** titles end "- FRANCAIS" / ": FRANCAIS"; prefix `ANGLAIS` = English (ME5 and EV8 displays): set `language="en"` for those, FR otherwise.
- Prices run far above retail for collectables (UPC/ETB "sous plexi" 479-1449 EUR, "Ensemble de 2" 250 EUR); just prices.
- A fully sealed catalogue with zero pre-orders is normal here: judge coverage by the tracked count (~23 sealed Pokémon expected), not fetched (71).

## Suggested skeleton
```python
@register
class GmCardsAndToys(BaseScraper):
    name = "gmcardsandtoys"
    base_url = "https://gmcardsandtoys.com"
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self):
        for p in iter_collection_products(self):          # root /products.json?limit=250, 1 page
            tags = {t.lower() for t in p.get("tags", [])}
            if tags & {"accessoires", "defaut", "lorcana"}: continue
            if "harry potter" in p["title"].lower(): continue
            f = parse_common_fields(p, self.base_url)
            if f is None: continue
            available = any(v.get("available") for v in p["variants"])
            if "preco" in tags:
                av = PREORDER if available else COMING_SOON
            else:
                av = IN_STOCK if available else OUT_OF_STOCK
            yield Product(id=..., name=p["title"], url=f.url, price=cheapest_orderable_price(p["variants"]),
                          availability=av, image_url=..., category="Pokémon " + type_from_title(p["title"]),
                          language="en" if p["title"].upper().startswith("ANGLAIS") else None)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "gmcardsandtoys" to SITES in config.py
- [ ] Write sites/gmcardsandtoys.py per field mapping above
- [ ] Add tests/test_gmcardsandtoys.py asserting parse of fixtures/gmcardsandtoys.json (71 in; no accessories/Lorcana/defaut/Harry Potter out; synthetic PRECO test)
- [ ] Verify: `.venv/bin/python run.py --site gmcardsandtoys --dry-run`
- [ ] Confirm pre-order states are split (PRECO + unavailable -> COMING_SOON, PRECO + available -> PREORDER)
- [ ] Confirm exactly 1 request per run, throttle_group + impersonate set

# Site spec: japanresell

- **Base URL:** https://japanresell.fr
- **Listing URL(s):** two Shopify collections, JSON API:
  - `https://japanresell.fr/collections/pokemon/products.json?limit=250`
  - `https://japanresell.fr/collections/one-piece-card-game/products.json?limit=250`
- **Rendering:** JSON API (Shopify `products.json`), no JS needed.
- **robots.txt / rate limits:** `Crawl-delay: 10`. Disallows `/*?*page=` (so `products.json?...&page=N` is technically disallowed — information, not a veto; we never need page 2, see below), `/search`, `/cart`, etc. `/collections/` and `/products/` are explicitly allowed. **Rate limit observed:** my very first plain-`curl` request to `/products.json?limit=250` and a second one 6 s later got `429 local_rate_limited` (`retry-after: 60`, `server: cloudflare`) while `/collections.json` answered 200 in between. After a 75 s idle, `curl_cffi impersonate="chrome"` got 200 and all ~9 later requests (spaced >=10 s) were 200. I did not test plain `requests` separately after the pause, so I cannot prove it is the fingerprint rather than the burst; follow the project rule and use `impersonate = "chrome"` (mandatory for Shopify anyway). Keep requests few; the shop's limiter bites quickly.
- **Games covered & how distinguished:** Pokémon and One Piece (also Union Arena, Yu-Gi-Oh, Riftbound, Weiss etc. as "Autres TCG", plus manga/magazines/artbooks/video games — all out of scope). Game is in the **title** (`Display Pokémon …`, `Display One Piece Card Game …`) and in the collection; `product_type` is `TCG - Scellé` for sealed in both games, so it carries type but **not** game — build `category` from the collection + product_type (see mapping).
- **Rung that worked:** curl_cffi `impersonate="chrome"` (rung 2). Plain browser-header curl hit the 429 above (burst, cause unproven). No Cloudflare challenge, no captcha.

## Pagination
None needed. `limit=250` is Shopify's cap. Measured: `pokemon` returns **89** products (page 2 `?page=2` → `{"products":[]}`), `one-piece-card-game` returns **40**. Both are < 250, so the shared guarded loop stops after page 1 with no extra confirm request. (`collections.json` reports `products_count` 775 for `pokemon` — that number is not what the JSON endpoint serves; trust the endpoint: 89. The extra ones are presumably the hidden B2B catalogue, see gotchas.)

## Request budget
- **Listings to fetch per run:** 2 collections (`pokemon`, `one-piece-card-game`), each `limit=250`, page 1 only.
- **Max page size used:** `limit=250` (Shopify hard cap); real sizes 89 and 40.
- **Estimated requests per run:** 2 listings × 1 page = **2** (+ the 2.0 s shopify throttle-group gap ≈ 4 s wall).
- **Redundant listings dropped:**
  - Root `/products.json`: **do not use.** It mixes the whole catalogue (manga, magazines, artbooks, ~1000+ products, several 250-pages) and, critically, the **`btob` wholesale duplicates** (48 of 250 on page 1; same titles as the consumer display at a lower B2B price, e.g. M6a display 155.00 vs 209.90, `handle` without the consumer slug, vendor "The Pokémon Company", tag `btob`). Root order is not id-desc or newest-first either, so `head_only=True, max_pages=1` on the root would be neither complete nor safe. I measured 8 sealed in root page 1; every one except a Dragon Ball Super item was already in the two collections (the 42 other collection sealed items were not on root page 1).
  - `/collections/pokemon-chinois` (37 per the index, 13 served): subset of `pokemon` for the sealed Chinese displays (checked: all 3 sealed are in `pokemon`; the only non-overlap is a goodies porte-cartes).
  - `/collections/nouveautes` (33): all sealed items in it are already in the two collections except nothing new; skip. (It is a good *cheap alternative* only as a head probe; not needed at 2 requests.)
  - `union-arena`, `cartes`, `cartes-gradees-psa`, `cartes-a-lunite*`, `catalogue-revendeur`: out of scope (other game / singles / graded / B2B).
- **Dedup note:** dedupe by product `id` across the two collections: 5 products (accessories, magazines, a Luffy single) appear in both. No dynamic URL discovery is needed (handles are hardcoded).

## Product container
Selector: JSON `response["products"][]`, one per product (89 + 40 in the fixtures). Use `scraper.shopify.iter_collection_products(self, "pokemon")` / `("one-piece-card-game")` — **verify the helper's signature** in `scraper/shopify.py` (it takes the collection handle) and that it does not request a second page when the first is short.

Fixtures: `fixtures/japanresell.json` = `/collections/pokemon/products.json?limit=250` (89 products); `fixtures/japanresell_one-piece-card-game.json` = the One Piece one (40 products). Saved raw, 2026-11-16.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "16076919472462" | stable numeric; dedup across both collections |
| name | `p["title"]` | "Display Pokémon MEGA Evolution - 30 ans 30th Celebration M6a" | no brand suffix to strip |
| url | `https://japanresell.fr/products/<handle>` | `…/products/display-pokemon-mega-evolution-30th-anmiversary-m6a` | `parse_common_fields` |
| price | variant price + " €" (see multi-variant) | "209.90 €" | TTC, matches storefront (see VAT) |
| release | body text `Précommande : expédition à partir du lundi 21/09` only when present; else None | None / "21/09" | stale — see below; optional |
| availability | derived | IN_STOCK | see below |
| image_url | `images[0].src` | `https://cdn.shopify.com/s/files/1/0540/9777/2741/files/display-pokemon-mega-evolution-30-ans-30th-celebration-m6a-japanresell-6094859.webp?v=…` | |
| category | `"<Game> <type>"` built from the collection/title game + `product_type` | "Pokémon TCG - Scellé" / "One Piece Card Game TCG - Scellé" | **must carry game + type.** `product_type` alone ("TCG - Scellé") has no game, so `filters.is_target` would drop it; and "Scellé" is not a pack-count type word. Better: use the title's lead noun (`Display`, `Coffret`, `Deck`, `Booster`) + game, as sakuro does: lead segment of the title ("Display Pokémon", "Display One Piece Card Game"). Check both consumers (game detection and pack-count typing) with a dry-run. Titles already contain the game for nearly all sealed items; a few don't ("Deck Build Box Scarlet & Violet - Ancient Koraidon ex", "Start Deck Fighting Collidon…", "ONE PIECE x ROUND 1 - Booster Promotionnel") so prefix the game from the collection handle when absent. |
| language | the product itself: JP by default (body "Version Japonaise"); title/body say "Version Chinoise"/"- CBB5C - Version Chinoise" (Chinese Gem Pack / Collect 151 Journey displays), and one OP display is **English**: "One Piece Display OP15 Adventure on Kami’s Island – Boite de 24 boosters EN" | | set `Product.language`: "cn" when title/body has "Chinoise", "en" when the title has `EN`/"Anglaise", else "jp". Otherwise JP imports read as French by default. |

## Multi-variant products (Shrink / No Shrink)
13 of 89 `pokemon` products have **2 variants**: `Avec Plastique (Shrink)` / `Sans Plastique (No Shrink)` (or `Shrink` / `No Shrink`). They are the **same display**, no-shrink ~5–10 € cheaper; the title names the product, not the variant. They fold neither booster/case nor damaged items. Stock differs per variant (e.g. Mega Symphonia M1S: Shrink `available:false` @ 89.90, No Shrink `available:true` @ 84.90; Mega Brave M1L both available 109.90 / 104.90). Never read `variants[0]`: use `any(v["available"])` for orderability and `cheapest_orderable_price(variants)` for the price (the Shrink variant is listed first and can be the sold-out one). Other multi-variant items are out of scope (a Weekly Shonen Jump magazine has 3).

## VAT
Compared on `/products/display-pokemon-mega-evolution-30th-anmiversary-m6a`: feed `variants[0].price` = `"209.90"`, `taxable: true`; storefront page shows `209,90` (page JSON `"price":20990`, JSON-LD `209.90`). **Feed price = storefront price, no VAT adjustment.** Graded cards are `taxable:false` + tag `TVASM` (TVA sur marge) — out of scope anyway.

## Availability mapping
Sold-out products stay listed (`available:false`), so `absence_means_unavailable` stays False.
- `any(variant.available)` true → `Availability.IN_STOCK`
- all variants `available:false` → `Availability.OUT_OF_STOCK`
- **No structured pre-order signal exists.** No pre-order tag (one stray tag `Préco Amazon Jap` was seen on a non-sealed item), no `Preorder` product_type, no price-less state. The shop stocks imports it already holds; items are listed priced and `available:true`. The only pre-order wording is in the title (`(Précommande)`) or free-text body, and it is **stale or contradictory**:
  - M6a display: body still says "Précommande : expédition à partir du lundi 21/09" two months after 21/09 (feed `available:true`, in stock).
  - One Piece Day 2026 Premium Card Collection: title `(Précommande)`, body "La période de précommande est terminée", `available:false`.
  - OP promo bundle "(+ Saikyo Jump 5, 2026)": body "Précommande, réception … Mi-Septembre 2026", `available:true`.
  - Pokémon "Set Complet 9 Coffrets First Partners": body mentions "loteries de précommande organisées au Japon" (a sentence about Japan, not this shop).
  → Do **not** key on the word "précommande". Default is IN_STOCK/OUT_OF_STOCK only (like sakuro): a restock reads `BACK_IN_STOCK`, a first listing reads `NEW`.
  - *Optional refinement (cheap, only if the owner wants it):* in the body, a `Précommande` sentence with a **parseable future ship date** (`expédition à partir du … DD/MM`, month names + year) AND `available:true` → `PREORDER`; if the date is past, ignore. At recon time none qualifies (all stale), so it would currently yield zero PREORDERs. Never emit `COMING_SOON` (no signal for "announced, not yet orderable"; an `available:false` item is just OUT_OF_STOCK or a finished pre-order).

**Orderability signal:** Shopify variant `available` (any variant).

> Reserve `PREORDER` for orderable pre-orders only; with no reliable tell, this site emits IN_STOCK / OUT_OF_STOCK, so the `COMING_SOON -> PREORDER` flip cannot fire here (accepted, same as sakuro).

## Structured fields vs titles
- `product_type` is **reliable for class**: `TCG - Scellé` (sealed), `TCG - Carte gradée`, `TCG - Carte à l'unité`, `Accessoire`, `Magazine`, `Artbook`, `Goodies`, `Figurine`, `Peluche`, `Jeu vidéo`… but it **misfiles**: "Coffret Pokémon Porte-Clés Cadre Surprise" = `Goodies` (genuinely a promo-card goodies, fine to drop? it contains 1 promo card; borderline), "Peluche Agnome Palm Series" = `Figurine`, two magazines have `''`. `TCG - Scellé` itself is contaminated by non-TCG: `Booster Pokémon Case - Set de 2` (storage protection, 9.90 €, duplicated twice with different ids), magazines with bonus decks ("CHOPPER's 1 (Carte PROMO…)" 29.90 €, a Shueisha magazine typed `TCG - Scellé`).
- `tags` are almost empty (18 `TVASM`, a few accessory tags) — useless for game or state. **Tag `btob`** marks the wholesale duplicates (root only).
- `vendor`: `The Pokémon Company` / `Bandai` / `Nintendo`… correct for sealed; `JapanResell` for own-branded items.
- Titles carry the game and set code (`M6a`, `[OP-10]`, `(sv7)`). Title typos exist (one OP-14 listing's handle says op-16; Gem Pack Vol.5 title vs body "Vol.3"), so prefer the title for name, don't derive ids from it.

## Duplicate listings
The triage's duplicate M6a display = the **`btob` B2B twin** (root only, 155.00 €, id 16076933923150) vs the consumer product (209.90 €, id 16076919472462). Fetching the two collections returns only the consumer one: **0** `btob` in either fixture. True duplicates inside the collections: `Booster Pokémon Case - Set de 2` ×2 (two ids, two different case sizes — distinct SKUs, accessory, scope out) and four Guidebook pairs (out of scope). No true duplicate sealed titles.

## Body text
Stored in `body_html` as clean per-product copy ("Version Japonaise. Contenu : 1 display = 30 boosters"), **no footer boilerplate** mentioning précommande on every product. Release dates are only present as the ad-hoc "expédition à partir du …" line or in artbook/magazine text. Don't scrape release from body unless implementing the optional pre-order refinement; `release=None` is fine.

## Scope-outs (single/graded/accessories)
Plugin-side, drop by **`product_type`**, not by title: keep only `product_type == "TCG - Scellé"`; then drop the contaminants by lead noun: `Booster Pokémon Case`, and magazine-type items with a TCG bonus (title matches `Jump|Magazine|CoroCoro|CoroCiao|Fan \d|\bWSJ\b|Weekly`; the shop types some of them `TCG - Scellé`: "ONE PIECE CHOPPER’s 1", "Starter Deck Ace & Sabo & Luffy (WSJ 4-5, 2026)" is a real sealed deck sold via the magazine — keep it). Singles (`TCG - Carte à l'unité`, `Carte One Piece Luffy …`) and graded cards (`TCG - Carte gradée`, "Carte Pokémon PSA 10 …"), accessories (binders, sleeves, top loaders, acrylic protections), magazines, artbooks, plush, figures, video games are all dropped by the product_type gate (never re-implement `is_target`). Current sealed count passing: 33 (`pokemon`, a few non-TCG) + 16 (`one-piece-card-game`).

## Implementation notes / gotchas
- Set `throttle_group = "shopify"` and `impersonate = "chrome"`.
- Do NOT use root `/products.json`: the `btob` wholesale duplicates (48/250 on page 1) would alert at B2B prices as separate products and as price "drops".
- `collections.json` `products_count` (Pokémon 775, One Piece Card Game 178) overstates what the product endpoints serve (89 / 40): hidden/B2B members. Trust the endpoint.
- Imports sold in the shop are mostly JP; Chinese displays and one English OP15 display exist (see language). The English display is `EN` in the title, not `Version Anglaise`-only.
- The shop's catalogue is small and stable (updated_at bumps for every product on every deploy — `updated_at` 2026-11-16 on all — so do not use it for change detection).
- Chinese sealed items have `Version Chinoise` in title/body; Pokémon `Gem Pack Vol.5` title vs body "Vol.3" mismatch — don't parse body for set.
- `compare_at_price` appears occasionally (OP-10: price 89.90, compare_at 69.90 — lower than price; ignore).
- No `Retry-After` handling needed (the project ignores it): if a 429 comes, cron retries in 5 minutes.

## Suggested skeleton
```python
@register
class JapanResell(BaseScraper):
    name = "japanresell"
    base_url = "https://japanresell.fr"
    throttle_group = "shopify"
    impersonate = "chrome"
    COLLECTIONS = ("pokemon", "one-piece-card-game")   # 2 requests/run

    def fetch(self):
        seen = set()
        for handle in self.COLLECTIONS:
            for p in iter_collection_products(self, handle):     # page 1 only in practice
                if p.get("product_type") != "TCG - Scellé" or "btob" in (p.get("tags") or []):
                    continue
                product = self._parse_product(p, handle)
                if product and product.id not in seen:
                    seen.add(product.id); yield product

    def _parse_product(self, p, handle):
        f = parse_common_fields(p, self.base_url)   # then override price/available using all variants
        available = any(v.get("available") for v in p["variants"])
        price = cheapest_orderable_price(p["variants"])
        # category: lead noun of title + game (prefix game from handle if title lacks it)
        # language: "cn" if "Chinoise" in title/body, "en" if title has EN/Anglaise, else "jp"
        # availability: IN_STOCK if available else OUT_OF_STOCK   (no pre-order tell)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "japanresell" to SITES in config.py
- [ ] Write sites/japanresell.py per field mapping above (`throttle_group="shopify"`, `impersonate="chrome"`)
- [ ] Add tests/test_japanresell.py asserting parse of fixtures/japanresell.json and fixtures/japanresell_one-piece-card-game.json (sealed count after scope-out, shrink/no-shrink price = cheapest orderable, M1S shrink OOS but no-shrink in stock → IN_STOCK at 84.90 €, language cn/en cases, no `btob`)
- [ ] Verify: `.venv/bin/python run.py --site japanresell --dry-run` — tracked count vs ~49 sealed fetched
- [ ] Confirm availability is IN_STOCK/OUT_OF_STOCK only (no structured pre-order tell; do not trust "précommande" text) — or, if the optional refinement is built, only a future-dated "expédition à partir du" with `available:true` → PREORDER
- [ ] Confirm the per-run request count = 2 (two collections, page 1 each, short page stops the loop)

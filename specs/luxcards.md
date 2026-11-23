# Site spec: luxcards

- **Base URL:** https://luxcards.lu  (Luxembourg, Shopify, shop currency EUR, `Shopify.country = "LU"`)
- **Listing URL(s):** `https://luxcards.lu/products.json?limit=250` (whole store: 63 products; no collection needed)
- **Rendering:** JSON API (Shopify `products.json`)
- **robots.txt / rate limits:** standard Shopify robots (`Allow: /`, no crawl-delay). The very first plain-`curl` request (Firefox UA) answered **429 `local_rate_limited`**; ~45 s later a `curl_cffi impersonate="chrome"` request got **200**. Cannot tell whether the TLS fingerprint or the shared-IP penalty decided it (production cron shares the IP) -> set `impersonate = "chrome"` (mandatory for Shopify sites anyway) and `throttle_group = "shopify"`. Rung that worked: `curl_cffi` chrome. Plain `requests` untested after the 429 (deliberately, to avoid probing a limited IP).
- **Games covered & how distinguished:** tags. Every product carries exactly one of tag `Pokemon` (39) or `OP` (24) (verified partition 39+24=63). All 63 also carry tag `Scellé`.

## Pagination
One page: 63 products < 250. Use `shopify.iter_collection_products(self)` (no handle -> root `/products.json`); a short page ends the loop, so no extra request.

## Request budget
- **Listings to fetch per run:** 1 (root `/products.json`).
- **Max page size used:** `limit=250` (Shopify cap).
- **Estimated requests per run:** 1 listing x 1 page = **1**.
- **Redundant listings dropped:** per-collection feeds (not needed, store is tiny).
- **Dedup note:** no dynamic discovery.

## Product container
JSON: `response["products"][]` (63 in fixture `fixtures/luxcards.json`).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---|---|---|---|
| id | `str(p["id"])` | "16217289392462" | |
| name | `title` | "OP-17 The World’s Strongest Warriors - Booster Box" | |
| url | `https://luxcards.lu/products/<handle>` | | via `parse_common_fields` |
| price | variant price + " €" | "94.90 €" | EUR, VAT included (see 1). Multi-variant: `cheapest_orderable_price` |
| release | none in JSON | None | body has no date; `published_at` is the listing date, not release - do not use |
| availability | derived | OUT_OF_STOCK (all 63 today) | see below |
| image_url | `images[0].src` | | |
| category | see below | "One Piece Booster Box" | game + type |

### category (must carry game + type)
`f"{game_label} {product_type}"`, game_label from tags: `OP` -> "One Piece", `Pokemon` -> "Pokémon"; `product_type` is the shop's (`Booster Box` | `Booster` | `Coffret`). E.g. "One Piece Booster Box", "Pokémon Coffret". Do not drop the game (`OP` alone is not a game keyword and filters.is_target would drop it).

## 1. VAT / currency
Storefront page of `op-17-...` shows "Prix habituel €94,90 EUR" and its embedded Shopify data says `amount 94.9, EUR`; `products.json` price is `94.90`, variant `taxable: false` on all products. JSON price **equals** the displayed price: **no VAT to add** (17% Luxembourg VAT already inside the price). Currency EUR -> "94.90 €".

## 2. Multi-variant products
53 single-variant (`Default Title`), 10 two-variant, all Booster Boxes: **"Avec Shrink" / "Sans Shrink"** (same box, shrink-wrapped or not). Prices are equal for most; `m2a-mega-dream-ex-booster-box` differs (109.90 avec / 119.90 sans). No folding of booster/display/case/damaged SKUs. The product is the box either way: use `any(v.available)` and `cheapest_orderable_price(variants)`; since everything is sold out today check that the helper still returns a price when nothing is orderable, otherwise fall back to the min variant price so OUT_OF_STOCK items keep a price.

## 3. Body text
`body_html` is plain French prose ("Découvrez la Booster Box Pokémon M6 Storm Emeralda (japonais) ... Chaque boîte contient 30 boosters, et chaque booster renferme 5 cartes"): language in parentheses "(japonais)" / "(coréen)", pack count stated. **No** release date, no pre-order banner, no footer boilerplate; a regex for précommande/pre-order matches 0 of 63 bodies. Nothing stale, but also **no pre-order wording to key on**.

## 4. Structured fields vs titles
- `vendor` = "LuxCards" for all (useless).
- `product_type`: `Booster Box` (49), `Booster` (9, a single pack at 3-10 €), `Coffret` (5). Reliable for the sealed class **except** `carte-promo-natsukomi-2026-one-piece-metakira-lu` ("Carte Promo One Piece Natsukomi 2026 - Metakira Luffy Pastèque", 49.90 €), typed `Booster Box` but a single promo card -> exclude (title starts "Carte Promo").
- Tags: `JP` (50) / `KR` (13) = language, reliable and agree with the body; `Pokemon`/`OP` = game; set-code tags (`SV`, `MEGA`, `M1L`...) are loose. KR titles say "Coréen", JP titles say nothing -> set `Product.language` ("jp"/"kr") from the tag or JP items read as French (cf. memory "Import regex missing Korean").
- Tag `Promo` on 5 Coffrets (Coffret Premium Mentali & Noctali 30 ans, Pokémon Center Fukuoka/Tohoku/Hiroshima Special Box, Eevee Heroes Gym Box Set at **1500 €**): real sealed products, keep.

## 5. "Booster Box"
English for a **display** (24 boosters OP, 30 boosters Pokémon JP per body text). Typing must read it as DISPLAY, not a single booster. The 9 `Booster` products (titles ending "- Booster", 3-10 €) are single packs, not displays. Coffrets have no pack count.

## Availability mapping
Evidence: **all 63 products, all variants `available: false`** on 2026-11-16 (the storefront page shows "Épuisé"). The shop keeps sold-out items listed (OP-01 at 180 €, OP-05 at 190 €), so absence is NOT a signal: do **not** set `absence_means_unavailable`.
- `available` false -> OUT_OF_STOCK
- `available` true -> IN_STOCK
- Pre-order tell: **none observable** (no tag, body text, handle or product_type mentions pre-order; the newest listings m6 / OP-17 / the 30 ans coffret, published 2026-11-02, show sold out, not pre-order). Do not invent states. If the shop later adds a `Précommande`/`Preorder` tag or wording, add a defensive rule (case-insensitive `pré-?commande|pre-?order` on tags/title): marker + `available:false` -> COMING_SOON, marker + `available:true` -> PREORDER.

**Orderability signal:** `any(variant["available"])`.

> Reserve `PREORDER` for pre-orders you can actually order now; a pending one is `COMING_SOON` (the engine fires PREORDER_OPEN only on COMING_SOON -> PREORDER). Today there is no pre-order at all; restocks will fire BACK_IN_STOCK.

## Implementation notes / gotchas
- Sealed only. Skip the Natsukomi promo card; everything else is sealed (all tagged `Scellé`). No singles/accessories in the catalogue today.
- `throttle_group = "shopify"`, `impersonate = "chrome"`.
- Titles use curly apostrophes; set codes embedded ("OP-17", "EB-04", "SV3", "S6A"). IDs stable.
- Whole catalogue is currently out of stock; this is a restock-watch site, so BACK_IN_STOCK is the event to test.

## Suggested skeleton
```
@register
class LuxcardsScraper(BaseScraper):
    name = "luxcards"; base_url = "https://luxcards.lu"
    throttle_group = "shopify"; impersonate = "chrome"
    def fetch(self):
        for p in iter_collection_products(self):
            f = parse_common_fields(p, self.base_url)
            if not f or f.title.startswith("Carte Promo"): continue
            tags = set(p["tags"])
            game = "One Piece" if "OP" in tags else "Pokémon" if "Pokemon" in tags else ""
            vs = p["variants"]; available = any(v.get("available") for v in vs)
            price = cheapest_orderable_price(vs) or f.price
            category = f"{game} {p['product_type']}".strip()
            language = "kr" if "KR" in tags else "jp" if "JP" in tags else None
            yield Product(..., availability=IN_STOCK if available else OUT_OF_STOCK)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "luxcards" to SITES in config.py
- [ ] Write sites/luxcards.py per field mapping above
- [ ] Add tests/test_luxcards.py asserting parse of fixtures/luxcards.json (63 products, 62 after promo-card exclusion, all OUT_OF_STOCK, 10 two-variant)
- [ ] Verify: `.venv/bin/python run.py --site luxcards --dry-run`
- [ ] Confirm pre-order states split (none live today; defensive marker rule only)
- [ ] Confirm 1 request per run, `throttle_group="shopify"`, `impersonate="chrome"`

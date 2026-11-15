# Site spec: lebordelmagique

- **Base URL:** https://lebordelmagique.com (shop "Le Bordel Magique", Shopify, exhibitor at Royaume du TCG)
- **Listing URL(s):** `https://lebordelmagique.com/products.json?limit=250` (+ `&page=2`)
- **Rendering:** JSON API (Shopify `products.json`)
- **Bypass rung:** plain `requests`/curl got **429** on the first products.json request (one robots.txt hit before it, from the shared IP). `curl_cffi` with `impersonate="chrome"` returned **200** (server: cloudflare) 25 s later, and again for page 2 and a product page. So `impersonate = "chrome"` and `throttle_group = "shopify"`. (The plain 429 may be IP-level rather than fingerprint; not re-probed to avoid degrading the IP.)
- **robots.txt / rate limits:** standard Shopify robots (`Allow: /`), no crawl-delay; Cloudflare-fronted.
- **Games covered & how distinguished:** Pokémon, One Piece, Yu-Gi-Oh!, Lorcana, Riftbound, Naruto, Dragon Ball, Weiss Schwarz, Gem Pack, plus JP/CN/KR imports. `product_type` is `""` and `tags` is `[]` for **all 451** products, `vendor` always "Le Bordel Magique" -> **no structured fields**; game, type and language come from the title only. A mixed shop, so no `game_hint`.

## Pagination
`/products.json?limit=250&page=N`. Page 1 = 250 products, page 2 = 201 (total **451**; page 2 is short, so stop). Order is `created_at` desc (page 1: 2026-11-03 .. 2025-06-25; page 2: 2025-06-24 .. 2023-04-20). `updated_at` is "today" for every product (bulk-touched), so it is useless as a change hint. Use `shopify.iter_collection_products(self)` (whole catalogue, guards built in).

## Request budget
- **Listings to fetch per run:** the root `/products.json` (whole catalogue). No per-game collections: no tags to filter by, and the catalogue is only 2 pages.
- **Max page size used:** `limit=250` (Shopify hard cap).
- **Estimated requests per run:** **2** (page 1 + page 2). Page 1 alone (1 req) holds every product created since 2025-06-25, i.e. every new pre-order (ME04-ME06, OP15/16, 30th). Page 2 is legacy stock (EV04-EV10, OP05-OP12, JP/CN imports) and only one target-game variant is currently orderable there (a Chinese CSV3c blister). Recommendation: fetch both pages to keep BACK_IN_STOCK coverage of old sealed restocks; dropping page 2 saves 1 req/run and loses only restocks of 2023 to mid-2025 items (owner call). Sold-out products stay listed (`available:false`), so no `absence_means_unavailable`.
- **Redundant listings dropped:** per-game collections, `/collections/all`, per-product pages (body_html is already in the JSON).
- **Dedup note:** no discovered URLs.

## Product container
JSON: `payload["products"][i]`. Fixture `fixtures/lebordelmagique.json` is page 1 only (250 products, saved via curl_cffi chrome).

## Field mapping
| Product field | Rule | Sample | Notes |
|---|---|---|---|
| id | `str(p["id"])` | "16686845034841" | stable |
| name | `p["title"]` | "Display Pokémon ME06 Règne Delta" | |
| url | `base_url + "/products/" + p["handle"]` | .../products/display-pokemon-me06-regne-delta | handle is a frozen slug (the "Display ME02" product has handle `lot-6-boosters-me02-...`); use only for the URL |
| price | multi-variant rule below | "215.64" | no-price: `"0.00"` exists -> None |
| release | body regex below | "06/11/2026" | DD/MM/YY or DD/MM/YYYY |
| availability | derived, below | | |
| image_url | `images[0].src` | cdn.shopify.com/... | |
| category | built from title (game + type), see below | "Pokémon Display" | `product_type`/tags empty |

### VAT check (lesson 1)
All 364 variants in the fixture are `taxable: true`. The storefront page `/products/display-one-piece-op13-successeurs` shows `€5,99` for the "Booster (unité)" variant whose JSON price is `5.99`, and its embedded JSON carries `124.99` (12499 cents) for the Display variant. **products.json prices are the shown TTC prices; no VAT adjustment is needed.**

### Multi-variant gotcha (important)
62 of 250 page-1 products have 2+ variants, and sealed displays with a Booster/Display split list the **single booster first**: `Display EB11 Origine Perdue` = [Booster 13.99, Display 399.99], `Display ME02 Flammes Fantasmagoriques` = [Booster 9.99, Display 309.99], `Display One Piece OP13 Successeurs` = [Booster (unité) 5.99, Display Scellé 124.99], `Blister One Piece OP11 ...` = [Blister 4.99, Case Scellée de 24 Blisters 109.99]. Reading `variants[0]` would price a "display" at 5.99 EUR (false great deal). Rule: for a multi-variant product take the **dearest variant** (the Display/Case one) as the product's price and read orderability from that same variant; for same-price option variants (e.g. "Tin Cube Pokémon 2025" character variants) it makes no difference, so `any(available)` + `cheapest_orderable_price` is fine there. Pick whichever single rule is simplest, but never `variants[0]`.

### Release and language (lesson 2)
Body (HTML to text, tags stripped, whitespace collapsed) contains `PRODUIT EN PRECOMMANDE ... Sortie Officielle le : 06/11/2026`. Regex checked against the fixture:
`(?:sortie(?:\s+officielle)?(?:\s+livr[ée]+)?|date de sortie)\s*(?:le)?\s*:?\s*(\d{1,2}/\d{1,2}/\d{2,4})` parses 86 of 104 PRECOMMANDE bodies; the other 18 are free text ("Livraison courant Février", "précommandes se feront en VENTE PRIVÉE") -> release None. Some bodies list two dates (Mew 06/11, Mewtwo 27/11): take the first. Typos exist (`05/02/25` on a 2026 product): treat as display text.
**Language is not stated structurally**: `Langue :` appears in only 2 bodies. Take it from title tokens: `FR`, `JPN`/`Japonais`/`Jpn`, `Chinois`/`CHN`/`CSV…C`/`CS…C` codes, `Coréen`, `ANGLAIS`. Untagged ME/EV titles are French retail. Bare JP/CN set codes appear without any language word ("Display M4 Ninja Spinner", "Display CSV5C Dark Crystal Blaze", "Display S6a Eevee Heroes Coréen"), so set `Product.language` ("jp"/"cn"/"kr") from codes `M\d`, `S\d+[a-z]?`, `SV\d+a`, `CSV|CS\d` as well as words.

## Availability mapping
Signals: variant `available` and the body banner "PRODUIT EN PRECOMMANDE" (+ parsed release date). The banner is **never removed after release** (ME05, out 17/07/2026, still says it), so it records the past; never use it alone.
- banner, **not** available, release date missing or in the future -> `Availability.COMING_SOON` (announced / not orderable; Shopify cannot separate "not yet open" from "pre-order sold out").
- banner, available, release date missing or in the future -> `Availability.PREORDER`.
- banner, release date in the past: available -> `IN_STOCK`; not available -> `OUT_OF_STOCK` (e.g. ME06 is dated 06/11/2026 and all `available:false` on 2026-11-15).
- no banner, available -> `IN_STOCK` (e.g. "Display Pokemon ME04 Chaos Ascendant", 215.64, available true).
- no banner, not available -> `OUT_OF_STOCK`.

**Orderability signal:** `available` of the display variant (the shop creates the product unavailable and opens it at the drop; the 30th "VENTE PRIVÉE" items are opened by hand). The pending -> open flip is `available` false -> true. Counts on page 1 Pokémon/One Piece-looking titles: banner+available 5, banner+unavailable 37, no banner+available 19, neither 47.

> Reserve `PREORDER` for pre-orders orderable right now; announced/unavailable is `COMING_SOON`, so `COMING_SOON -> PREORDER` fires PREORDER_OPEN.

## Category (game + type, lesson 3)
No structured source; `category` must carry **game and type** (core game detection and pack-count typing both read it). Build it from the title: game via `pok[eé]mon` or the FR set codes `\b(ME|EV)\d` => "Pokémon"; `one piece` or `\b(OP|PRB|ST)-?\d` => "One Piece"; then append the type word (Display / Blister / Bundle / Tripack / ETB / Coffret / Duo pack / Lot).
Traps found in the fixture:
- Many Pokémon titles never say "Pokémon" ("ETB EV10 Rivalités Destinées", "Display EV06 36 Boosters Mascarade Crépusculaire", "Blister EV08 ... FR Plastique"); the EV/ME code alone has to map to Pokémon.
- `EB` is in both games: "Display EB11 Origine Perdue" is Pokémon (EB11, set name Origine Perdue), "Display EB02 One Piece Anime 25th collection" is One Piece. Use the word "One Piece" or the One Piece set names first, then fall back to Pokémon only with a Pokémon set name; otherwise leave the game empty and let the core decide.
- "Pop Mart Labubu One Piece - Édition Secrète", "FUNISM ...", "Re-Ment Pokémon ...", "Magnet Pokémon 151 CHN" mention a game but are merch, not sealed TCG; they will reach the core, so check the tracked count and rely on core excludes.
- Lots ("Lot 5 : ETB 30th / display EV9 / ETB ME03" 349.99 unavailable; "Lot 1 : ETB 30th FR + ..." 249.99 available) are single listings; yield as-is.
- Product title vs body contradictions: `PROMO One Piece 2 Cases FR au choix` is a case offer; leave to classify.

## Implementation notes / gotchas
- `impersonate = "chrome"`, `throttle_group = "shopify"` (enforced by `tests/test_throttle_groups.py`).
- `"0.00"` price on "Coffret FR 3.5 Pokémon 151 Collection Poster" -> price None.
- Not a password-protected store; `iter_products` password handling is irrelevant here.
- Fixture capture was spaced >=3 s between requests; 3 requests plus robots.txt in total.

## Suggested skeleton
```python
@register
class LeBordelMagique(BaseScraper):
    name = "lebordelmagique"; base_url = "https://lebordelmagique.com"
    impersonate = "chrome"; throttle_group = "shopify"
    def fetch(self):
        for p in iter_collection_products(self):          # root /products.json, 2 pages
            f = parse_common_fields(p, self.base_url)
            v = max(p["variants"], key=lambda v: float(v["price"]))   # display variant, not variants[0]
            body = collapse(strip_tags(p["body_html"]))
            banner = "PRECOMMANDE" in body.upper().replace("É", "E")
            release = RELEASE_RE.search(body)
            availability = self._availability(v["available"], banner, release_date)
            yield Product(id=f.id, name=f.title, url=f.url, price=..., release=..., availability=..., image_url=f.image, category=self._category(p["title"]))
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lebordelmagique" to SITES in config.py
- [ ] Write sites/lebordelmagique.py (dearest-variant price/availability, title-based category incl. EB ambiguity, release regex, 0.00 -> None, language tokens)
- [ ] Add tests/test_lebordelmagique.py asserting parse of fixtures/lebordelmagique.json (ids: 16686845034841 ME06 display banner+unavailable, 16256166887769 ME04 display IN_STOCK 215.64, 16748945113433 EB11 two-variant display 399.99 not 13.99)
- [ ] Verify: `.venv/bin/python run.py --site lebordelmagique --dry-run`; compare tracked, not fetched, count
- [ ] Confirm pre-order states are split (COMING_SOON vs PREORDER)
- [ ] Confirm 2 requests per run

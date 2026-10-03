# Site spec: kiracartes

- **Base URL:** https://kiracartes.com
- **Listing URL(s):** `https://kiracartes.com/products.json?limit=250` (whole catalogue) plus
  `https://kiracartes.com/collections/one-piece/products.json?limit=250` (game attribution only).
- **Rendering:** JSON API (Shopify storefront `products.json`; no HTML scraping).
- **robots.txt / rate limits:** standard Shopify robots.txt; `/products.json` and
  `/collections/*/products.json` are not disallowed. No crawl-delay. The comment block about
  UCP/MCP concerns agents *transacting*, not read-only scraping. Plain `curl` got 200s on all
  6 requests made during recon (no 429 seen). Project policy still requires
  `impersonate = "chrome"` and `throttle_group = "shopify"`.
- **Games covered & how distinguished:** Pokémon (mostly Chinese/Japanese imports: CSV Slim Packs,
  Gem Pack, "coin" boxes) and One Piece (promo boosters / promo cards). **Product titles mostly do
  not name the game** ("Display CSV9C Slim Pack : Stellar Cristal", "Display abyss eye"), and
  `tags` and `product_type` are empty on every product, `vendor` is always "Kira Cartes". So
  `filters.is_target` would drop most Pokémon items unless `category` carries the game.
  Game comes from collection membership:
  `/collections.json` shows `one-piece` (6), `pokemon` (12), `pokemon-chinois` (8),
  `pokemon-japonais` (3), `frontpage` (12), `pokemon-francais` (0). Verified: all 6 one-piece
  products are in the `one-piece` collection; the other 13 are all Pokémon (12 in `pokemon`,
  1 only in `pokemon-chinois`: "Coffret Figurine Pikachu Chinois").
  The store sells only these two games, so rule: id in one-piece collection (or title contains
  "one piece") -> category `"One Piece"`, else -> `"Pokémon"`. Put the game word in `category`
  (e.g. `"Pokémon"` / `"One Piece"`); note `category` is also read for pack-count typing, so
  keep it just the game name (no type available from the shop anyway).

## Pagination
`GET /products.json?limit=250&page=N`. The whole published catalogue is **19 products**
(verified live 2026-10-04: page 1 returns 19). Use `scraper.shopify.iter_collection_products(self)`
(stops on a short page), so it is 1 request until the shop exceeds 250 products.

## Request budget
- **Listings to fetch per run:** 2: root `/products.json` (all products, all availability
  states) + `/collections/one-piece/products.json` (6 products; used only to learn which ids are
  One Piece, since titles and tags do not say).
- **Max page size used:** `limit=250` (Shopify cap).
- **Estimated requests per run:** **2** (1 root page + 1 one-piece collection page).
- **Redundant listings dropped:** `pokemon`, `pokemon-chinois`, `pokemon-japonais`, `frontpage`:
  all subsets of the root feed (checked by handle against the 19 root products), and
  "Pokémon" is the default for anything not in `one-piece`, so they add nothing.
  A 1-request variant (root only, game from title keywords) is possible but 4 of the 6 One Piece
  items ("Booster Promo 4th anniversary", "Promo Chopper Barbe à Papa", "Weekly shonen jump vol.33
  carte promo de Luffy…", "Luffy Natsucomi meta foil promo card") do not say "One Piece" in the
  title, so it would misattribute them; the second request is worth it. If the owner prefers 1
  request, fall back to "title contains one piece / luffy / chopper -> One Piece, else Pokémon".
- **Dedup note:** no dynamic URL discovery. Dedupe products by id if the collection is merged in
  (the one-piece set is just used as a set of ids; root feed is authoritative).

## Product container
JSON: `payload["products"]` list (19 in `fixtures/kiracartes_products.json`; 6 in
`fixtures/kiracartes_one_piece.json`).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(p["id"])` (via `parse_common_fields`) | "11160816943442" | stable numeric id |
| name          | `p["title"]` | "Display M6 Storm emerald Shrink" | |
| url           | `https://kiracartes.com/products/{handle}` | .../products/display-m6-storm-emerald-shrink | |
| price         | `variants[0].price` (all products single `Default Title` variant; or `cheapest_orderable_price`) | "99.99" | format as the other Shopify scrapers do, EUR |
| release       | none structured | None | pre-order body says "Expédition a partir du 28 SEPTEMBRE" (free text, only 1 product); optional, skip |
| availability  | derived | see below | |
| image_url     | `images[0].src` | https://cdn.shopify.com/s/files/1/1103/1917/3970/files/nocta_mentali.png?v=... | |
| category      | game name, see above | "Pokémon" | |

## Availability mapping
Evidence (root feed 2026-10-04): 19 products, 12 `available:true`, 7 `available:false`; **sold-out
products stay listed** (e.g. "Display abyss eye" 75.00 `available:false`, "Display CSV9C Slim Pack"
32.00 `available:false`). The only pre-order is
`preco-coffret-30-ans-noctali-mentali-chinois-cher-mais-bon`, titled "PRÉCOMMANDE : Coffret 30 ans
Noctali/Mentali Chinois (...)", price 130.00, `available:false`, body "Expédition a partir du 28
SEPTEMBRE" (shipping date already past). Handle prefix is `preco-`, no `Preorder` tag (tags are empty
everywhere).
- title (normalised) starts with / contains "précommande"/"precommande"/"preco" **and**
  `available` is false -> Availability.COMING_SOON  (pre-order pending/closed)
- same marker **and** `available` true -> Availability.PREORDER  (open)
- no marker, `available` true -> Availability.IN_STOCK
- no marker, `available` false -> Availability.OUT_OF_STOCK

**Orderability signal:** `any(v["available"] for v in variants)` (Shopify variant `available`),
combined with the title marker. Caveat: I only observed the pre-order in the `available:false`
state, so the flip to open is inferred from Shopify semantics, not observed. Use the marker on the
title (not the handle, which is a frozen slug).

> Reserve `PREORDER` for pre-orders you can order now; a marker with `available:false` is
> `COMING_SOON`, so the `COMING_SOON -> PREORDER` flip fires `PREORDER_OPEN`.

## Implementation notes / gotchas
- Must set `impersonate = "chrome"` and `throttle_group = "shopify"` (tests/test_throttle_groups.py
  enforces the latter); use `scraper.shopify.iter_collection_products` and `parse_common_fields`.
- **Singles are mixed in and cannot be told apart by tag/type** (both empty). Title-only. Observed
  non-sealed items among 19: "Promo Chopper Barbe à Papa", "Weekly shonen jump vol.33 carte promo
  de Luffy…", "One Piece round one promo card", "Luffy Natsucomi meta foil promo card",
  "Lot de 10 AR/CHR jap différentes" (lot of singles), "Lemon" (1.00, unknown item), "ACRY A ETB"
  (20.00, likely an acrylic accessory). Sealed: the "Display ..." items, "Coffret ... coin",
  "Coffret 151 V.4 coin (3 boosters)", "Coffret Figurine Pikachu Chinois", the pre-order coffret,
  "Booster Promo 4th anniversary", "Booster one piece Saikyo Jump (contient 3 cartes)".
  Approx. **~10 sealed** products (7 Pokémon displays/ coffrets + pre-order coffret + 2 boosters; counts
  are fuzzy since the promo boosters are 3-card packs). Suggested plugin-side exclusion following the
  `japondemande` precedent: drop titles matching token regex
  `\b(promo card|carte promo|promo|lot de \d+ (ar|chr|sr)|ar/chr)\b`... but note
  "Booster Promo 4th anniversary" contains "promo" and is a sealed booster: exclude with
  `\bcarte promo\b|\bpromo card\b|^Promo\b|AR/CHR` instead, and keep boosters. Implementer's call; the
  catalogue is tiny and changes slowly, so recheck against fixtures.
- Prices are EUR, handled as strings like "30.00". Currency not in JSON; the shop is French (EUR).
- Language: titles say "Chinois"/"jap"/CSV codes (Chinese/Japanese imports); consider
  `language_hint` only if per-collection split is wanted (not needed; `pokemon-chinois` /
  `pokemon-japonais` would cost extra requests).
- Catalogue is small and fluctuates (products added a few per week), so ~19 items is normal.

## Suggested skeleton
```python
@register
class KiraCartes(BaseScraper):
    name = "kiracartes"
    base_url = "https://kiracartes.com"
    impersonate = "chrome"
    throttle_group = "shopify"

    def fetch(self):
        op_ids = {str(p["id"]) for p in iter_collection_products(self, "one-piece")}
        for p in iter_collection_products(self):          # root, 1 page
            prod = self._parse(p, op_ids)
            if prod: yield prod
    # _parse: parse_common_fields; skip singles by title; category = "One Piece" if id in op_ids
    # or "one piece" in title else "Pokémon"; availability per mapping above.
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "kiracartes" to SITES in config.py
- [ ] Write sites/kiracartes.py per field mapping above
- [ ] Add tests/test_kiracartes.py parsing `fixtures/kiracartes_products.json` +
      `fixtures/kiracartes_one_piece.json` (no HTML fixture; JSON only)
- [ ] Verify: `.venv/bin/python run.py --site kiracartes --dry-run`
- [ ] Confirm split: pre-order marker + available false -> COMING_SOON, available true -> PREORDER
- [ ] Confirm 2 requests per run, `impersonate = "chrome"`, `throttle_group = "shopify"`
- [ ] Check tracked count > 0 for Pokémon items whose titles lack the game word (category must carry it)

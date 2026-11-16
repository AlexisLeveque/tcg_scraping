# Site spec: sakuro

- **Base URL:** https://sakuro.fr
- **Listing URL(s):** `https://sakuro.fr/products.json?limit=250&page=N` (root, whole store)
- **Rendering:** JSON API (Shopify `products.json`)
- **Rung:** plain `curl` (urllib3-style headers) got **429** on the 2nd request (3 s after `collections.json`, first IP-contact of the session). `curl_cffi impersonate="chrome"` then returned 200 on 8 consecutive requests spaced >=3 s (root pages 1-5, 2 collection pages, 1 product page). Use `impersonate = "chrome"` + `throttle_group = "shopify"` (mandatory for Shopify anyway).
- **robots.txt / rate limits:** stock Shopify robots, `Allow: /`, no crawl-delay; only an agent-oriented preamble (UCP/MCP endpoints, nothing restricting products.json). Pace via the shopify throttle group (2 s).
- **Games covered & how distinguished:** Pokémon, One Piece (plus Lorcana, MTG, Yu-Gi-Oh, Riftbound, Topps, goodies, accessories that must be ignored/left to the core). Game is in the **title** of every product ("Display **Pokémon** - ...", "Booster **One Piece** - ..."); the title prefix before the first ` - ` is `<type> <game>` and is the reliable source. `product_type` is empty on 267/1048 and wrong in places (below). Tags are only partly reliable.

## Catalogue size / pagination
- Root `products.json?limit=250&page=N`, N=1..5: 250 + 250 + 250 + 250 + **48 = 1048 products**. Stop when a page returns < 250 (page 5 = 48). Shopify's cap is 250. Sold-out products are **visible** (720 of 1055 variants `available:false`), so no `absence_means_unavailable`.
- Breakdown of the 1048: ~804 mention Pokémon/One Piece in title/tags/type; of those ~477 are sealed (403 Pokémon, 74 One Piece; 161 in stock, 316 sold out); ~79 are single cards ("Carte Pokémon - Zarbi I 68/75 - FR - SAKURO", product_type `Carte Pokemon FR`, also `Carte One Piece JP`, plus `Album de collection`); the rest are goodies (Peluche Pokémon Fit, Stickers, Mugs, Sac cuir, Pass case, Playmat, Portfolio, Sleeves, Deck Box, ...), other TCGs (Lorcana, MTG, Yu-Gi-Oh!, Topps, Riftbound, Naruto, DBZ).
- Root order is newest-`created_at` first (page 1 starts with 2026-11-12 items) but nothing relies on it.

## Request budget
- **Listings to fetch per run:** 1 — the root `products.json` (whole store).
- **Max page size used:** `limit=250` (Shopify cap).
- **Estimated requests per run:** **5** (1048 / 250 -> 5 pages; the 5th is 48 items). Use `scraper.shopify.iter_collection_products(self)` (no handle) which stops on the short page.
- **Redundant listings dropped:** `/collections.json` (discovery only, not needed). Collections are *not* a clean covering set: `pokemon-1` ("POKEMON", 471 products, 2 pages) + `cartes-pokemon-copie-1` ("ONE PIECE", 87 → 73 One Piece-tagged, 1 page) would cost **3** requests, but (a) their handles are Shopify "copie" duplicates whose titles are shuffled/renamed (handle/title mismatch in `collections.json`, e.g. handle `cartes-pokemon-copie-1` is titled "ONE PIECE") so they are brittle, (b) `pokemon-1` held 392 Pokémon-typed items but missed 3 sealed "Coffret Classeur Pokemon FR" coffrets (Métamorph 30 ans 114,99 € in stock, Méga-Ectoplasma-ex chromatique, Mew 30 ans) and a few others, and (c) it also carries ~28 goodies. Verdict: use the root (5 req); 3-req collection plan is an optional optimisation with a coverage hole — owner's call.
- **Dedup note:** a single static URL, no discovery. Titles can duplicate across distinct products (several identical "Sticker One Piece - Luffy - JP"); the id is the Shopify product id, so no collision.

## Product container
JSON `payload["products"]` (182 products in `fixtures/sakuro.json`; 119 parse after singles/accessories/goodies are scoped out, 70 tracked; real catalogue = 1048).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "(Shopify product id)" | `parse_common_fields` |
| name | `p["title"]` | "Display Pokémon - Règne Delta - FR - SAKURO" | trailing ` - SAKURO` is the shop's brand, harmless |
| url | `base_url + "/products/" + p["handle"]` | https://sakuro.fr/products/display-pokemon-regne-delta-fr-sakuro | |
| price | `cheapest_orderable_price(variants)` (= `variants[0].price` on every single-variant sealed product) -> "289.99" | "289.99" | no price-less state seen; format with `" €"`/comma as other Shopify scrapers do |
| release | none | None | no release date anywhere (body or tags) |
| availability | `variants[0].available` | OUT_OF_STOCK / IN_STOCK | see below |
| image_url | `images[0].src` | cdn.shopify.com | |
| category | **must carry game + type**: `title.split(" - ")[0]` (e.g. "Display Pokémon", "Booster One Piece", "Mini tins Pokémon") | "Tripack Pokémon" | do NOT use `product_type` alone (blank for 267 products, and it carries "Pokemon"/"One Piece" without accent only by luck; cards are `Carte Pokemon FR` even for One Piece/Lorcana); do NOT use tags alone |
| language | parse ` - (FR|EN|JP|CH|KR)\b` from the **title** (182 untagged -> the 16 without code are mostly accessories/FR) | "JP" | see contradictions |

## Availability mapping
- Shop has **no pre-order concept visible**: 0 tags/types contain précommande/preorder/pre-order across all 1048 products; body_html has no banners (the only "préco" hits are the word "pré**co**nstruit" in deck bodies — do not regex on `préco`); the single product page fetched (Coffret Métamorph) shows "Taxes incluses", add-to-cart, schema.org `InStock`, no pre-order wording.
- `variants[0].available == True` -> `Availability.IN_STOCK`
- `variants[0].available == False` -> `Availability.OUT_OF_STOCK`
- `COMING_SOON` / `PREORDER`: **never emitted** unless a pre-order tag/type appears later. If the shop starts using Shopify pre-orders, the tell would be a tag or `product_type`; re-recon then. Caveat: the freshest items (created 2026-11-10/12: "Booster One Piece - EB-05 - EN", "Tripack Pokémon - 30 ans", "Display Pokémon - Règne Delta") are `available:false` with no marker, so a future pre-order cannot be distinguished from a sell-out on this feed — be honest in the PR.

**Orderability signal:** `variants[0].available` (Shopify variant boolean).

> ⚠️ Reserve `PREORDER` for orderable pre-orders; since this shop gives no pre-order marker, nothing here maps to it.

## Findings the lead asked for
1. **VAT:** `variants[].price` is TTC. Storefront product page for "Coffret Pokémon - Métamorph 30 ans - SAKURO": JSON `price: "114.99"`, page shows `114,99 €` + "Taxes incluses", og:price 114,99, JSON-LD 114.99. Identical, no adjustment. (`taxable:true` on 1047/1055 variants; the 8 non-taxable are the gift card.)
2. **Multi-variant:** only 1 of 1048 products has >1 variant: "Carte cadeau SAKURO" (8 denominations, not a target, no game). Every sealed product has exactly one "Default Title" variant, so `variants[0]` is the product itself. Use `parse_common_fields`; no `cheapest_orderable_price` needed. No booster/display/case variant folding.
3. **Body text:** no release dates, no pre-order banners, no footer boilerplate. 296 products have empty `body_html`; the rest are French marketing blurbs + contents ("36 boosters Pokémon – Origine Perdue", "12 cartes"). The blurb can contradict the title language (the EN-titled "Booster One Piece - EB-05 - Héroïnes Edition 2 - EN" body says "en français", "Cartes en français"). Do not read language from the body.
4. **Structured vs title:** title is the source of truth. Contradictions: `product_type "Booster One Piece FR"` + tag `FR` on titles ending `- EN` (EB-05, OP09, OP05 boosters); `Coffret Classeur Pokemon FR` on untagged-language titles; `Carte Pokemon FR` used for One Piece and Lorcana singles; `Booster Pokémon - White Flare - SV11W - KR` has tags KR; 39 sealed products have empty `product_type` (Tripacks, JP Displays, Blisters, mini tins, some Cofrets) so type is recoverable only from the title/tags. `vendor` is always "SAKURO". Tags have no stable language/type for all (e.g. "Tripack Pokémon - Couronne Stellaire - FR" has tags `['Pokemon','Tripack']`, no FR). Language values seen in titles: FR 313, JP 95, CH 38 (Chinese), EN 10, KR 5 — set `language_hint` per product from the title code (`CH` -> "cn", `KR` -> "kr", `JP` -> "jp", `EN` -> "en"), consistent with the project's import-language memory.

## Implementation notes / gotchas
- Subclass with `impersonate = "chrome"`, `throttle_group = "shopify"`; iterate `iter_collection_products(self)` (root).
- Scope out classes the core cannot tell apart: single cards (title starts with `Carte `/`Album de collection`, product_type `Carte …`; use `filters.is_card_product` as `japondemande` does) and goodies/accessories whose titles also contain "Pokémon"/"One Piece" (tags `Goodies`/`Peluche`/`Accessoires`/`Pokémon Center`; titles starting Peluche, Sticker, Mug, Sac, Pass Case, Pochette, Playmat, Portfolio, Sleeves, Deck Box, Classeur, Passeport, Badge, Pokeball figurine). Do not re-implement `is_target`; sealed wording is "Display/Booster/Tripack/Duopack/Blister/Bundle/ETB/UPC/SPC/Coffret/Pokébox/Mini tins/Deck de Démarrage/Deck/Valisette".
- "Damaged" items exist as plain separate products (e.g. "Pokébox Pokémon - Destinées Occultes avec défaut illustration Raichu"), distinct listings, not variants.
- Empty-catalogue guard: a 429 page is non-JSON; the shopify helper's guard handles it.
- Products are frequently re-created (359 created 2025-11, 191 in 2026-11): ids are stable per product but a re-listed item is a new id.

## Suggested skeleton
```python
@register
class SakuroScraper(BaseScraper):
    name = "sakuro"
    base_url = "https://sakuro.fr"
    impersonate = "chrome"
    throttle_group = "shopify"

    def fetch(self):
        for p in iter_collection_products(self):           # root, 5 pages
            f = parse_common_fields(p, self.base_url)
            if f is None or self._is_out_of_scope(p):       # singles, goodies, other TCGs
                continue
            avail = IN_STOCK if f.available else OUT_OF_STOCK
            category = p["title"].split(" - ")[0]           # "Display Pokémon"
            yield Product(id=f.id, name=f.name, url=f.url, price=f.price,
                          availability=avail, image_url=f.image_url, category=category,
                          language=lang_from_title(p["title"]))
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "sakuro" to SITES in config.py
- [ ] Write sites/sakuro.py per field mapping above (tag `throttle_group="shopify"`, `impersonate="chrome"`)
- [ ] Add tests/test_sakuro.py asserting parse of fixtures/sakuro.json (182 products; counts pinned)
- [ ] Verify: `.venv/bin/python run.py --site sakuro --dry-run`
- [ ] Pre-order states: this shop shows none; only IN_STOCK/OUT_OF_STOCK. State this in the PR.
- [ ] Confirm per-run request count = 5 (limit=250, root, no extra fetches)

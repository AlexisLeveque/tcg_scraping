# Site spec: laguildedescartes

- **Base URL:** https://www.laguildedescartes.com
- **Listing URL(s):** `/products.json?limit=250` (whole catalogue) + `/collections/precommande/products.json?limit=250` (pre-order flag)
- **Rendering:** JSON API (Shopify `products.json`)
- **robots.txt / rate limits:** standard Shopify robots (`Allow: /`, no crawl-delay). Shopify per-IP limiting is real: the first plain-`curl` request of this recon got `429 local_rate_limited` (`retry-after: 60`) because the IP had just been probed by triage.
- **Games covered & how distinguished:** **Pokémon only, in practice.** Zero One Piece products among the 222 (no `OP\d`, `one piece`, `luffy`, `prb`; `EB##` here is Pokémon *Épée & Bouclier*, e.g. "DEMI DISPLAY EB01 - EPEE ET BOUCLIER"). The shop also sells Riftbound ("DISPLAY RADIANCE - US", "SPIRITFORGED", "VENDETTA", "LEAGUE OF LEGENDS"), Magic ("LORWYN", "TEENAGE MUTANT NINJA TURTLES", "DECK COMMANDER") and Marvel ("SUPER HEROES - ..."), which are not targets. No tag, `product_type` (empty on all 222) or vendor (always "La Guilde des Cartes") carries the game. Tags are only `Booster`/`Display`/`ETB`/`COFFRET`/`Tripack`/`CARTE` (type) and `TVA`/`MARGE` (accounting regime, ignore). Titles mostly omit "Pokémon".

## Rung
- Plain `curl` (browser UA): 429 `local_rate_limited` on first hit (IP was hot from prior triage; not proven a fingerprint wall).
- `curl_cffi impersonate="chrome"` ~90 s later: **200**, 294 722 bytes. The product page and the precommande collection JSON (each >=12 s apart) also 200. Use `impersonate = "chrome"` + `throttle_group = "shopify"`.

## Pagination
`/products.json?limit=250&page=N` via `scraper.shopify.iter_collection_products(self)`; stops when a page returns <250. Today 222 -> 1 page. Past 250 products the helper spends one more request automatically.

## Request budget
- **Listings to fetch per run:** 2 — root `/products.json` (everything) + `/collections/precommande/products.json` (7 products today; used only as an id set to know which products are pre-orders).
- **Max page size used:** `limit=250` (Shopify cap); 222 fits one page.
- **Estimated requests per run:** 1 (root) + 1 (precommande) = **2** (3 if the catalogue exceeds 250).
- **Redundant listings dropped:** per-type/per-set collections (root has everything); product HTML pages (no extra info).
- **Dedup note:** fixed URLs, no dynamic discovery. The 7 precommande ids are all in the root list (verified) — never yield from that collection, only read ids.

## Product container
JSON `data["products"]` — 222 products in `fixtures/laguildedescartes.json` (root fetch). Precommande collection (7 products, all `available:false`): BUNDLE / BLISTER / TRIPACK / DISPLAY / "PACK ... DISPLAY + ETB" ME6 - REGNE DELTA, plus two Riftbound-style "DISPLAY - LEAGUE OF LEGENDS ..." FR. Stub its ids in tests.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "10704677437706" | via `parse_common_fields` |
| name | `p["title"]` | "DISPLAY ME6 - REGNE DELTA" | UPPERCASE, game usually absent, stray double spaces |
| url | `{base}/products/{handle}` | https://www.laguildedescartes.com/products/display-me6-regne-delta | `parse_common_fields` |
| price | `variants[0].price` + " €" | "247.93 €" | 221/222 single-variant; the 5-variant one is "BINDER CARTES" (accessory) |
| release | none | None | no date in titles/body_html (body e.g. "scellée par cellophane, prix au booster visible sur la demi display") |
| availability | derived | COMING_SOON | below |
| image_url | `images[0].src` | https://cdn.shopify.com/s/files/1/0908/9879/2714/files/IMG_0641.webp?v=1793993092 | |
| category | derived | "Pokémon, Display" | below |

## Category / game (`category` must carry BOTH game and type)
- No game field exists, so the plugin attributes the game from the title and still yields everything it can't attribute (don't re-implement `is_target`).
- Suggested: `category = "Pokémon, " + ", ".join(tags ∩ {Booster, Display, ETB, COFFRET, Tripack})` unless the title matches a known non-Pokémon line (`radiance|spiritforged|vendetta|league of legends|super heroes|teenage mutant|lorwyn|deck commander|scene box|riftbound`), in which case omit the Pokémon label so the core does not track it. A negative list is safer than a positive one: Pokémon titles are very varied ("COFFRET EXAGIDE EX", "VALISETTE MEGA-EVOLUTIONS", "UPC SULFURA", "DISPLAY EEVEE HEROES", "Booster Collect 151 Volume 1 Chinois").
- With "Pokémon" in the category, set codes (`ME6`, `EV10.5`, `EB12`, `SL04`) classify per game correctly (EB ambiguity).
- Scope out non-sealed classes (allowed): titles starting `ACRYLIQUE`, `TOPLOADER(S)`, `SLEEVES`, `BINDER`, `PLAYMAT`, `PELUCHE`, `... PROTECTIONS`; single "Altaria ex émeraude" (tag `TVA` only, 218 €); `LOT STARTERS ...` (tag `CARTE`).
- Some sealed items have no tags ("DISPLAY EEVEE HEROES", "Display EV8 Etincelles Déferlantes", "COFFRET JAP MID AUTUMN FESTIVAL"), so don't require a type tag; fall back to the title.
- Language: French by default. `JAP`/`JAPONAIS` -> "jp"; `CHINOIS` -> "cn"; `US`/`ANGLAIS` -> "en"; otherwise None.
- Rough counts of the 222: ~160 Pokémon-looking sealed/coffret, ~25 non-Pokémon TCG, ~35 accessories/singles/lots. One Piece: 0.

## Availability mapping
All 222 products currently have every variant `available:false` (sum of available variants = 0), including long-dead items, so **the shop does not hide sold-out products** (do NOT set `absence_means_unavailable`). A product page for the ME6 display shows the "Épuisé" badge and a disabled "Épuisé" button, `inventory_quantity: 0`, and no "précommande" wording on the page.
- id in the **precommande collection** AND not available -> `Availability.COMING_SOON` (live today: the 5 ME6 "Règne Delta" items, published 2026-10-21)
- id in the precommande collection AND available -> `Availability.PREORDER`
- not in precommande AND available -> `Availability.IN_STOCK`
- not in precommande AND not available -> `Availability.OUT_OF_STOCK`

**Orderability signal:** Shopify `variants[*].available` (any variant) flips COMING_SOON -> PREORDER. Pre-order membership is the `/collections/precommande` collection (nav "Précommandes TCG"); tags/titles carry no preorder marker.

> ⚠️ Reserve `PREORDER` for orderable pre-orders: only the `COMING_SOON -> PREORDER` flip fires `PREORDER_OPEN`. Never map precommande membership to `PREORDER` while `available:false`.

## Implementation notes / gotchas
- **Unverified transition:** no pre-order is open right now (all stock is 0), so I could not observe the flip. Assumed: product stays in `precommande`, stock goes >0. The collection is hand-curated and incomplete: "DEMI DISPLAY ME6 - REGNE DELTA" (published 2026-11-06, ME6 pre-order) is NOT in it, so it maps to OUT_OF_STOCK. Optional mitigation: derive set codes from the collection titles at runtime (`ME6`) and treat same-code products as pre-orders. If a product leaves the collection on opening it shows IN_STOCK (still alerts as orderable after OUT_OF_STOCK/COMING_SOON).
- Let a failed precommande fetch raise (don't silently yield ME6 as OUT_OF_STOCK).
- `TVA`/`MARGE` tags are accounting regimes; ignore. Prices are TTC.
- Mostly-OUT_OF_STOCK catalogue is expected right now (shop-wide stock sync at 2026-11-15 19:15 set everything unavailable).

## Suggested skeleton
```python
@register
class LaGuildeDesCartes(BaseScraper):
    name = "laguildedescartes"
    base_url = "https://www.laguildedescartes.com"
    throttle_group = "shopify"
    impersonate = "chrome"
    def fetch(self):
        pre = {str(p["id"]) for p in iter_collection_products(self, "precommande")}
        for p in iter_collection_products(self):
            f = parse_common_fields(p, self.base_url)
            if f is None or self._skip(f.title, p["tags"]): continue
            avail = any(v.get("available") for v in p["variants"])
            if f.id in pre: a = PREORDER if avail else COMING_SOON
            else: a = IN_STOCK if avail else OUT_OF_STOCK
            yield Product(id=f.id, name=f.title, url=f.url, price=f.price, availability=a,
                          image_url=f.image_url, category=self._category(f.title, p["tags"]),
                          language=self._language(f.title))
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "laguildedescartes" to SITES in config.py
- [ ] Write sites/laguildedescartes.py per field mapping above
- [ ] Add tests/test_laguildedescartes.py asserting parse of fixtures/laguildedescartes.json (+ stubbed precommande id set)
- [ ] Verify: `.venv/bin/python run.py --site laguildedescartes --dry-run`
- [ ] Confirm pre-order states are split: announced -> COMING_SOON, open -> PREORDER
- [ ] Confirm 2 requests/run, `throttle_group="shopify"`, `impersonate="chrome"`
- [ ] Confirm tracked count (~150 Pokémon sealed) vs fetched 222; Riftbound/Magic/Marvel/accessories/singles not tracked

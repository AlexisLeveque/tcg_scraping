# Site spec: uchotaku

- **Base URL:** https://uchotaku.com
- **Listing URL(s):** `https://uchotaku.com/wp-json/wc/store/v1/products?per_page=100` (whole catalogue, 33 products, 1 page) + `https://uchotaku.com/wp-json/wc/store/v1/products?type=variation&per_page=100` (all variations, 7 today)
- **Rendering:** JSON API (WooCommerce Store API), behind a hashcash proof-of-work wall (WordPress.com Atomic)
- **robots.txt / rate limits:** no Crawl-delay. Disallows only `/wp-content/uploads/wc-logs/`, `woocommerce_transient_files/`, `woocommerce_uploads/`, `/*?add-to-cart=`, `/wp-admin/` (admin-ajax allowed). The Store API is not disallowed.
- **Games covered & how distinguished:** product `categories` slugs: `cartes` (18, shelf bucket), `pokemon` (16), `riftbound` (2, not tracked). **No One Piece category exists** (`/products/categories` returns only those three; one private customer reservation is named "Mehdi Op17"). Several Pokémon products do not say "Pokémon" in the title ("Display – EV 1 – Fr", "Collection Prémoim Méga-Amphinobi Ex – FR", "Pack promotionnel de 2 boosters Zarude – FR"), so the category name "Pokemon" is what makes them tracked: pass category names through. Do NOT set `game_hint` (Riftbound shares the shop).

## Anti-bot wall (which rung worked)
Plain requests/curl -> 429. `curl_cffi impersonate="chrome"` -> 403 + cookie `_hcc`, then a hashcash POST to `/__challenge` (sha256 prefix `0000`, ~1-2 s CPU) sets `_hcp` (valid ~1 h) and the API answers 200 JSON. Reproduced 2026-10-04 exactly as described (GET 403, POST 200, then 4 GETs 200). The core `scraper/hashcash.py` does this inside `HttpClient.get`; the plugin only sets `impersonate = "chrome"`. A fresh session costs +1 GET (403) +1 POST on top of the data requests.

## Pagination
`?per_page=100&page=N`; 33 products total, so page 1 is everything. Stop on a page with < 100 items (`iter_products` guards this).

## Request budget
- **Listings to fetch per run:** 1 listing (all products) + 1 bulk variations call.
- **Max page size used:** `per_page=100` (Store API cap). Catalogue = 33 products, 7 variations.
- **Estimated requests per run:** 2 data requests (listing + `type=variation`); +2 overhead (403 bootstrap GET + `/__challenge` POST) when a fresh session must solve the PoW = 4 worst case, 2 if `_hcp` is reused. The variations call can be skipped when the listing has no `type == "variable"` item (then 1).
- **Redundant listings dropped:** per-category queries (`category=pokemon`) — a second request for a subset of a 1-page catalogue; filter client-side. Per-parent variation calls (`parent=6765`, `/products/6766`) dropped: the single bulk call covers all.
- **Dedup note:** no discovered URLs. If >100 products/variations ever appear, paginate both calls with `iter_products`.

## Product container
JSON array of Store API product objects (33 in `fixtures/uchotaku.json`: 18 categorised, 15 uncategorised/private). Variations: JSON array, 7 objects, in `fixtures/uchotaku_variations.json`.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---|---|---|---|
| id | `str(item["id"])`; variation: `str(v["id"])` | "6700", "6766" | variation ids are globally unique post ids; the variable parent id 6765 is NOT emitted |
| name | `html.unescape(item["name"])`; variation: `f"{parent_name} – {label}"` | "Pokébox – Méga Puissances – Fr – Précommande" / "30 Ans – Precommande – Fr – ETB" | names contain `&#8211;`. A variation's API `name` equals the parent's; label = text after `": "` in `v["variation"]` (`"30 ANS: ETB"`) |
| url | `item["permalink"]` | https://uchotaku.com/product/30-ans-precommande-fr/?attribute_30-ans=ETB | variation permalink deep-links the option; use as-is |
| price | `prices.price` (minor units) via `format_price` | "65,00 €" (6766), "25,00 €" (6700) | EUR, minor_unit 2. For the variable parent do NOT use the parent price (range 15–65 €); use each variation's own |
| release | strip tags of `short_description`: "Sortie prévue le 18 septembre 2026 (retard possible)" / "Envoi à partir du 12 juin 2026" | "18 septembre 2026" | regex `(?:Sortie prévue le\|Envoi à partir du)\s+(\d{1,2}\s+\w+\s+\d{4})`; optional; variations have empty short_description -> inherit parent's |
| availability | derived (below) | PREORDER / COMING_SOON / IN_STOCK / OUT_OF_STOCK | |
| image_url | `images[0].src` | https://i0.wp.com/uchotaku.com/wp-content/uploads/2026/08/..._POK1010666105.jpg?fit=450%2C450&ssl=1 | variations have their own image |
| category | join of `categories[].name` | "Cartes, Pokemon" | must include the game; variations have no categories -> inherit parent's |

## Excluding customer reservations
The 15 uncategorised items (named after people: "Pierre", "Mehdi", "Nicolas", "Florian 30 Ans" 2576 €, "Nini", "Sabeline", "PokéDiscover – 30 ans", "Pokémon – Nicolas Lab"...) all have `categories: []` AND `is_password_protected: true`; every real product has `false` and non-empty categories (verified over all 33). Exclude when `is_password_protected` is true **or** `categories` is empty; checking both is cheap and either alone is correct today. This is a product class the core cannot distinguish, so a plugin-side exclusion is legitimate. Also skip variations whose parent was excluded.

## Variable product handling (id 6765, owner requirement)
- Parent: `type: "variable"`, `has_options: true`, price range `{"min_amount":"1500","max_amount":"6500"}`, `is_in_stock:false`, `add_to_cart.text:"Choix des options"`, `variations: [{id, attributes:[{name:"30 ANS", value:"ETB"}]}, ...]` — ids and option labels only, **no price/stock**, so the listing alone is insufficient.
- **What works:** bulk `GET /wp-json/wc/store/v1/products?type=variation&per_page=100` -> 200, 7 objects, each `type:"variation"`, `parent: 6765`, `variation: "30 ANS: ETB"`, own `prices.price`, `is_in_stock`, `is_purchasable`, `is_on_backorder`, `images`, `permalink`, `add_to_cart.text`. Prices: ETB 65,00; Pokébox 28,00; Tripack 22,00; Poster 29,00; Nypmphali 28,00; Amphinobi 28,00; 2 Pack Promo 15,00. All 7 currently `is_in_stock:false` ("Lire la suite"). `parent=6765` and `/products/6766` were not tried (to save requests; one working call suffices).
- Rule: for each listing item with `type == "variable"`, do NOT emit the parent; group the bulk-call results by `parent` and emit one Product per variation. Price/stock from the variation; release, category and pre-order tell inherited from the parent (title "Precommande", short_description release). If the variations call fails or returns a non-array, raise (never silently drop them). Fetch it only when the listing has a variable item.
- ids 6766–6772 are stable.

## Availability mapping
Pre-order tell is **the title word** `Précommande`/`Precommande` (accent-insensitive token): id 6370 ("Pokémon – ME4 – Chaos Ascendant – Tripack- Précommande – FR", in stock, "Envoi à partir du 12 juin 2026"), id 6700 ("Pokébox – Méga Puissances – Fr – Précommande", out of stock, "Sortie prévue le 28 août 2026"), and variable parent 6765. `is_on_backorder` is always false; add-to-cart text only mirrors stock (`Ajouter au panier` vs `Lire la suite`). The "Sortie prévue le …" short_description is weaker (also on Riftbound "Origines"); do not use alone.
- title has pre-order word AND `is_in_stock: false` -> Availability.COMING_SOON (announced, not orderable; e.g. 6700 and all 7 variations of 6765)
- title has pre-order word AND `is_in_stock: true` -> Availability.PREORDER (open; e.g. 6370)
- no pre-order word AND `is_in_stock: true` -> Availability.IN_STOCK
- no pre-order word AND `is_in_stock: false` -> Availability.OUT_OF_STOCK (sold-out items stay listed, so no `absence_means_unavailable`)

**Orderability signal:** `is_in_stock` (per variation for variable products; mirrored by `add_to_cart.text`). Caveat: the COMING_SOON -> PREORDER flip (false -> true on a "Précommande" title) has not been seen live; it is inferred from the stock boolean, and 6370 shows the open state exists. The shop may also drop "Précommande" from the title at release -> reads IN_STOCK.

> Reserve `PREORDER` for pre-orders orderable right now; pending ones are `COMING_SOON` so the flip fires PREORDER_OPEN. A price alone never means open.

## Implementation notes / gotchas
- `impersonate = "chrome"`; PoW is the core's job. Use `scraper/woocommerce.py` (`iter_products`, `parse_common_fields`, `format_price`); `allow_empty=False`, `strict=False` is fine (sold-out stays listed).
- Language: titles end "FR"/"Fr" (French) or "ENG" (Riftbound Unleashed Display); `classify.extract_language` is case-sensitive for short codes, which suits this.
- Riftbound items (6345 "Origines – Display – FR", 6263 "Unleashed – Display – ENG", category "Cartes, Riftbound") are not a tracked game: yield them and let `filters.is_target` drop them. Never use "Cartes" alone as category (omits the game).
- Titles contain `&#8211;` entities: unescape.
- 6710 and 6699 ("Collection Illustration Premiers Partenaires – Série 3 – …") have near-identical names; ids differ, fine.
- Fixture date 2026-10-04.

## Suggested skeleton
```python
@register
class UchotakuScraper(BaseScraper):
    name = "uchotaku"; base_url = "https://uchotaku.com"
    impersonate = "chrome"           # hashcash handled in core
    LIST_URL = base_url + "/wp-json/wc/store/v1/products?per_page=100"
    VAR_URL  = base_url + "/wp-json/wc/store/v1/products?type=variation&per_page=100"

    def fetch(self):
        items = list(iter_products(self, self.LIST_URL, allow_empty=False))
        items = [i for i in items if i["categories"] and not i.get("is_password_protected")]
        variations = {}
        if any(i["type"] == "variable" for i in items):
            for v in iter_products(self, self.VAR_URL, allow_empty=False):
                variations.setdefault(v["parent"], []).append(v)
        for i in items:
            if i["type"] == "variable":
                for v in variations.get(i["id"], []):
                    yield self._variation(i, v)  # "parent – label", own price/stock, parent's category/release
            else:
                yield self._simple(i)
    # availability(title, in_stock): preorder word + not in_stock -> COMING_SOON; + in_stock -> PREORDER; else IN_STOCK/OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "uchotaku" to SITES in config.py
- [ ] Write sites/uchotaku.py per field mapping above
- [ ] Add tests/test_uchotaku.py parsing fixtures/uchotaku.json + fixtures/uchotaku_variations.json (expect 17 categorised simple items + 7 variations = 24 yielded, 15 private excluded; 6766 -> "65,00 €" COMING_SOON; 6370 -> PREORDER; 6700 -> COMING_SOON)
- [ ] Verify: `.venv/bin/python run.py --site uchotaku --dry-run`
- [ ] Confirm pre-order states are split (COMING_SOON vs PREORDER on `is_in_stock`)
- [ ] Confirm per-run request count: 2 data requests (1 if no variable product) + PoW handshake only on a fresh session

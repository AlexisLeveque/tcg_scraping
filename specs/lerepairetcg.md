# Site spec: lerepairetcg

- **Base URL:** https://lerepairetcg.com
- **Listing URL(s):** `https://lerepairetcg.com/index.php?rest_route=/wc/store/v1/products&per_page=100&page=N`
- **Rendering:** JSON API (WooCommerce Store API). Platform confirmed WordPress 7.1.4 + WooCommerce 11.3.0 (meta generator tags), **plain permalinks** (`/?product=slug`, `/?product_cat=slug`), which is why `/wp-json/...` answers 404: the pretty `/wp-json/` rewrite does not exist. The same route works through `index.php?rest_route=`.
- **robots.txt / rate limits:** `/robots.txt` returns 404 (nothing to honour, no crawl-delay). No anti-bot: plain `curl` with a Firefox UA returned 200 on HTML and JSON (bypass rung 0, default browser headers; no `impersonate` needed). Keep the default `RATE_LIMIT_DELAY`.
- **Games covered & how distinguished:** Pokemon and One Piece (plus Lorcana, Riftbound, Dragon Ball, Wakfu, Altered, which the core ignores). Distinguished by category terms (see below). Single listing covers everything, so no `game_hint`.

## Pagination
`&per_page=100&page=N`. Response headers `X-WP-Total: 200`, `X-WP-TotalPages: 2` (verified: page 1 and 2 returned 100 each, 200 unique ids). Stop when the page returns fewer than 100 items / an empty array, or `page > X-WP-TotalPages`. Use the project's `scraper/woocommerce.py` guarded loop. Caveat: because of plain permalinks the URL already has a `?`, so params must be appended with `&` (the `link: rel=next` header is malformed: `...#038;per_page=100`; do not follow it, build URLs yourself). 100 is the Store API cap.

## Request budget
- **Listings to fetch per run:** 1 listing (the whole catalogue, all categories) = `/wc/store/v1/products`.
- **Max page size used:** `per_page=100` (WooCommerce Store API hard cap).
- **Estimated requests per run:** 1 listing x 2 pages = **2 requests/run** (200 products). No discovery request.
- **Redundant listings dropped:** per-category queries (`category=pokemon`, `one-piece`, ...) are dropped: the full catalogue is only 200 products, 2 pages, and category-filtering cannot reduce it below 2 pages for Pokemon (136 tagged `pokemon`) + One Piece (17 + 13 + 4 across `one-piece`/`produits-op-*`). Adding per-game queries would not be fewer requests. Do not use `?category=` (it misses uncategorized items; see memory note on Store API query shape).
- **Dedup note:** nothing discovered dynamically; ids are unique across pages (200/200).

## Product container
JSON array of objects at the top level (200 products across 2 pages). Fixture `fixtures/lerepairetcg.json` = page 1 (100 products). Use `scraper/woocommerce.py` `iter_products`/`parse_common_fields` (do not use `_fields`: it is lossy).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "5745" | numeric WP post id, stable |
| name | `p["name"]` (HTML-unescape: contains `&#8211;`, `&rsquo;`; also stray `\n` in "Tripack ...\n EB11", collapse whitespace) | "Display Méga Évolution ME1" | |
| url | `p["permalink"]` | "https://lerepairetcg.com/?product=display-mega-evolution-me1" | already absolute |
| price | `prices.price` minor units ("26999", `currency_minor_unit` 2) -> `"269,99 €"` via `woocommerce.format_price` | "269,99 €" | variable product (Display Heat Wave Arena SV9a, id 3158, 2 variations "scelle"/"no-shrink") has `price_range` min 94,99 / max 119,99; `prices.price` is the min, fine. Every product has a price; no "no price" wording seen |
| release | optional: regex `Date de sortie\s*:\s*(\d{1,2} \w+ \d{4})` over tag-stripped `description` | "10 octobre 2025" | French long date, only some products carry it |
| availability | derived from `is_in_stock` (+ release date heuristic, see below) | IN_STOCK | |
| image_url | `images[0]["src"]` | "https://i0.wp.com/lerepairetcg.com/wp-content/uploads/2026/05/Display-Riftbound-Unleashed.png?fit=1080%2C1080&ssl=1" | |
| category | join of `categories[].name` | "Pokémon Produits japonais Pokémon" | MUST carry game + type; see below |

### Category / game / language
Category terms seen (slug: count): pokemon 136, produits-japonais-pokemon 49, cartes-a-lunite 32 (SINGLES), produits-chinois 20, one-piece 17, autres-tcg 15, boosters-pokemon 14, produits-op-japonais 13, accessoires-protections 13, flammes-fantasmagoriques 7, wakfu 6, evolutions-prismatiques 5, produits-op-fr 4, dragon-ball 4, etincelles-deferlantes 4, riftbound 3, lorcana 3, altered 2. `precommandes` is a category in the nav but **no product in the API carries it** (0 products).
- **Game:** set `category` to the space-joined category names, so it always contains "Pokémon" or "One Piece" (the `pokemon` / `one-piece` terms are present on essentially every sealed Pokemon / OP item; a few Pokemon items carry only `boosters-pokemon` (name "Boosters Pokémon") or `produits-japonais-pokemon` (name contains "Pokémon"), and OP has `one-piece` + `produits-op-*`). Verify the tracked count in dry-run: the filter also sees the product name.
- **Type:** the type word lives in the product name ("Display", "ETB", "Booster", "Tripack", "Coffret"), which `classify`/`deals` read; category adds nothing for type, which is fine.
- **Singles (exclude):** drop products whose category slug is `cartes-a-lunite` (32 single cards, e.g. "Squirtle Pokemon Center 007/165", "Pikachu Summer Promo 2024 118SV-P"). A plugin-side exclusion of a product class the core cannot distinguish is the sanctioned filter (like japondemande). Also `accessoires-protections` (13) are accessories; leave those to the core (no game keyword mostly) or skip.
- **Language** (`language_hint`/`Product.language`): `produits-japonais-pokemon` and `produits-op-japonais` -> "jp"; `produits-chinois` -> "cn"; `produits-op-fr` and items with no import category -> French. Note: `produits-japonais-pokemon` is the JP stock, while OP "produits-op-japonais" contains items named "Display One Piece OP13 ..." (JP). Items in plain `pokemon` with codes EV/ME/EB (e.g. "Display Méga Évolution ME1") are French. Caveat: some JP/OP names carry no language tag in the title, so set the language from category per product.

## Availability mapping
- Sold out: `is_in_stock == false` (`stock_availability.text` "En rupture de stock", `add_to_cart.text` "Rupture de stock") -> Availability.OUT_OF_STOCK (77 of 200).
- Orderable now: `is_in_stock == true` (`stock_availability` "N en stock", `add_to_cart.text` "Ajouter au panier"; 122 + 1 variable "Choix des options") -> Availability.IN_STOCK.
- `is_on_backorder` is false on all 200; backorders are not used, so there is no "orderable pre-order" signal in the structured data.
- **Pre-order tell: none structured.** The shop has no `Preorder` tag, no backorder flag, no button text change, and the `precommandes` category is empty. The only trace is free text in `description` ("Pré-commande", "Expédié à partir de début octobre 2025", and a generic cart warning "articles en précommande ..." present on 8 products, including long-released ones such as Inferno X (M2), whose release date was 26 Sept 2025 and which is still in stock). That text is **stale and cannot be trusted**. Recommended rule: parse `Date de sortie : <date>` from the description; if the date is in the future (> today): `is_in_stock` -> `PREORDER`, not in stock -> `COMING_SOON`; otherwise plain IN_STOCK / OUT_OF_STOCK. At recon time (2026-11-15) no product has a future date, so this rule is unexercised and should be treated as best effort. Do NOT use the word "précommande" in descriptions as a signal.

**Orderability signal (state which field decides it):** `is_in_stock` (Store API boolean; equivalent to `add_to_cart.text`).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** With no pending/open signal in the data, only the future `Date de sortie` heuristic can distinguish; without a future date, do not emit `PREORDER` at all.

## Implementation notes / gotchas
- **Sold-out items are NOT hidden** (77 of 200 are listed as out of stock), so do **not** set `absence_means_unavailable`.
- **Not Shopify**; use `scraper/woocommerce.py`. Base the URL on `index.php?rest_route=/wc/store/v1/products` (not `/wp-json/`). Params go after `&`. `add_to_cart.url` in the JSON is junk (`/index.php?rest_route=...&add-to-cart=ID`); ignore it.
- Name HTML entities (`&#8211;`, `&rsquo;`, `&#038;`) and embedded newlines require `html.unescape` + whitespace collapse before use. The `id` must stay the numeric id (slugs get edited, e.g. a slug ending in `-copie`).
- Many listings are Japanese/Chinese imports (`produits-japonais-pokemon` 49, `produits-chinois` 20, OP JP 13); set language per category. Also contains non-target games and 4 duplicated-looking JP display SKUs in different shrink options (variable product): one product, take the min price.
- `description` is huge (some include pasted ChatGPT HTML); keep it out of anything persisted. Page 1 is ~870 KB, so 2 requests = ~1.7 MB/run (the `_fields` param is lossy; if bandwidth matters ask for `_fields=` only after verifying `images`/`categories` still arrive).
- Pre-order alerts are unlikely to fire from this shop until an explicit signal exists; re-check on the next drop (look for a `precommandes` category population or future `Date de sortie`).

## Suggested skeleton
```python
@register
class LeRepaireTCG(BaseScraper):
    name = "lerepairetcg"
    base_url = "https://lerepairetcg.com"
    impersonate = None  # plain requests worked
    API = base_url + "/index.php?rest_route=/wc/store/v1/products"

    def fetch(self):
        # woocommerce.iter_products guarded loop: per_page=100, page=1..N,
        # URL joined with '&' (the base already contains '?')
        for p in iter_products(self, self.API, per_page=100):
            slugs = {c["slug"] for c in p["categories"]}
            if "cartes-a-lunite" in slugs:      # singles
                continue
            fields = parse_common_fields(p)
            category = " ".join(c["name"] for c in p["categories"])
            language = "jp" if slugs & {"produits-japonais-pokemon", "produits-op-japonais"} \
                       else "cn" if "produits-chinois" in slugs else None
            availability = IN_STOCK if p["is_in_stock"] else OUT_OF_STOCK
            # optional: future "Date de sortie" -> PREORDER / COMING_SOON
            yield Product(id=str(p["id"]), name=clean(p["name"]), url=p["permalink"],
                          price=format_price(p["prices"]), availability=availability,
                          image_url=..., category=category, language=language)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lerepairetcg" to SITES in config.py
- [ ] Write sites/lerepairetcg.py per field mapping above (WooCommerce helper, `rest_route` URL)
- [ ] Add tests/test_lerepairetcg.py asserting parse of fixtures/lerepairetcg.json (page 1, 100 products; 0 singles after the `cartes-a-lunite` exclusion check)
- [ ] Verify: `.venv/bin/python run.py --site lerepairetcg --dry-run` (compare tracked count; expect ~170 sealed items minus non-target games)
- [ ] Confirm pre-order states are split (future `Date de sortie`: in stock -> PREORDER, out of stock -> COMING_SOON); no `PREORDER` otherwise
- [ ] Confirm per-run request count = 2 (per_page=100, 2 pages, no per-category fetches)

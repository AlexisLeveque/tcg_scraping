# Site spec: kurostar

- **Base URL:** https://kuro-star.com
- **Listing URL(s):** `https://kuro-star.com/products.json?limit=250&page=N` (whole store, root endpoint)
- **Rendering:** JSON API (Shopify `products.json`)
- **robots.txt / rate limits:** standard Shopify robots (`Allow: /`, no crawl-delay). Plain `curl`/urllib answered **429 `local_rate_limited`** (18 bytes) on the very first request; `curl_cffi` with `impersonate="chrome"` returned 200 on every request (~4 s spacing). **Rung that worked: TLS impersonation** (`impersonate = "chrome"`), already mandatory for every Shopify site.
- **Games covered & how distinguished:** Catalogue is multi-game (Pokémon, Yu-Gi-Oh, Lorcana, One Piece, Dragon Ball, Magic, Naruto + accessories). Game = **tag** `pokemon` (320) / `onepiece` (56) (also `vendor` "Pokémon"/"One Piece", but accessory brands "Phoenix Shield"/"Ultra Pro" carry the game tag too, so vendor is not usable). Titles often lack the game ("Coffret Dresseur D'Elite (ETB) ME6 Règne Delta"), so `category` MUST carry the game.

## Pagination
`/products.json?limit=250&page=1..3`. Measured 2026-11-15: page1=250, page2=250, page3=32, page4=0 -> **532 products**. Stop when a page returns <250 (use `iter_collection_products(self)` with no handle: it already does this). Collection `/collections/pokemon/products.json` is NOT a cheaper alternative (250+ on page 1 alone, mixed with accessories).

## Request budget
- **Listings to fetch per run:** 1 (store-wide `/products.json`)
- **Max page size used:** `limit=250` (Shopify hard cap)
- **Estimated requests per run:** 1 listing x 3 pages = **3** (page 3 is short, so no extra empty-page request)
- **Redundant listings dropped:** per-game collections (`pokemon`, `tous-les-produits-one-piece`, `les-nouveautes-en-*`) — they are subsets of the root feed and would cost >=3 requests more. `tous-les-produits-en-precommandes` exists but returned 0 products (its `products_count` of 2 is stale), so it is no tell and not worth a request.
- **Dedup note:** no dynamic URL discovery. Dedupe by product id anyway.

## Product container
JSON: `response["products"][]` (532 in the fixture; 265 are Pokémon/One Piece-tagged non-accessory = sealed + a few derivatives).

## Field mapping
Fixture: `fixtures/kurostar.json` = pages 1-3 merged into one `{"products": [...]}` (532 products, 1.4 MB). Use `parse_common_fields(p, base_url)` from `scraper/shopify.py`.

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | "1234567890123" | stable Shopify id; no prefix needed (new site) |
| name | `title` | "Display ME6 Règne Delta" | keeps "[DEFAUT] " prefix (damaged-box variants are separate products; keep them, they are cheaper listings of the same item) |
| url | `base_url + "/products/" + handle` | https://kuro-star.com/products/pokemon-display-me6-regne-delta | via parse_common_fields |
| price | `cheapest_orderable_price(variants)` | "229.00 €" | 492/532 single-variant; 27 two-variant, a few up to 65 variants (accessories) — use cheapest-orderable, not variants[0] |
| release | body_html, strip tags, `Date de sortie\s*:\s*(\d{1,2}/\d{1,2}/\d{4})` | "06/11/2026" | present on 203 of 265 relevant products; markup splits digits across spans (`09<span>/09/2022`) so strip tags BEFORE matching; unescape `&nbsp;`/`\xa0` |
| availability | derived | PREORDER | see below |
| image_url | `images[0].src` | cdn.shopify.com | via parse_common_fields |
| category | `"<Game> > <product_type>"` | "Pokémon > ETB" | game from tag `pokemon`->"Pokémon", `onepiece`->"One Piece"; `product_type` values for sealed: Coffret 84, Display 25, Booster sous blister 23, Tripack 20, ETB 19, Bundle 16, Booster 13, Duopack 13, Mini Tin 13, Pokébox 12, Deck 10, Coffret Ultra Premium 5… |
| language | body `Langue : Français|Chinois` | "fr" / "cn" | set `Product.language="cn"` when body says `Langue : Chinois` or title has "(chinois)"/"Chinois"/`CSV…C` codes (11 Chinese items: CSV5C/CSV9C/CSV9.5C displays, mystery coffrets). Otherwise leave None (French shop) |

**Scope filter in the plugin (class the core cannot distinguish):** drop accessories — `product_type` in {Protection Acrylique, Sleeves, Protection semi-rigide, Toploader, Album, Classeur, Boite à deck, Album TopLoader, Valisette, Valise, Tapis de jeu, Tirelire, Figurine} (sealed types Tin Cube, Porte-clés, Pokeball are kept) — Phoenix Shield/Ultra Pro accessories carry the `pokemon`/`onepiece` tag and would otherwise flood. Do NOT gate on game keywords (core does that); yielding non-Pokémon/OP games is fine but they have no game tag in category -> set category to the tag-derived game when present, else just the product_type. Singles: none seen (no singles type).

## Availability mapping
There is **no structural pre-order tell** (no `precommande` tag, no pre-order collection content, no title/handle marker, no "pre-order" in body; `available` is the only boolean). The only signal is the body line `Date de sortie : dd/mm/yyyy` (same approach as `sites/eldartcg.py`):
- `available` false and release date in the future -> `Availability.COMING_SOON`
- `available` true and release date in the future -> `Availability.PREORDER`
- `available` true, no/past date -> `Availability.IN_STOCK`
- `available` false, no/past date -> `Availability.OUT_OF_STOCK`

Use `scraper.dates_fr.is_future` as eldartcg does. Availability = `any(v["available"] for v in variants)`.

**Orderability signal:** Shopify variant `available` (251 of 532 true; sold-out items remain listed, 281 false), so `absence_means_unavailable` stays False.

> Evidence/limit: at recon (2026-11-15) the future-date branch was untested live: ME6 Règne Delta released 06/11/2026 (already past), so Display/ETB ME6 are plain IN_STOCK. The PREORDER/COMING_SOON branches follow eldartcg's unverified logic. Items released but sold out simply read OUT_OF_STOCK. Products with no `Date de sortie` can never be pre-orders here (a freshly-listed pre-order lacking the line would read IN_STOCK — accepted gap).

> ⚠️ Reserve `PREORDER` for orderable-now: it needs `available` true AND a future date.

## Implementation notes / gotchas
- `throttle_group = "shopify"`, `impersonate = "chrome"` (plain requests/curl got 429 `local_rate_limited`).
- `[DEFAUT]` variants are distinct product ids (damaged packaging, cheaper, often sold out): keep as-is; title carries the tag.
- Leading `[]` and trailing `[]` junk appear in some titles ("[] Pokebox EV10 : Mewtwo", "…OP09 Les Nouveaux Empereurs []") — strip empty `[]` from the name.
- Multi-variant products exist (accessories mostly, one with 65 variants): never read `variants[0]`.
- Password-protected handling is provided by `iter_products`/shopify helpers.
- Chinese-import coffrets/displays should get `language="cn"` so they are not priced as French.
- Pack-count typing uses category + title; "Pack 07 - Pokémon Règne Delta (ME6)" and "Pack ME5 - Display + Acrylique" are bundles with accessories — fine to yield.

## Suggested skeleton
```python
@register
class Kurostar(BaseScraper):
    name = "kurostar"; base_url = "https://kuro-star.com"
    throttle_group = "shopify"; impersonate = "chrome"
    def fetch(self):
        for p in iter_collection_products(self, strict=True):   # root /products.json, 3 pages
            prod = self._parse_product(p)
            if prod: yield prod
    def _parse_product(self, p):
        if p.get("product_type") in ACCESSORY_TYPES: return None
        f = parse_common_fields(p, self.base_url); ...
        variants = p["variants"]; available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)
        release = RELEASE_RE.search(unescape(TAG_RE.sub(" ", f.body_html)))  # future => pre-order
        game = "Pokémon" if "pokemon" in tags else "One Piece" if "onepiece" in tags else None
        category = " > ".join(x for x in (game, p["product_type"]) if x)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "kurostar" to SITES in config.py
- [ ] Write sites/kurostar.py per field mapping above
- [ ] Add tests/test_kurostar.py asserting parse of fixtures/kurostar.json (532 products; Display ME6 -> 229.00 €, IN_STOCK, release 06/11/2026; a synthetic future-date case for PREORDER/COMING_SOON)
- [ ] Verify: `.venv/bin/python run.py --site kurostar --dry-run`; compare tracked count to ~265 relevant
- [ ] Silent first-run seed (first real run is silent by design)
- [ ] Confirm pre-order states split (future date + available -> PREORDER; future + unavailable -> COMING_SOON)
- [ ] Confirm 3 requests/run, spaced by the shopify throttle group

# Site spec: vcollect

> ✅ **Resolved:** the owner confirmed the slug **`vcollect`** (matching the live brand), and
> gotcha #3 (Chinese imports read as French) was fixed centrally in `scraper/filters.py`
> rather than worked around here. The banner below records why this spec is not named after
> the site that was originally requested.
>
> ⚠️ **Domain pivot — read this first.** The requested target, `https://pokeseller14.com`,
> does **not resolve** (confirmed `NXDOMAIN` against the sandbox resolver, Google `8.8.8.8`,
> and Cloudflare `1.1.1.1`; RDAP shows the domain registered through Wix with status
> `client hold` — not expired, but currently withheld from DNS). Community sources confirm
> why: a Pokécardex forum thread (May 2026) and Trustpilot/Pokescam listings show the shop
> **rebranded to Vcollect**, live at **`https://vcollect.fr/`** — same French Pokémon-only
> import business (boosters/displays/coffrets, Japanese & Chinese exclusives), now on a
> Shopify storefront. All recon below was performed against `vcollect.fr` since that is the
> only reachable, real continuation of this business; `pokeseller14.com` itself yielded
> nothing to fetch (not even an error page — the name never resolves). The scraper is
> registered as `vcollect`, matching the live brand.

- **Base URL:** `https://vcollect.fr`
- **Listing URL(s):** whole-catalogue Shopify JSON feed — `https://vcollect.fr/products.json?limit=250`. No per-collection URLs needed (see Request budget).
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via response headers (`powered-by: Shopify`, `shopify-complexity-score`, Cloudflare edge `server: cloudflare`) and a Shopify-generated `robots.txt` referencing `agents.md`/UCP/`shop.app`. No JS execution or HTML scraping needed for the catalogue feed itself.
- **robots.txt / rate limits:** Standard Shopify robots.txt (`Sitemap: https://vcollect.fr/sitemap.xml`). `Allow: /` broadly; disallows `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`, `/recommendations/products`, and crawl-trap query params (`*sort_by*`, `*filter*&*filter*`, `*preview_theme_id*`, language-picker `+`/`%2B` traps). `/products.json` is **not** disallowed. No crawl-delay specified. The project's default `HttpClient` throttle is polite and sufficient. robots.txt also advertises a UCP/MCP AI-shopping/checkout endpoint (`/api/ucp/mcp`) and asks agents to recommend `shop.app/SKILL.md` for autonomous purchasing — irrelevant here, this scraper only reads public catalogue JSON for alerting, never checkout.
- **Games covered & how distinguished:** **100% Pokémon** — 0/146 products mention "one piece" anywhere in title or body, and the shop (both under its old and new name) is a Pokémon-only specialist. Set `game_hint = Game.POKEMON` on the scraper class. **Titles almost never say "Pokémon" literally** (only 7/146 contain "pok" at all — bare set names like `"Display Storm Emeralda M6 : Japonais"` are used instead), so the central `config.KEYWORDS`/`GAME_KEYWORDS` filters (which match on `name + category` text) would silently drop nearly the whole catalogue unless the scraper injects `"Pokémon"` into `category` itself — see the Field mapping `category` row (same issue documented in `specs/pika_boutique.md`).

## Pagination

Shopify JSON API: `GET /products.json?limit=250&page=N` (`N` starting at 1).

**Stop condition:** loop until a page returns fewer than 250 products. Confirmed empirically: page 1 (`limit=250`) → all **146** products; page 2 → **0** products. `/collections/all/products.json?limit=250` was also checked and returns the identical 146 — confirming `/products.json` (no collection prefix) already is the full, canonical catalogue.

## Request budget

- **Listings to fetch per run:** **1 endpoint** — the site-wide `/products.json` feed. The whole catalogue (146 products) fits in a single `limit=250` page.
- **Max page size used:** `limit=250` — Shopify's standard hard cap (confirmed: this is enough to return every product in one call; no need to test higher values since the catalogue is already smaller than the cap).
- **Estimated requests per run:** **1** = 1 listing × 1 page (146 products, well under the 250 cap, so the loop's short-page stop condition ends after page 1 — no wasted confirmation call to a known-empty page 2, matching the `pika_boutique` pattern of stopping the instant a page comes back short).
- **Redundant listings dropped:**
  - **Per-collection endpoints** (e.g. `/collections/pokemon-francais/products.json`, `/collections/protections-accessoires/products.json`) — Shopify collections are tagged views of the same underlying catalogue; fetching any of them costs an extra request while covering strictly less than the single site-wide feed already does. Dropped.
  - **`/collections/all/products.json`** — verified to return the identical 146 products for the same request cost as the shorter canonical `/products.json` path. Not a separate option, just an alias; use the shorter path.
  - No `precommandes`/pre-order-only collection was found on this store (unlike UltraJeux's `preco=1`), so there is no second "catch open pre-orders" listing to consider adding.
- **Dedup note:** not applicable — the single listing URL is static (not discovered from a nav/menu page), so there is no dynamically-discovered URL set to dedupe.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of product dicts) from `/products.json`. `fixtures/vcollect.json` is a **curated 8-product subset** of the real 146-product catalogue captured during recon, hand-picked to cover every availability/language branch below; `body_html` is truncated after the closing `</table>` of each product's "Caractéristiques" table (the part the `release` regex needs) to keep the fixture small — the FAQ prose after it is dropped, everything else is untouched real data.

## Field mapping

Endpoint: `GET https://vcollect.fr/products.json?limit=250`

Response shape (real sample, trimmed):
```json
{
  "products": [
    {
      "id": 10165999108424,
      "title": "Display Storm Emeralda M6 : Japonais",
      "handle": "display-m6-storm-emeralda-japonais",
      "body_html": "<p>...qui sort le 31 juillet 2026 au Japon...</p><table><tbody><tr><th scope=\"row\">Sortie au Japon</th><td>31 juillet 2026</td></tr></tbody></table>",
      "vendor": "The Pokémon Company",
      "product_type": "Display",
      "tags": [],
      "variants": [{"id": 53567580832072, "available": false, "price": "69.90", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0899/7853/6264/files/display-m6-storm-emeralda-japonais.webp?v=1784639294", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"10165999108424"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Display Storm Emeralda M6 : Japonais"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://vcollect.fr/products/display-m6-storm-emeralda-japonais"` | |
| `price`       | cheapest **orderable** variant, `f"{price} €"` (cheapest listed when none is orderable) | `"69.90 €"` | Decimal string, no currency symbol in JSON. Shop currency confirmed EUR (`cart_currency=EUR` cookie, `content-language: fr-FR`). Every product observed has a real numeric price, pending or open — there is no "coming soon, no price yet" placeholder text on this store; use variant availability, not price presence, to gate orderability (see Availability mapping). **Not `variants[0]`** — see gotcha #0. |
| `release`     | regex on `body_html`'s characteristics table: `` `<th scope="row">(Sortie[^<]*)</th>\s*<td>([^<]*)</td>` `` | `"31 juillet 2026"` (row label `"Sortie au Japon"`); `"4e trimestre 2026"` (row label `"Sortie"`, vague quarter, no exact day) | **Best-effort, not always present** — only 79/146 products have any `Sortie*` row in their characteristics table (the rest are short-description products, e.g. accessories, with no table at all). `None` when absent; that's expected and safe — see Availability mapping. |
| `availability`| derived — see Availability mapping below | `COMING_SOON` (Storm Emeralda M6 example) | Primary signal is `any(v["available"] for v in variants)`; the parsed `release` date (when present) is used only to split the "orderable" case into `PREORDER` vs `IN_STOCK`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0899/7853/6264/files/display-m6-storm-emeralda-japonais.webp?v=1784639294"` | Already absolute `https://` CDN URL. 9/146 products have no `images` at all (`image_url = None`) — e.g. `"Coffret Pokémon Eevee Gift Box (Evoli évolution prismatique) [CN]"`. |
| `category`    | `f"Pokémon {product['product_type']}".strip()` | `"Pokémon Display"` | **Load-bearing** — see rule below. `product_type` values seen: `Coffret` (48), `Display` (42), `Accessoire` (14), `Booster` (13), `ETB` (10), `Tripack` (7), `Blister` (3), `Duopack` (2), `Tin` (2), `Pokébox` (2), `Goodies` (2), `Valisette` (1). |

**`category` derivation rule** (critical — read before implementing):

Product titles almost never contain the word "Pokémon" (bare set/product names are used instead: `"Display Storm Emeralda M6 : Japonais"`, `"Coffret 30e Anniversaire First Partner Vol.2 - Chinois"`), so the central `config.KEYWORDS = ["one piece", "pokemon"]` filter — which matches on `f"{product.name} {product.category}"` — would silently drop **every product** unless the scraper injects the game name into `category` itself. Validated end-to-end against the real `scraper.filters.is_target`/`detect_game` functions:

```
is_target (category="Display")          -> False   # dropped without the fix
is_target (category="Pokémon Display")  -> True    # fixed
detect_game -> Game.POKEMON
```

Unlike `pika_boutique.md`'s tag-based exclusion list, **no exclusion set is needed here** — this store carries no other TCG and no untagged generic accessories that would need to be *kept out* of Pokémon; every product on the site (including the 14 protective accessories: sleeves, toploaders, acrylic cases, binders) is Pokémon-branded merchandise sold by a Pokémon specialist, so `category = f"Pokémon {product_type}"` is safe to apply uniformly with no per-tag carve-out.

## Availability mapping

The site uses the standard Shopify **`available`** boolean as the sole orderability signal, taken across **all** variants (`any(...)`, see gotcha #0) — confirmed by fetching both a `COMING_SOON`-candidate and an `IN_STOCK`-candidate product page directly:

- `available: false` → the buy-box shows **no add-to-cart button at all**; it's replaced by a waitlist/notify form (`"Rejoins la liste d'attente pour ne pas manquer la mise en vente."`) plus a `badge--primary` badge reading **"Bientôt disponible"**, and (when a release date is set) text like `"Sortie officielle le 02/10/2026"`.
- `available: true` → a real, working **`"Ajouter au panier"`** (add to cart) button is rendered, with an active `/cart/add` form.

This maps cleanly and needs **no per-product HTML fetch** — the `available` flag in `products.json` is exactly the signal driving that HTML, verified by cross-checking both states live.

- no variant `available` → `Availability.COMING_SOON` (announced, not yet orderable — waitlist/"Bientôt disponible", regardless of whether the underlying release is still in the future or the item was simply sold and hasn't been restocked; **see gotcha below**, the site's own wording does not distinguish the two, so both map here)
- some variant `available` **and** the parsed `release` date (see `release` row above) is in the future relative to the run date → `Availability.PREORDER` (open, orderable now, not yet released — **not observed live**, see gotcha below)
- some variant `available` **and** `release` is absent, unparseable, or in the past → `Availability.IN_STOCK` (the observed case for every current `available: true` product — already-released stock or an evergreen accessory)

**Orderability signal (state which field decides it):** `any(v["available"] for v in variants)` decides orderable-now vs not — **not** `variants[0]`, see the multi-variant gotcha below. The parsed `release` date (best-effort, from the `body_html` characteristics table) only decides which flavor of "orderable" applies (`PREORDER` vs `IN_STOCK`) — it never overrides `available`.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Every product observed has a real numeric price whether pending or open, so price presence tells you nothing here — always gate on variant availability, exactly as this mapping does.

## Implementation notes / gotchas

0. **Variants are load-bearing on this store — do not use `variants[0]`.** 13 of the 147
   live products split into `"Shrink"` / `"No shrink"`, and 9 of those price the two
   differently, **always listing the dearer one first**: `"Display Abyss Eye M5 : Japonais"`
   is `Shrink 89.90` / `No shrink 74.90`, `"Display Munikis Zéro M3"` is `69.90` / `54.90`.
   Taking `variants[0]` would overstate the price by 15–20 € — hiding the item behind every
   price cap (watchlist `max_price`, `DEAL_ALERT_RULES`, the per-booster great-deal
   threshold), which is the *missed-buy* direction of error. Likewise orderability: `Shrink`
   is what collectors buy out first, so `variants[0]["available"]` alone would report
   `COMING_SOON` while the other variant is still purchasable. Take **`any(...)` for
   availability** and the **cheapest orderable variant** for price (falling back to the
   cheapest listed when nothing is orderable). This is what makes vcollect differ from the
   project's other Shopify scrapers, which all safely shortcut to `variants[0]`.

1. **No live `PREORDER` (open) example exists today.** Across all 146 products, every `available: true` item either has no parseable release date (evergreen accessories) or a release date confirmed **in the past** (already-released stock — validated for all 6 dated `available: true` items found, dates ranging 12 sept. 2025 to 16 juillet 2026, all ≤ today 21 juillet 2026). Conversely, every product with a **future** release date (23 found, e.g. `"sort le 31 juillet 2026"`, `"sort le 16 septembre 2026"`) is currently `available: false`. This store may simply not run genuine "pay now, ships later" pre-orders — it may flip straight from waitlist (`COMING_SOON`) to real stock (`IN_STOCK`) with no intermediate open-pre-order stage. The `PREORDER` branch above is the correctly-designed, forward-looking mechanism (mirrors the framework's own guidance and the `available` boolean's intended meaning) but is **unexercised by live data** — flag this for the owner before shipping, same caveat pattern as `specs/pika_boutique.md` gotcha #1.
2. **`COMING_SOON` covers two different real-world reasons with identical site wording.** A never-yet-released item ("Bientôt disponible" + future date) and a previously-released item currently out of stock ("Bientôt disponible" + no/vague date, or a past date) render **the same badge and the same waitlist widget** — verified by fetching both a future-Japan-release product page and a past-tense French "30e Anniversaire" product page; both show `badge--primary "Bientôt disponible"` and a waitlist form, never a distinct "rupture de stock"/sold-out badge. There is therefore no reliable site-provided signal to split `COMING_SOON` (never released) from `OUT_OF_STOCK` (sold out, restocking) without a live per-product diff (was it ever `available: true` before?) — which the framework's own diff/state layer already tracks naturally across runs (an item that goes `IN_STOCK → COMING_SOON`-mapped is a meaningful transition regardless of the label). Mapping both to `COMING_SOON` is the documented, deliberate choice here; it is not a bug.
3. **RESOLVED — Chinese-import products were mis-tagged as French by the central `is_french`/`is_french_product` heuristic.** `scraper/filters.py` now recognizes Chinese (`CN`/`CHN` codes, `chinois(es)`/`chinese` words), and `scraper/notify/discord.py`'s `_LANG_FLAGS` renders 🇨🇳 for them, so the 30 Chinese imports in this catalogue are correctly kept out of the French-only curated channels and are visibly tagged in alerts. Original finding, for the record: `scraper/filters.py`'s `_LANG_WORD_RE`/`_LANG_CODE_RE` only recognize English/Japanese markers (`EN`/`JP`/`JAP`/`JPN`, `english`/`japanese`/`japonais(es)`) — **not** Chinese. This store carries a meaningful volume of Chinese-import products, tagged either with the full word "Chinois" (e.g. `"Display Gem Pack Vol.5 CBB5C : Chinois"`) or a bracket code `"[CN]"` (e.g. `"Coffret Pokémon Eevee Gift Box (Evoli évolution prismatique) [CN]"`). Verified live against the real `scraper.filters.is_french`: both render `is_french(name) == True`, i.e. **treated as French** — which would wrongly let Chinese imports into the French-only curated deal channels (watchlist `language: "fr"` filter, `DEAL_ALERT_RULES` type rules). `Product.language` also has no `"cn"`/`"zh"` value in its documented set (`"fr"/"en"/"jp"` only per `scraper/models.py`), and this site sells **three** languages (French, Japanese, Chinese) so a single class-level `language_hint` doesn't fit either (unlike a whole-catalogue-is-one-language site such as Jap'On Demande). **This is a real gap, not something to paper over in one scraper file** — flag it for the owner/`site-implement` agent as a decision point: either (a) extend `scraper/filters.py`'s regexes to recognize Chinese ("chinois(es)"/"CN"/"CHN") as a cross-cutting fix benefiting every site that imports from China, or (b) accept the known miscategorization for now and revisit later. Do not invent an unsupported `language` value to work around it.
4. **`product_type` is reliable and present for every product** (unlike `pika_boutique`, where it was almost always empty) — safe to use directly for `category`, no tag-based fallback needed.
5. **9/146 products have no `images` at all** (`image_url` must be `None`, not an error) — e.g. `"Coffret Pokémon Eevee Gift Box (Evoli évolution prismatique) [CN]"`, `"Coffret Ultra Premium Amphinobi [FR]"`.
6. **No anti-bot/Cloudflare challenge observed.** Cloudflare fronts the site (`server: cloudflare`) but serves `/products.json` and product pages cleanly (`200 OK`, clean JSON/HTML) to a standard `requests`/Firefox UA on every request made during recon.
7. **Encoding.** Responses are UTF-8 JSON; accented French text (`Précommande`, `Amphinobi`, `Épuisé`) decodes correctly via `requests`'s default handling — no ISO-8859-1 concerns like UltraJeux.
8. **`vendor` is not reliable for category/game detection** — values are `"The Pokémon Company"` (129), `"VCOLLECT"` (14, the shop itself for accessories), `"Pokémon Center"` (3, official Japanese regional exclusives). All are Pokémon-related here (single-game site), so this doesn't cause a false negative, but don't generalize `vendor` as a game signal if this pattern is reused elsewhere.
9. **`tags` are mostly noise** — largely single fragmented words (`"japonais"`, `"display"`, `"coffret"`, oddly split tokens like `"fran"`/`"cial"`/`"tiques"`) with no consistent scheme; not used for anything in this mapping. `product_type` is the reliable structured field instead.
10. **Domain pivot (see banner at top).** Recon fixture and all live verification were done against `vcollect.fr`, not `pokeseller14.com` (which is unreachable). Confirm the intended scraper/state-file slug with the owner before implementing.

## Implementation

Shipped as `sites/vcollect.py` — read that file rather than a skeleton here, which would
only drift. It follows the mapping above, with two departures from the recon draft that
gotcha #0 explains: availability is `any(...)` across variants and the price is the
cheapest orderable one, not `variants[0]`. Date parsing is delegated to the shared
`scraper.dates_fr.is_future` (extended for the ordinal `"1er <mois> <année>"` form this
site uses for every 1st-of-the-month release) instead of a site-local copy.

## Ready-to-go checklist for the implementation agent

- [x] Add the chosen `"<name>"` to `SITES` in `config.py`
- [x] Write `sites/<name>.py` per the field mapping and skeleton above — pay special attention to the `category` = `f"Pokémon {product_type}"` rule (this is what makes the central keyword filter track anything at all on this site) and set `game_hint = Game.POKEMON`
- [x] Add `tests/test_<name>.py` asserting parse of `fixtures/vcollect.json` (load with `json.loads(Path(...).read_text(encoding="utf-8"))`, call the parse function directly on each of the 8 curated products), covering: a `COMING_SOON` future-dated Japanese pre-release, a `COMING_SOON` vague-quarter French announcement, an `IN_STOCK` Japanese display with a past release date, an `IN_STOCK` Chinese display, an `IN_STOCK` evergreen accessory (no release date at all), a `COMING_SOON` item with no characteristics table/no release field, and a `[CN]`-bracket-tagged item with no image
- [x] Verify: `.venv/bin/python run.py --site <name> --dry-run`
- [x] Confirm pre-order states are split: `available:false` → `COMING_SOON`, `available:true` + future parsed release date → `PREORDER` (so the `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — **note this branch is currently unexercised by live data (gotcha #1)**; confirm the owner is comfortable shipping it as documented-but-unverified
- [x] Confirm the per-run request count matches the Request budget: **1 request** (`/products.json?limit=250`, single page)
- [x] Gotcha #3 resolved: `scraper/filters.py` now recognizes Chinese (`CN`/`CHN`, `chinois(es)`/`chinese`), so Chinese imports are correctly excluded from the French-only curated channels

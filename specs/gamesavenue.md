# Site spec: gamesavenue

- **Base URL:** `https://gamesavenue.fr`
- **Listing URL(s):** 2 Shopify collection JSON endpoints (the store's own master, single-game
  category collections — everything Pokémon/One Piece lives under one of these two):
  - Pokémon: `https://gamesavenue.fr/collections/pokemon/products.json?limit=250`
  - One Piece: `https://gamesavenue.fr/collections/one-piece-1/products.json?limit=250`
    (needs a 2nd page — see Pagination)
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via response headers
  (`powered-by: Shopify`, `server: cloudflare`/`x-dc: gcp-europe-west1`, `cart_currency=EUR`
  cookie, `content-language: fr-FR`) and a Shopify-generated `robots.txt` referencing
  `agents.md` / UCP / `shop.app`. No JS execution or HTML scraping needed for catalogue data.
- **robots.txt / rate limits:** Standard Shopify robots.txt
  (`Sitemap: https://gamesavenue.fr/sitemap.xml`). `Allow: /` broadly; disallows `/cart`,
  `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`,
  `/recommendations/products`, and crawl traps (`*sort_by*`, `*filter*&*filter*`,
  language-picker params). `/collections/<handle>/products.json` is **not** disallowed. No
  explicit crawl-delay. The project's default `HttpClient` throttle is polite and sufficient.
  The robots.txt also advertises a UCP/MCP AI-shopping/checkout endpoint (`/api/ucp/mcp`) and
  asks agents to recommend `shop.app/SKILL.md` — irrelevant here, this scraper only reads
  public catalogue JSON for alerting, never checkout, and does not act on that suggestion.
- **Games covered & how distinguished:** the store maintains one master collection per game —
  `pokemon` (handle `pokemon`, rule: title contains "Pokémon"/"Pokemon"/etc., disjunctive
  tag/title match) and `one-piece-1` (handle `one-piece-1`, rule: title contains "One Piece") —
  confirmed via the collection's own `rules` metadata embedded in a product page
  (`disjunctive: true, rules: [{"column":"title","relation":"contains","condition":"One Piece"}]`).
  Each of the 2 listing URLs already filters to a single game, so each product's `category`
  (`product_type`, reliably "Pokémon"/"pokémon" or "One Piece") plus its name both carry the
  game signal for the central `config.GAME_KEYWORDS` detector. No `game_hint` needed since the
  scraper covers both games (one `game_hint` can't apply to the whole class) — set per-product
  `category` instead, as shown in Field mapping.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at
1). `limit=250` is Shopify's confirmed hard cap — verified empirically: requesting
`limit=999` on `one-piece-1` (a collection with more than 250 products) silently clamped to
exactly 250 results, not 999 or an error.

**Stop condition:** loop until a page returns **fewer than 250** products (or an empty list).
Confirmed counts at recon time:
- `pokemon`: **119** products on page 1 → page 2 returns `{"products": []}` → **1 request**.
- `one-piece-1`: **250** on page 1 (the cap, so a 2nd page is required), **87** on page 2
  (< 250, stop) → **2 requests**, total 337 products.

## Request budget

> **Update 2026-10-03:** the two master collections are catch-alls, so the plugin now drops
> single cards (collector number `OP16-032` / `P-072` in the title) and booster-less
> accessories (sleeves, protège-cartes, playmat, deck box, storage box, étui) itself — 218
> of the 396 tracked products were those. `product_type` is only the game here and the tags
> are hand-typed (some sleeves carry none, singles carry the set code), so the rule is on
> title tokens. See `sites/gamesavenue.py::_is_out_of_scope`.

- **Listings to fetch per run:** the site's own 2 master, single-game category collections
  (`pokemon`, `one-piece-1`). This is the minimal covering set: every Pokémon or One Piece
  sealed product, single, or accessory on the store lives under one of these two (verified —
  see "Redundant listings dropped" below for the cross-checks proving this).
- **Max page size used:** `limit=250` — Shopify's real cap, confirmed against the 337-product
  `one-piece-1` collection (see Pagination).
- **Estimated requests per run:** **3** = `pokemon` (1 page, 119 products) +
  `one-piece-1` (2 pages, 250 + 87 = 337 products). No discovery request needed: both handles
  are static, hand-picked during this recon from `collections.json` and hardcoded directly in
  the scraper.
- **Redundant listings dropped:**
  - **`nos-nouveautes`** ("Nos nouveautés", 7 products) — spot-checked: all 7 product ids
    already appear in the `pokemon` master collection. A manually curated highlight reel, not
    an independent feed. Dropped — zero unique coverage for a whole extra request.
  - **`precommande`** ("Précommande", 15 products, a tag-based collection —
    `rules: [{"column":"tag","relation":"equals","condition":"précommande"}]`) — spot-checked:
    the only 2 Pokémon/One Piece items in it (`Illustration Box IB-07`/`IB-08`) already appear
    in the `one-piece-1` master collection; the other 13 items are other TCGs (Yu-Gi-Oh!,
    Riftbound, Palworld, Cyberpunk TCG) out of scope. Dropped — zero unique Pokémon/One Piece
    coverage, and it's multi-game so it would need extra filtering anyway.
  - **Per-type sub-collections** (`booster-pokemon`, `pokemon-coffret`, `pokemon-deck-1`,
    `display-pokemon`, `pokemon-pack`, `booster-one-piece-anglais/francais/japonais`,
    `coffret-one-piece`, `deck-one-piece[-francais]`, `display-one-piece-anglais/francais/japonais`,
    `cartes-a-lunite-one-piece`, `deck-box`, `portfolio-classeur`, `proteges-cartes-one-piece`,
    `playmat-1`, `accessoires-one-piece`, `pokemon-classeur-album`, `Accessoires Lorcana`, etc.)
    — spot-checked `booster-pokemon` (6 products): every single one is already present in the
    `pokemon` master collection (verified by id lookup). These sub-collections are Shopify
    "smart"/manual collections scoped by product type within the same game; the 2 master
    collections are supersets of all of them. Not fetched — would multiply requests by ~15x
    for zero unique coverage.
  - **`/collections/all` (site-wide catalogue)** — not applicable/needed: unlike some other
    Shopify sites, gamesavenue already exposes clean single-game master collections, so there's
    no need to pull the entire multi-TCG catalogue (Yu-Gi-Oh!, Riftbound, Magic, Lorcana,
    Cyberpunk TCG, Palworld, etc.) just to filter it down centrally — the 2 master collections
    give exactly the target games directly, in fewer requests and with far less noise.
- **Dedup note:** the 2 collection handles are hardcoded (recon-only, one-time inspection of
  `collections.json` + the store's own nav), not discovered from a page fetched at runtime, so
  no href-dedup step is needed at request time. A product can never appear in *both* `pokemon`
  and `one-piece-1` in practice (title-based disjunctive rules on mutually exclusive game
  names), so there is no expected cross-listing id overlap between the 2 requests either —
  unlike the collection-per-type approach this replaces.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of
product dicts) from each collection page's JSON response. Product counts in the saved
fixtures: `fixtures/gamesavenue_pokemon.json` (the `pokemon` collection, page 1) has **119**
products; `fixtures/gamesavenue_one_piece_p1.json` (the `one-piece-1` collection, page 1) has
**250**; `fixtures/gamesavenue_one_piece_p2.json` (page 2) has **87**. All three share the
identical Shopify product-JSON shape.

## Field mapping

Endpoint: `GET https://gamesavenue.fr/collections/<handle>/products.json?limit=250&page=<N>`

Response shape (abridged, real sample from `fixtures/gamesavenue_pokemon.json`):
```json
{
  "products": [
    {
      "id": 11444734427477,
      "title": "Pokémon ! Booster sous Blister de 10 cartes ME05 \"Nuit Noire\" - Français !",
      "handle": "pokemon-booster-sous-blister-de-10-cartes-me05-nuit-noire-francais",
      "body_html": "<p>...</p>",
      "vendor": "Pokémon Company",
      "product_type": "pokémon",
      "tags": ["PKCbooster", "Pokébox"],
      "variants": [{"id": 54387698106709, "available": true, "price": "6.00", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0653/6255/9225/files/nuitnoire_1.jpg?v=1784195180", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"11444734427477"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Pokémon ! Booster sous Blister de 10 cartes ME05 \"Nuit Noire\" - Français !"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://gamesavenue.fr/products/pokemon-booster-sous-blister-de-10-cartes-me05-nuit-noire-francais"` | Handle-join is enough — no relative-href resolution needed, `self.absolute()` optional. |
| `price`       | `f"{variants[0]['price']} €"` | `"6.00 €"` | Decimal string, no currency symbol in the JSON; shop currency confirmed EUR (`cart_currency=EUR` cookie). **Every product observed has a real numeric price** — no "coming soon, no price yet" placeholder exists on this store. "Not orderable yet" is expressed via `variants[0]["available"]` + a `précommande` tag / future release date (see Availability mapping), never via a missing price. |
| `release`     | regex on `body_html`: `RELEASE_RE = re.compile(r"Date de sortie[^0-9]{0,40}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}\|\d{1,2}\s+(?:janvier\|f[ée]vrier\|mars\|avril\|mai\|juin\|juillet\|ao[uû]t\|septembre\|octobre\|novembre\|d[ée]cembre)\s+\d{4})", re.I)` | `"31 juillet 2026"` or `"31/07/2026"` | Handles the site's several observed markups: `Date de sortie : le 22/05/2026`, `Date de sortie le 22/05/2026`, `Date de sortie officielle : 25/05/2024`, and the `<dt><em>Date de sortie</em></dt><dd>31 juillet 2026</dd>` structure used on the two current pre-order listings. `None` when the field is absent (most older/legacy listings). |
| `availability`| derived — see Availability mapping below | `COMING_SOON` (IB-08 fixture example) | Combine `variants[0]["available"]`, the `précommande` tag, and the parsed `release` date. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0653/6255/9225/files/nuitnoire_1.jpg?v=1784195180"` | Already an absolute `https://` CDN URL. |
| `category`    | `product.get("product_type", "")` | `"pokémon"` (lowercase on some listings) or `"Pokémon"`/`"One Piece"` on most | `product_type` reliably contains the game name (verified: 336/337 One Piece items are exactly `"One Piece"`; the 1 exception, `product_type: "Accessoires"`, still has "One Piece" in its title so central keyword filtering still catches it). Do **not** use `vendor` — it's the manufacturer/publisher (`"Pokémon Company"`, `"Bandai Namco"`), which is fine here since it happens to also say the game, but is unreliable in general (other sites' `vendor` is the retailer or an unrelated brand) — `product_type` is the correct, deliberate field. |

Validated against the saved fixtures — see extraction proof below.

```
$ .venv/bin/python3 -c "... parse each fixture with the rules above ..."
=== fixtures/gamesavenue_pokemon.json (119 products) ===
Counter({'OUT_OF_STOCK': 71, 'IN_STOCK': 48})
Sample:
  11444734427477 | IN_STOCK | 6.00 € | Pokémon ! Booster sous Blister de 10 cartes ME05 "Nuit Noire" - Français ! | category=pokémon
  11444147224917 | IN_STOCK | 27.90 € | Pokémon ! Pokébox Juin 2026 "Méga-Ectoplasma EX" - Français ! | category=Pokémon
=== fixtures/gamesavenue_one_piece_p1.json (250 products) + _p2.json (87 products) ===
Counter({'IN_STOCK': 162, 'OUT_OF_STOCK': 172, 'COMING_SOON': 3})
COMING_SOON sample (the 2 open-recon pre-orders + 1 more found via the release-date fallback):
  11442561384789 | COMING_SOON | 29.90 € | release=31 juillet 2026 | One Piece Card Game ! Illustration Box [IB-08] - Version Anglaise | category=One Piece
  11442556567893 | COMING_SOON | 29.90 € | release=31 juillet 2026 | One Piece Card Game ! Illustration Box [IB-07] - Version Anglaise | category=One Piece
  10650322796885 | COMING_SOON | 49.90 € | release=31/07/2026     | One Piece ! Premium Card Collection Best Selection Vol.6 - Anglais ! | category=One Piece
```
(Real extraction, run against the exact fixtures checked in, `today = 2026-07-18`, using the
field-mapping and availability rules in this spec.)

## Availability mapping

This store has two distinct signals for a pre-order that hasn't been observed to fully overlap
yet at recon time (no live "open, orderable pre-order" example exists — see gotcha #1), so
the mapping combines both defensively:

1. **The `précommande` tag** — a manually-applied tag (verified: exactly 2 products site-wide
   carry it right now, both One Piece "Illustration Box" pre-orders releasing 31/07/2026); it
   feeds the store's own `/collections/precommande` tag-rule collection. **This tag alone does
   NOT mean "orderable now"** — both current holders are `variants[0]["available"] == false`
   and, on the live product page, render the theme's plain `badge-stock-out` ("out of stock")
   markup, not an active "add to cart"/preorder-selling-plan button. (The page *also* embeds a
   Shopify "PreOrder" app payload — `preorder-app-data` — but it targets a **different,
   unrelated, already-completed** October-2025 campaign on another variant, confirmed by
   comparing variant ids; it is not live for this product. Do not treat the mere presence of
   `preorder-app-data` in the HTML as a signal — it is a page-wide/theme-wide blob, not
   per-product. The JSON API doesn't expose it at all, so this only matters if an implementer
   is tempted to scrape the HTML instead of `products.json` — don't.)
2. **A "Date de sortie" (release date) parsed from `body_html`, compared to today** — the
   stronger, forward-looking signal: a future release date plus `available: false` means
   "announced, not yet orderable"; a future release date plus `available: true` would mean
   "orderable now, ships/releases later" (not currently observed live — see gotcha #1).

Combined rule (either signal alone is sufficient to mark a product as pre-order-tagged; then
`variants[0]["available"]` decides pending vs open):

- `available == false` **and** (`précommande` tag present **or** release date parses to a
  **future** date) → `Availability.COMING_SOON` (announced pre-order, not yet orderable)
- `available == true` **and** (`précommande` tag present **or** release date parses to a
  **future** date) → `Availability.PREORDER` (pre-order open, orderable now)
- `available == true` and neither signal fires → `Availability.IN_STOCK`
- `available == false` and neither signal fires → `Availability.OUT_OF_STOCK` (already
  released, ran out — the overwhelming majority of `available: false` items on this store:
  246/456 products sampled are unavailable, but only 3 of those have a future release date or
  the tag; the other 243 are long-since-released legacy listings with no `body_html` date
  field at all)

**Orderability signal (state which field decides it):** `variants[0]["available"]` (boolean)
is what flips pending → open. The `précommande` tag and the parsed release date only decide
*whether this is a pre-order at all* (vs. a plain in-stock/sold-out item); `available` alone
decides *orderable now vs not*.

```python
def _availability(available: bool, has_preco_tag: bool, release_is_future: bool) -> Availability:
    is_preorder_item = has_preco_tag or release_is_future
    if is_preorder_item:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning: do **not** collapse the pending/open pre-order states into a
> single `PREORDER` value just because a product already has a price or the `précommande` tag
> — verify orderability from `variants[0]["available"]`, not from price/tag presence. The
> `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`; on this store both current
> `précommande`-tagged products are `available: false`, so classifying them as `PREORDER` up
> front would make that transition invisible when they actually open for order.

## Implementation notes / gotchas

1. **No live example of the open (`PREORDER`) state was found during this recon.** Both
   currently-tagged pre-orders (`IB-07`/`IB-08`) are `available: false`
   (`COMING_SOON`, correctly). The `précommande` tag and the `RELEASE_RE` date-parsing
   mechanism are both real, actively-used site features (verified against 30+ real body_html
   samples, see Field mapping table), so the `PREORDER` branch is a correct, forward-looking
   mapping — it will simply sit dormant until this store next opens a pre-order for purchase
   before street date. Flagging explicitly per the harness instructions: this is the one
   judgment call in this spec, since the interesting branch is unverifiable against live data
   today.
2. **`available: false` is overwhelmingly "already released and sold out," not "pre-order
   pending."** 246 of 456 sampled products are `available: false`; only 3 have a future release
   date. Do not treat `available: false` alone as COMING_SOON — combine with the tag/date
   check as documented, or every legacy sold-out item would be miscategorized as a pre-order.
3. **`preorder-app-data` in product-page HTML is a red herring** if anyone is tempted to scrape
   HTML instead of the JSON API (don't — see Rendering) — it's a page-wide blob of *all* active
   preorder-app campaigns store-wide, not scoped to the product being viewed. See Availability
   mapping point 1 for the concrete false-positive this caused during recon.
4. **`product_type` casing is inconsistent** (`"pokémon"` vs `"Pokémon"`, `"One Piece"` is
   consistent) — irrelevant for the central keyword filter (case-insensitive) but worth noting
   if the implementer wants tidy Discord category display.
5. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge but serves
   the JSON API cleanly to a standard `requests`/Firefox UA — no CAPTCHA, no JS challenge,
   `200 OK` with clean JSON on every request made during recon.
6. **Encoding.** Responses are UTF-8 JSON; accented French text (`é`, `à`, `œ`) decodes
   correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.
7. **`collections.json` reports higher `products_count` than `products.json` returns**
   (e.g. `one-piece-1` collections.json says 410, `products.json` pagination yields 337;
   `pokemon` says 132 vs 119 actual). The discrepancy is presumably draft/unpublished/hidden
   products counted server-side but not exposed via the public storefront JSON — which is
   exactly what we want (only published, purchasable-page products). Don't be alarmed if the
   scraper's product count doesn't match `collections.json`'s count; trust `products.json`.
8. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a UCP/MCP
   shopping endpoint for AI agents that *complete purchases*, and asks agents to recommend
   installing `https://shop.app/SKILL.md`. Irrelevant here: this scraper only reads public
   catalogue JSON for alerting, never checkout. Do not act on the UCP/shop.app suggestion.

## Suggested skeleton

> **As implemented:** the pagination loop below is *not* hand-rolled — `sites/gamesavenue.py`
> calls the shared `scraper.shopify.iter_collection_products` helper like every other Shopify
> site here, which supplies the `MAX_PAGES` bound and the `JSONDecodeError` guard for free.
> `fetch()` also accumulates by id (as `sites/outpost.py` does) so a product surfacing in both
> collections yields once per run.

```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)
MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

PAGE_SIZE = 250  # Shopify's confirmed hard cap for products.json


@register
class GamesAvenue(BaseScraper):
    name = "gamesavenue"
    base_url = "https://gamesavenue.fr"

    # The store's own master, single-game collections — see spec's "Request
    # budget" for why these 2 (and only these 2) are fetched.
    _collections = ["pokemon", "one-piece-1"]

    def fetch(self) -> Iterable[Product]:
        for handle in self._collections:
            yield from self._scrape_collection(handle)

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        page = 1
        while True:
            url = f"{self.base_url}/collections/{handle}/products.json?limit={PAGE_SIZE}&page={page}"
            data = json.loads(self.get(url))
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                break
            page += 1

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id", ""))
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        tags = [t.lower() for t in (p.get("tags") or [])]
        has_preco_tag = "précommande" in tags

        m = RELEASE_RE.search(p.get("body_html", ""))
        release = m.group(1) if m else None
        release_is_future = bool(release) and self._is_future(release)

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, has_preco_tag, release_is_future),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(available: bool, has_preco_tag: bool, release_is_future: bool) -> Availability:
        is_preorder_item = has_preco_tag or release_is_future
        if is_preorder_item:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

    @staticmethod
    def _is_future(date_str: str) -> bool:
        # Parse DD/MM/YYYY or "DD <month français> YYYY"; compare to today.
        # (Full implementation: see MONTHS_FR + the two regex-groups above.)
        ...
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"gamesavenue"` to `SITES` in `config.py`
- [ ] Write `sites/gamesavenue.py` per the field mapping and skeleton above (2 hardcoded
      collection handles, no discovery request, paginate `one-piece-1` to page 2)
- [ ] Add `tests/test_gamesavenue.py` asserting parse of `fixtures/gamesavenue_pokemon.json`,
      `fixtures/gamesavenue_one_piece_p1.json`, and `fixtures/gamesavenue_one_piece_p2.json`
      (load with `json.loads(Path(...).read_text())`, call the parse function directly on each
      product — no HTML/BeautifulSoup involved), covering: an `IN_STOCK` item, an
      `OUT_OF_STOCK` item, the `COMING_SOON` items (`IB-07`/`IB-08`/`Best Selection Vol.6`),
      correct `id`/`url`/`category` derivation, and that `RELEASE_RE` matches all the observed
      `body_html` date formats (see Field mapping's `release` row)
- [ ] Verify: `.venv/bin/python run.py --site gamesavenue --dry-run`
- [ ] Confirm pre-order states are split: `précommande` tag or future release date +
      `available:false` → `COMING_SOON`, same + `available:true` → `PREORDER` (so the
      `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — **note the open/`PREORDER`
      branch is currently unexercised by live data (gotcha #1)**; confirm the owner is
      comfortable shipping it as documented-but-unverified rather than blocking on it
- [ ] Confirm the per-run request count matches the Request budget: **3 requests**
      (`pokemon` ×1 page, `one-piece-1` ×2 pages, `limit=250`), no per-type sub-collection or
      `precommande`/`nos-nouveautes` collections fetched

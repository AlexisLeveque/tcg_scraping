# Site spec: vegastore

> **Update 2026-10-03 (coverage audit) — the "minimal covering set" below was not
> covering.** The shop files most of its French sealed Pokémon stock (displays, ~20
> ETBs, UPCs, tripacks, pokébox…) under `carte_pokemon_francaises` (158 products), a
> collection none of the 10 handles overlapped beyond ~20 items; `30-ans-pokemon`,
> `displays-cases-fr` and `boosters-bundle-fr-cn-jpn` likewise each held products
> found in no other listing. The scraper now reads **14 collections (14 requests)**.
> Two further corrections: (1) gotcha #4's "accepted gap" was not small — the
> in-stock "Pokébox - Méga Puissances FR" and the four "Pack … 30 ans" have empty
> tags, so every Pokémon collection now prepends "Pokémon" to `category` when the
> product names no game itself (One Piece collections are left alone, since
> `booster-display-japonais` holds a stray Pokémon display); (2)
> `carte_pokemon_francaises` contains 16 single/graded cards typed "Carte à l'unité",
> which are dropped in the plugin — except three "Deck prêt à jouer de 40 cartes"
> battle decks the shop typed the same way. The old fetched/tracked gap (171/155) was
> 5 rows of 3 untracked products ("Pokébox - Méga Puissances FR" and "Bundle ME05 -
> Nuit Noire", whose tags name no game, each listed in both `booster` and
> `coffret-pokemon`, plus "Display sv2a 151 Japonais") and 11 same-id duplicate rows
> across collections, which the runner dedupes.

- **Base URL:** `https://www.vegastore.fr`
- **Listing URL(s):** 10 Shopify collection JSON endpoints (one request each, no pagination needed — see Request budget). All under `https://www.vegastore.fr/collections/<handle>/products.json?limit=250`:
  - Pokémon: `booster`, `coffret-pokemon`, `coffret-dresseur-delite-pokemon`, `display-pokemon`, `carte_pokemon_japonaises`, `deck-de-comnbat`
  - One Piece: `blister-booster-one-piece`, `displays-one-piece-fr`, `coffrets-decks-one-piece-fr-en`, `booster-display-japonais`
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via `powered-by: Shopify` response header, Cloudflare edge, `x-dc: gcp-europe-west1`, and a Shopify-generated `robots.txt` referencing `agents.md` / UCP / `shop.app`. No JS execution or HTML scraping needed for the catalogue data.
- **robots.txt / rate limits:** Standard Shopify robots.txt (`Sitemap: https://www.vegastore.fr/sitemap.xml`). `Allow: /` broadly; disallows `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`, `/recommendations/products`, and crawl traps (`*sort_by*`, `*filter*&*filter*`, language-picker params). `/collections/<handle>/products.json` is **not** disallowed. No explicit crawl-delay for `User-agent: *`. The project's default `HttpClient` throttle (one request at a time, `RATE_LIMIT_DELAY`) is polite and sufficient. The robots.txt also advertises a UCP/MCP AI-shopping/checkout endpoint (`/api/ucp/mcp`) — irrelevant here, this scraper only reads public catalogue JSON for alerting, never checkout.
- **Games covered & how distinguished:** No single master `/collections/pokemon` or `/collections/one-piece` page exists (`/collections/pokemon` 404s). Instead the site's own nav splits each game into several product-type sub-collections (Boosters, Coffrets, ETB, Displays, Japonais/Chinois, Deck de Combat for Pokémon; Boosters FR/EN, Displays FR/EN, Coffrets/Decks FR/EN, Produits Japonais for One Piece) — see the 10 handles above, each single-game (game = which collection it came from; `game_hint` is not usable since the scraper as a whole covers both games, but each `_scrape_collection` call could tag its own `game_hint` if desired — not required since every product also carries a `tags` entry of `"Pokémon"` or `"One piece"` that should be folded into `category`, see Field mapping).

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at 1). `limit=250` is Shopify's confirmed hard cap (verified: `tous_nos_produits` — the site's full 1555-product catalogue — returns exactly 250 on page 1, not more).

**Stop condition:** every one of the 10 target collections returns **fewer than 250** products on page 1 (largest is `carte_pokemon_japonaises` at 51), so **no collection needs a second page** — confirmed empirically (`booster/products.json?limit=250&page=2` returns `{"products": []}`). The generic implementation should still loop-until-short-page for future-proofing (a collection could grow past 250 later), but in practice today every one of the 10 requests is a single page.

## Request budget

- **Listings to fetch per run:** the 10 hand-picked, single-game, sealed-product-type collections listed above. This is the minimal covering set: together they are the store's own dedicated sub-categories for every sealed Pokémon/One Piece TCG product type (boosters, displays, ETBs, coffrets/decks, Japanese/Chinese imports), each already single-game.
- **Max page size used:** `limit=250` — Shopify's real cap for `products.json`, confirmed against the 1555-item `tous_nos_produits` collection.
- **Estimated requests per run:** **10** = 10 collections × 1 page each (every collection's product count — 33, 21, 6, 11, 51, 12, 6, 4, 10, 7 — is well under the 250 cap, so no collection needs a 2nd page). No discovery request needed: all 10 handles are static, hand-picked during this recon from the site's own nav menu (`<header-menu>` blocks in the homepage HTML) and hardcoded directly in the scraper — the nav/menu page itself is **not** fetched at runtime.
- **Redundant listings dropped:**
  - **`gem-stone`, `goodies`, `figurine-pop`, `figurine`** — Pokémon/One Piece-tagged, but figurines/Funko Pops/plush/bags, not sealed TCG card products. They are out of this project's "hot pre-order sells out in minutes" scope (see `CLAUDE.md`), and — critically — including them would be actively harmful: the central `config.KEYWORDS = ["one piece", "pokemon"]` filter has no sealed-vs-merch distinction, so every item in these collections would still get tracked and would flood the Discord game channels with Funko Pop / plush "NEW" alerts. Dropped.
  - **`nouveautes`** ("Nouveautés", 7 products) — the site's own curated "what's new" collection. Spot-checked: every product in it also already appears in one of the 10 category collections above (it's a manually curated highlight reel, not an independent feed), so it adds a request for zero unique coverage. Dropped.
  - **`tous_nos_produits`** (`/collections/all`, 1555 products across **every** TCG the store sells — Magic, Yu-Gi-Oh!, Dragon Ball, Lorcana, Naruto, Riftbound, Topps, Rise, "Autres TCG", etc.) — would need 7 requests/run (1555 ÷ 250) and pull ~90% irrelevant, non-Pokémon/non-One-Piece products just to re-derive the same ~161 Pokémon/One Piece sealed items the 10 targeted collections already give directly in 10 requests. Dropped as strictly worse on every axis (more requests, more noise, no unique coverage).
  - `rise` and `autres-tcg` were also inspected and confirmed unrelated TCGs (a game called "Rise", plus Final Fantasy/Brainrot/Kayou items) — not Pokémon/One Piece at all. Not applicable, not fetched.
- **Dedup note:** the 10 collection handles are **hardcoded** (recon-only, one-time nav inspection), not discovered from a page fetched at runtime, so no href-dedup step is needed at request time. There **is** minor product-id overlap *between* two of the 10 collections themselves (`booster` and `carte_pokemon_japonaises` both list the same ~12 Chinese-import boosters — 12/161 ≈ 7%), and `booster-display-japonais` (nominally under the One Piece nav) also contains one stray Pokémon product (`Display sv2a 151 Japonais 30 boosters`). This is harmless and **not worth an extra in-memory dedup pass to avoid**: yielding the same product id twice in one `fetch()` costs zero extra HTTP requests (both collections are fetched anyway) and the runner's id-keyed state/diff logic naturally coalesces it (same value both times → no duplicate event). Do not add per-collection href-discovery here — the 10 handles are static strings in the scraper, so this note is precautionary only, not an active requirement.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of product dicts) from each collection's JSON response. Product counts in the saved fixtures: `fixtures/vegastore_pokemon.json` (the `booster` collection) has **33** products; `fixtures/vegastore_one_piece.json` (the `displays-one-piece-fr` collection) has **4** products. Every other collection shares the exact same Shopify product-JSON shape (verified across all 10 fetched during recon).

## Field mapping

Endpoint: `GET https://www.vegastore.fr/collections/<handle>/products.json?limit=250`

Response shape (abridged, real sample from `fixtures/vegastore_pokemon.json`):
```json
{
  "products": [
    {
      "id": 15151262105948,
      "title": "Booster cs2bC Vivid Portrayals - Chinois",
      "handle": "booster-cs2bc-vivid-portrayals-chinois",
      "body_html": "<div>...Les boosters Pokémon TCG...</div>",
      "vendor": "Pokémon",
      "product_type": "Booster",
      "tags": ["Pokémon"],
      "variants": [{"id": 55106292154716, "available": true, "price": "3.00", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0810/5053/4236/files/Vivid-Portrayals-Indigo-cs2bC-2-A.jpg?v=1753525679", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"15151262105948"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Booster cs2bC Vivid Portrayals - Chinois"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://www.vegastore.fr/products/booster-cs2bc-vivid-portrayals-chinois"` | `self.absolute()` also works but is unnecessary — the handle is joined manually, no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` if present | `"3.00 €"` | Decimal string, no currency symbol in the JSON. Shop currency confirmed EUR (`cart_currency=EUR` cookie, `content-language: fr-FR`). **Every product observed carries a real numeric price** — there is no "Prix Bientôt Disponible"-style placeholder like UltraJeux; "not orderable yet" is expressed via `variants[0]["available"]`, not via a missing price (see Availability mapping). |
| `release`     | regex on `body_html`: `RELEASE_RE = re.compile(r"(?:sortie|disponible|dispo)\s*(?:le\|:\|pr[ée]vue(?:\s*le)?)?\s*:?\s*(\d{1,2}(?:\s+(?:janvier\|f[ée]vrier\|mars\|avril\|mai\|juin\|juillet\|ao[uû]t\|septembre\|octobre\|novembre\|d[ée]cembre)\|[/.]\d{1,2}[/.]\d{2,4}))", re.I)` | `None` in every current Pokémon/One Piece product sampled | See gotcha below — the pattern exists and fires correctly elsewhere in the catalogue (other TCGs), but **no live Pokémon/One Piece product currently has it**. Keep the regex anyway — it costs nothing and is the only forward-looking signal for a genuine open pre-order (see Availability mapping). |
| `availability`| derived — see Availability mapping below | `IN_STOCK` (in-fixture example) | Combine `variants[0]["available"]` with the parsed `release` date. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0810/5053/4236/files/Vivid-Portrayals-Indigo-cs2bC-2-A.jpg?v=1753525679"` | Already an absolute `https://` CDN URL. |
| `category`    | `", ".join(product.get("tags", [])) or product.get("product_type", "")` | `"Pokémon"` | **Important — do not use `vendor`**: `vendor` is the *manufacturer* (`"BANDAÏ"`, `"Banpresto"`, `"Funko Pop"`, `"VegaStore"`…), not the game, and is useless for game detection. `tags` reliably contains the literal game label (`"Pokémon"` / `"One piece"`, exact casing/spacing as shown) on the large majority of products in the 10 target collections — this is what feeds `config.KEYWORDS`/`GAME_KEYWORDS` centrally via `product.name + product.category`. A handful of products have `tags: []` **and** a title that doesn't literally say "Pokémon"/"One Piece" either (e.g. `"Display sv2a 151 Japonais 30 boosters"` in `booster-display-japonais` — `sv2a` is a Pokémon Japanese set code, but neither the title nor tags say so); these will be silently dropped by the central keyword filter. This is a real, small, accepted gap — not something the scraper should special-case (per the contract: "yield everything, let the central filter decide"). |

Validated against the saved fixtures — see extraction proof below.

```
$ python3 -c "... parse each fixture with the rules above ..."
=== fixtures/vegastore_pokemon.json (33 products) ===
15151262105948  | IN_STOCK     | 3.00 €   | Booster cs2bC Vivid Portrayals - Chinois          | category=Pokémon
15051881709916  | IN_STOCK     | 4.00 €   | Booster CBB1C Gem Pack Vol.1  - Chinois           | category=JPN, Pokémon
15084636963164  | IN_STOCK     | 4.00 €   | Booster CS6aC Azure Shadows Roar - Chinois        | category=JPN, Pokémon
=== fixtures/vegastore_one_piece.json (4 products) ===
14918608683356  | OUT_OF_STOCK | 129.99 € | Display One piece OP-10 - boite de 24 boosters FR | category=One piece
15226589413724  | OUT_OF_STOCK | 275.00 € | Display One piece OP-13 - Boite de 24 boosters FR | category=One piece
15226589839708  | OUT_OF_STOCK | 119.99 € | Display One piece PRB-02 - Boite de 20 boosters FR| category=One piece
15158082666844  | IN_STOCK     | 11.99 €  | Protection souple - Display one piece - Pack de 5 | category=One piece
```
(Real extraction, run against the exact fixtures checked in, using the field-mapping rules above.)

## Availability mapping

This store has **no explicit "coming soon / no price yet" product state** (unlike UltraJeux's "Prix Bientôt Disponible") — every product always has a real numeric price. Orderability is governed entirely by `variants[0]["available"]` (`true`/`false`), which the theme renders as either an "Ajouter au panier" (add to cart) button or a red "Épuisé" (sold out) badge + a RestockRocket "Prévenez-moi quand disponible" (notify me) button — **both the "not yet released" and the "sold out after release" cases render identically as "Épuisé"** on this theme (confirmed by inspecting the live product pages for `coffret-journee-pokemon-2026` — a December-2025-listed, not-yet-happened Pokémon Day 2026 box — and `display-one-piece-op-16-...` — an unreleased future Japanese OP set — both show the exact same "Épuisé" badge as long-sold-out older items like the 2021 "Destinées Radieuses" ETB).

- `variants[0]["available"] == true` **and** `release` (from `body_html`, see regex above) parses to a **future** date → `Availability.PREORDER` (open, orderable now, ships/releases later)
- `variants[0]["available"] == false` **and** `release` parses to a **future** date → `Availability.COMING_SOON` (announced, has a price, but **not yet orderable** — shown "Épuisé" on the site just like a genuine restock-pending item)
- `variants[0]["available"] == true` and no future `release` → `Availability.IN_STOCK`
- `variants[0]["available"] == false` and no future `release` → `Availability.OUT_OF_STOCK`

**Orderability signal:** `variants[0]["available"]` (boolean) is the field that decides orderable-now vs not.

```python
from datetime import datetime

def _availability(release: str | None, available: bool) -> Availability:
    if release and _parses_to_future_date(release):
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning: do **not** collapse the pending/open pre-order states into a single `PREORDER` value just because a product already has a price — verify orderability from `variants[0]["available"]`, not from the mere presence of a price. The `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`, and on this store that transition would be invisible if every unavailable-but-priced item were mis-tagged `PREORDER` up front.

## Implementation notes / gotchas

1. **No live Pokémon/One Piece example of `PREORDER`/`COMING_SOON` was found during this recon.** The `RELEASE_RE` date pattern (`"SORTIE LE 13 Novembre"`, `"dispo le 24 Avril"`, `"Disponible le 9 octobre"`) genuinely exists and fires correctly elsewhere in the catalogue (Final Fantasy, Magic: The Gathering products), proving the mechanism is real and the store's content team does write these dates into `body_html` when they know one — but **none of the 161 products across the 10 target Pokémon/One Piece collections currently has it**. Every currently-unavailable Pokémon/One Piece item sampled (e.g. the "Destinées Radieuses" ETB, `created_at` September 2024) is a long-since-released, genuinely sold-out item, so `OUT_OF_STOCK` is correct for all of them today. **Do not delete the `COMING_SOON`/`PREORDER` branches just because they're unexercised in the fixture** — the regex is the correct, forward-looking mechanism for the next time this store announces a Pokémon/One Piece pre-order with a stated release date; it will simply sit dormant (degrading gracefully to `IN_STOCK`/`OUT_OF_STOCK`) until then. This is the single biggest risk/judgment-call in this spec — flagging explicitly for the user/implementer to confirm they're comfortable shipping a mapping whose interesting branches are currently unverifiable live, rather than silently shipping it as fact.
2. **False positives to avoid in the release-date regex:** a naive substring search for `"sortie"` alone matches phrases like `"Chinois sortie de display"` (meaning "comes out of a display box", i.e. a single booster pulled from a box — nothing to do with a release date). The regex above requires a date group to follow (`\d{1,2}` + month name or `DD/MM/YYYY`), which correctly filters this out — verified: zero false-positive matches across all 161 products in the 10 target collections with the strict version, versus several with a naive "contains sortie/disponible" substring check. Keep the date-group requirement.
3. **`vendor` is the manufacturer, not the game** — see the `category` row above. Don't use it for game detection or Discord category display.
4. **A handful of products have neither a game word in the title nor a game tag** (e.g. `"Display sv2a 151 Japonais 30 boosters"`, `tags: []`) and will be silently dropped by the central `config.KEYWORDS` filter. Accepted gap, not a scraper bug — see the `category` field note.
5. **Minor cross-collection id overlap (~7%, 12/161 products)** between `booster` and `carte_pokemon_japonaises` (both list the same Chinese-import boosters), plus one stray Pokémon item inside the nominally One-Piece `booster-display-japonais` collection. Harmless — costs zero extra requests, and id-keyed dedup/diff state naturally coalesces it. See "Dedup note" above.
6. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server: cloudflare`, `cf-cache-status: DYNAMIC`) but serves the JSON API cleanly to a standard `requests`/Firefox UA — no CAPTCHA, no JS challenge, `200 OK` with clean JSON on every request made during recon.
7. **Encoding.** Responses are UTF-8 JSON; accented French text (`Épuisé`, `Pokémon`, `à`, `é`) decodes correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.
8. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a UCP/MCP shopping endpoint for AI agents that *complete purchases*, and asks agents to recommend installing `https://shop.app/SKILL.md`. Irrelevant here: this scraper only reads public catalogue JSON for alerting, never checkout, and robots.txt explicitly allows the collection JSON paths used. Do not act on the UCP/shop.app suggestion.
9. **Handle typo preserved on purpose:** the Pokémon "Deck de Combat" collection's real handle is `deck-de-comnbat` (sic — a typo baked into the site's own URL, not a recon transcription error). Use it exactly as-is; "fixing" it to `deck-de-combat` will 404.
10. **`carte_pokemon_japonaises`** uses an underscore, unlike every other collection handle on the site (which use hyphens) — also intentional, verified live (`https://www.vegastore.fr/collections/carte_pokemon_japonaises/products.json` returns 200; the hyphenated form was not tested but the underscore form is confirmed correct).

## Suggested skeleton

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
    r"(?:sortie|disponible|dispo)\s*(?:le|:|pr[ée]vue(?:\s*le)?)?\s*:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)

PAGE_SIZE = 250  # Shopify's confirmed hard cap for products.json


@register
class VegaStore(BaseScraper):
    name = "vegastore"
    base_url = "https://www.vegastore.fr"

    # Hand-picked, single-game, sealed-product collections (see spec's
    # "Request budget" for why these 10 — and only these 10 — are fetched).
    _collections = [
        # Pokémon
        "booster", "coffret-pokemon", "coffret-dresseur-delite-pokemon",
        "display-pokemon", "carte_pokemon_japonaises", "deck-de-comnbat",
        # One Piece
        "blister-booster-one-piece", "displays-one-piece-fr",
        "coffrets-decks-one-piece-fr-en", "booster-display-japonais",
    ]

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

        m = RELEASE_RE.search(p.get("body_html", ""))
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        tags = p.get("tags") or []
        category = ", ".join(tags) if tags else p.get("product_type", "")

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(release, available),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(release: str | None, available: bool) -> Availability:
        if release and _is_future(release):
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"vegastore"` to `SITES` in `config.py`
- [ ] Write `sites/vegastore.py` per the field mapping and skeleton above (10 hardcoded collection handles, no discovery request)
- [ ] Add `tests/test_vegastore.py` asserting parse of `fixtures/vegastore_pokemon.json` and `fixtures/vegastore_one_piece.json` (load with `json.loads(Path(...).read_text())`, call the parse function directly on each product — no HTML/BeautifulSoup involved), covering: an available in-stock item, an unavailable (`OUT_OF_STOCK`) item, correct `id`/`url`/`category` derivation, and that the `RELEASE_RE` regex does **not** false-positive on "sortie de display" wording
- [ ] Verify: `.venv/bin/python run.py --site vegastore --dry-run`
- [ ] Confirm pre-order states are split: future-release + `available:false` → `COMING_SOON`, future-release + `available:true` → `PREORDER` (so the `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — **note this branch is currently unexercised by live data (gotcha #1)**; confirm the owner is comfortable shipping it as documented-but-unverified rather than blocking on it
- [ ] Confirm the per-run request count matches the Request budget: **10 requests** (one per collection, `limit=250`, no second pages needed today), no `nouveautes`/`tous_nos_produits`/figurine-merch collections fetched

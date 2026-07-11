# Site spec: japondemande

- **Base URL:** `https://japondemande.com`
- **Listing URL(s):**
  - `https://japondemande.com/collections/cards-games-pokemon/products.json?limit=250` — Pokémon Card Game collection (147 items, 1 page).
  - `https://japondemande.com/collections/cards-anime-one-piece/products.json?limit=250&page=N` — One Piece Card Game collection (812 items, 4 pages).
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via `powered-by: Shopify` response header, Cloudflare edge, and a Shopify-generated `robots.txt` referencing `agents.md` / UCP / `shop.app`. No JS execution or HTML scraping needed.
- **robots.txt / rate limits:** Standard Shopify robots.txt (`Sitemap: https://japondemande.com/sitemap.xml`). `Allow: /` broadly; disallows `/cart`, `/checkout`, `/account`, `/admin`, internal `/services`/`/sf_*`, and crawl traps (`*sort_by*`, `*filter*&*filter*`, language-picker params). `/collections/<handle>/products.json` is **not** disallowed. No explicit crawl-delay for `User-agent: *`. The project's default `HttpClient` throttle (one request at a time, `RATE_LIMIT_DELAY`) is sufficient and polite. Note: the robots.txt explicitly invites AI shopping agents to use a UCP/MCP checkout endpoint — irrelevant here, this scraper only reads public catalogue JSON for alerting, never checkout.
- **Games covered & how distinguished:** Each listing above is already single-game by collection handle (`cards-games-pokemon` / `cards-anime-one-piece`), so the collection choice alone determines the game. No `game_hint` is strictly required since every product title also literally contains "Pokemon" or "One Piece" (confirmed on all 26 sampled products across both fixtures), so the engine's central keyword/game detection (`GAME_KEYWORDS`) works unaided — but setting `game_hint` per listing (or trusting `product_type`, which is uselessly always `"Cartes"` on this store — see gotcha below) is a reasonable belt-and-braces option.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at 1).

- `limit=250` is Shopify's confirmed hard cap for this endpoint.
- **Stop condition:** the `products` array in the response comes back shorter than `250` (the last page) — do **not** spend an extra request confirming an empty page. Confirmed empirically:
  - `cards-games-pokemon` page 1 → **147** products (< 250 → stop; 1 page total; page 2 verified empty).
  - `cards-anime-one-piece` page 1 → 250, page 2 → 250, page 3 → 250, page 4 → **62** (< 250 → stop; 4 pages total, 812 products; page 5 verified empty).

## Request budget

- **Listings to fetch per run:** 2 collections — `cards-games-pokemon` (1 page) and `cards-anime-one-piece` (4 pages). This is the minimal covering set: both are the store's own dedicated, single-game card-game collections and together give full coverage of every Pokémon/One Piece product (sealed and single) the store lists — sealed and released/pre-order state transitions all happen within these same two collections (there is no separate pre-order-only or sealed-only collection to also fetch — see below).
- **Max page size used:** `limit=250` — the real Shopify cap for `products.json` (verified: a 250-item request against the 812-item One Piece collection returns exactly 250 per page, not more).
- **Estimated requests per run:** **5** = 1 (`cards-games-pokemon`) + 4 (`cards-anime-one-piece`, 812 items ÷ 250/page, ceil). No discovery request needed — both collection handles are static, hand-picked from a one-time (recon-only) `collections.json?limit=250` inspection (302 collections total; only these two are card-game collections for the target games) and hardcoded directly in the scraper — the collections list itself is **never** fetched at runtime.
- **Redundant listings dropped:**
  - `collections/cartes` ("Card Game", the parent/general TCG collection) and `collections/cards-anime` ("Card Game Anime") — broader collections that include Pokémon/One Piece plus Yu-Gi-Oh!, Dragon Ball, Weiss Schwarz, Digimon, etc. Their Pokémon/One Piece subsets are the same items already covered by the two dedicated collections below; fetching them would add irrelevant TCGs and zero unique coverage. Dropped.
  - `collections/one-piece` ("Univers One Piece") and `collections/pokemon` ("Univers Pokemon") — franchise-wide "universe" collections that mix in figurines, goodies, manga, snacks etc. alongside the card game; not card-specific and not needed since `cards-games-pokemon` / `cards-anime-one-piece` already contain every card-game SKU (sealed + singles) for each game, including pre-orders. Dropped.
  - No separate pre-order-only or sealed-only collection exists on this store (confirmed by scanning all 302 collection handles/titles for `preco`/`precommande`/`nouveau`/`display`/`scelle`/`booster` — none found beyond the two collections already used). There is therefore nothing extra to add for pre-order or release-graduation coverage: PREORDER→IN_STOCK and COMING_SOON→PREORDER transitions are both fully observable from repeatedly re-fetching these same two collections (their `variants[0].available` + release-date signal changes in place; the product does not move to a different collection).
- **Dedup note:** the two collection URLs are **hardcoded** (not discovered from a nav/menu page), so there is no href-dedup step needed for listing discovery. There is also no cross-listing id overlap risk (unlike `sites/outpost.py`) since each product lives in exactly one of the two collections (a product is either Pokémon or One Piece, never both) — no same-run `dict`-accumulation-by-id is strictly required, though it's cheap, harmless insurance to add anyway.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of product objects) from each collection's JSON response. 147 products in the Pokémon fixture page, up to 250 per page in the One Piece fixture pages (812 total across 4 live pages; the saved fixture is a curated 13-product sample of each — see "Implementation notes" for why a full dump isn't checked in).

## Field mapping

Endpoint: `GET https://japondemande.com/collections/<handle>/products.json?limit=250&page=N`

Response shape (abridged, one product — real sample from `fixtures/japondemande_pokemon.json`):
```json
{
  "products": [
    {
      "id": 9428320190652,
      "title": "Display Pokemon Mega Storm Emeralda m6 Pokemon",
      "handle": "display-pokemon-mega-storm-emeralda-m6-pokemon",
      "body_html": "<ul>...<li>\n<b> Date de sortie : 31/07/2026</b><br>\n...</li>\n</ul>...",
      "product_type": "Cartes",
      "tags": ["Cards", "Pokemon"],
      "variants": [{"id": 47069312745660, "available": true, "price": "179.90", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0642/2059/4364/files/product_cards_pokemon_display_mega-storm-emeralda.jpg?v=1783380310", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"9428320190652"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Display Pokemon Mega Storm Emeralda m6 Pokemon"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://japondemande.com/products/display-pokemon-mega-storm-emeralda-m6-pokemon"` | |
| `price`       | `f"{variants[0]['price']} €"` if present | `"179.90 €"` | Decimal string, no currency symbol in the JSON (`"179.90"`); shop currency confirmed EUR (`currencyCode":"EUR"` in the storefront analytics blob). **No true "no price yet" case was observed** — every one of the 959 products across both collections carries a real numeric price; see Availability mapping for how "not yet orderable" is expressed instead. |
| `release`     | regex on `body_html`: `r"Date de sortie\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})"` | `"31/07/2026"` | Format `DD/MM/YYYY`. **Present on only ~4% of products** (34/959 in the full live catalogue) — mostly the most-recently-added sealed items (displays, starter decks, promo packs); older/established items and virtually all single cards have no "Date de sortie" line in `body_html` at all. Treat as optional; `None` is the expected, common case. |
| `availability`| derived — see Availability mapping below | `PREORDER` | Combine the parsed `release` date against today's date with `variants[0]["available"]`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0642/2059/4364/files/product_cards_pokemon_display_mega-storm-emeralda.jpg?v=1783380310"` | Already an absolute `https://` CDN URL — `self.absolute()` not needed, but harmless if applied. |
| `category`    | `product.get("product_type", "")` | `"Cartes"` | **Not useful for game distinction** — every single product across both collections and every other collection sampled has `product_type == "Cartes"` (French for "Cards"), so this field never varies. Game is instead determined by which collection URL yielded the product (or, redundantly, the central keyword filter since "Pokemon"/"One Piece" is always literally in the title). |

Validated against the saved fixtures (`fixtures/japondemande_pokemon.json`, `fixtures/japondemande_one_piece.json`) — see extraction proof below.

```
$ .venv/bin/python -c "... parse each fixture ..."
=== fixtures/japondemande_pokemon.json (13 products) ===
9428320190652   | PREORDER     | price=179.90 €   | release=31/07/2026 | Display Pokemon Mega Storm Emeralda m6 Pokemon
9335171023036   | IN_STOCK     | price=114.90 €   | release=25/05/2026 | Display Pokemon Mega Abyss Eye m5 Pokemon
8792061083836   | OUT_OF_STOCK | price=104.90 €   | release=09/06/2025 | Display Pokemon Black Bolt Deluxe Ver. Sv11 Pokemon
8772064313532   | IN_STOCK     | price=184.90 €   | release=09/06/2025 | Display Pokemon White Flare Sv11 Pokemon
9130557014204   | IN_STOCK     | price=24.90 €    | release=10/01/2026 | Starter Deck Pokemon Mega 100 Corochao Ver. Pokemon
8942307705020   | OUT_OF_STOCK | price=44.90 €    | release=None        | Booster Pokemon x McDonald's
8763361067196   | IN_STOCK     | price=79.90 €    | release=18/04/2025 | Playmat Glory of the Team Rocket Sv10 Pokemon
9021719380156   | IN_STOCK     | price=14.90 €    | release=None        | Pokemon M2 013/080 RR Pokemon Mega Inferno X   (single card)
=== fixtures/japondemande_one_piece.json (13 products) ===
9415064223932   | PREORDER     | price=9999.00 €  | release=18/07/2026 | One Piece Card Game Promotion Pack x Round One
9408257196220   | PREORDER     | price=229.90 €   | release=25/08/2026 | Display One Piece Card Game OP-17 The World's Strongest Warriors
9295500411068   | IN_STOCK     | price=99.90 €    | release=01/06/2026 | Display One Piece Card Game OP-16 The Moment of Decisive Battle
9340836511932   | IN_STOCK     | price=139.90 €   | release=None        | One Piece Card Game Starter Deck Luffy & Ace St-30
9135190966460   | OUT_OF_STOCK | price=549.90 €   | release=None        | Carton Display PRB-02 ... Premium Booster The Best Vol.02 20Pcs
9353151938748   | OUT_OF_STOCK | price=299.90 €   | release=None        | ST15-005 SR SP One Piece Card Game             (single card)
```
(Full script used for this proof: parse `variants[0]["price"]`/`["available"]`, regex `body_html` for `release`, apply the Availability mapping below — ran clean against all 26 sampled products with the expected classification.)

## Availability mapping

This store has **no explicit "coming soon / no price yet" product state** (unlike UltraJeux's "Prix Bientôt Disponible") — every product always has a real numeric price. Instead, "not yet released" is signalled by a **future "Date de sortie" (release date) in `body_html`**, and "orderable right now" by `variants[0]["available"]`, exactly mirroring the Shopify pre-order pattern documented in `sites/outpost.py`:

- `release` parses to a date **after today** and `variants[0]["available"] == true` → `Availability.PREORDER` (pre-order **open** — orderable now, has a real price, ships/releases later)
- `release` parses to a date **after today** and `variants[0]["available"] == false` → `Availability.COMING_SOON` (announced, has a price, but **not yet orderable** — shown out of stock on the site). **Not observed in the fixture** (all 3 future-dated products sampled in the live catalogue happened to be `available: true` at recon time — see gotcha below), but this is the correct general rule for this store's semantics (the theme even has a dedicated "PreQuik" pre-order-manager Shopify app installed, confirming pre-order announce → open is a real workflow here) and is the state that must exist for `PREORDER_OPEN` to ever fire.
- no `release` (or `release` in the past) and `variants[0]["available"] == true` → `Availability.IN_STOCK`
- no `release` (or `release` in the past) and `variants[0]["available"] == false` → `Availability.OUT_OF_STOCK`

**Orderability signal:** `variants[0]["available"]` (boolean) is the field that decides orderable-now vs not — exactly as in `sites/outpost.py`. There is no `Preorder`/`Preorders` tag on this store (tags observed across both collections: `Cards`, `Pokemon`/`One Piece`, `One Piece Card Game`, `Start Deck`, set-code tags like `OP-05`, `Ichiban Kuji`, `Sound Loader`, `Playmat` — never anything preorder-shaped), so the **future-release-date-in-`body_html`** signal is what stands in for a preorder tag here; `available` still governs the open/pending split.

```python
from datetime import datetime

RELEASE_RE = re.compile(r"Date de sortie\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", re.I)

def _availability(body_html: str, available: bool) -> Availability:
    m = RELEASE_RE.search(body_html)
    if m:
        release_date = datetime.strptime(m.group(1), "%d/%m/%Y")
        if release_date.date() > datetime.now().date():
            return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning: do **not** collapse the pending/open pre-order states into a single `PREORDER` value just because a future-dated product already has a price — verify orderability from `variants[0]["available"]`, not from the mere presence of a price or a release date. The `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`.

## Implementation notes / gotchas

1. **This store mixes single cards into the same collections as sealed products — a major noise source if not filtered.** Unlike every other Shopify site scraped so far in this project (outpost, derivegeek), `cards-games-pokemon` and `cards-anime-one-piece` are **not** sealed-goods-only collections: they also contain hundreds of individual single-card listings (e.g. `"Pokemon M2 013/080 RR Pokemon Mega Inferno X"`, `"OP14-112 SP SR Parallel One Piece Card Game"`). Measured on the full live catalogue: **only 62 of 147 Pokémon products (42%) and 133 of 812 One Piece products (16%) look like sealed goods** (display/booster/box/ETB/starter/coffret/… — see below); the rest are singles. The central `config.KEYWORDS` filter (`["one piece", "pokemon"]`) does **not** separate these — a single card's title also contains "Pokemon"/"One Piece" and passes straight through — so scraping both collections unfiltered means tracking ~959 products (vs. ~195 truly sealed ones) and generating change-detection noise (NEW/price-change events) for individual cards, which is out of scope for "new Pokémon & One Piece releases / pre-orders (sealed products, boosters, displays, ETBs, etc.)".

   **Recommendation:** filter to sealed products inside `fetch()` before yielding, using a keyword check against `product["title"]` mirroring `config.CARD_KEYWORDS` (`display`, `booster`, `box`, `etb`, `elite trainer`, `bundle`, `tin`, `blister`, `collection`, `deck`, `pack`, `carton`, `premium`, `upc`, `starter`, `coffret`, `boite`, `presentoir`, `tri-pack`, `tripack`, `demarrage`, accent-insensitive). This is the same precedent as `sites/ludiworld.py`, which hand-picks sealed-only sub-category URLs for exactly this reason — the difference here is japondemande has no such dedicated URL, so the filter must happen client-side on the title instead of via URL choice. Verified against the live catalogue: this cuts 147→62 (Pokémon) and 812→133 (One Piece), a ~80% reduction in tracked/noisy items, while keeping every display/booster/starter/premium-collection item seen in the field-mapping sample above. This is a deviation from "yield everything, let the central filter decide" — flagging explicitly since it's a judgment call the implementer/owner should confirm, not something recon can silently decide.

2. **`product_type` is always `"Cartes"` — useless for anything.** Every product in both collections (and, spot-checked, other collections too) has `product_type: "Cartes"`. Don't rely on it for game detection or category display; the collection origin (or the title, which always contains "Pokemon"/"One Piece" literally) is the reliable signal.

3. **`release` (Date de sortie) is present on very few products (34/959, ~4%) — treat as optional, not a parsing bug.** Only the most recently catalogued sealed items carry it; established/older sealed items and virtually all singles have no such line in `body_html`. A `None` release does not imply the product is unavailable — most `None`-release products are ordinary in-stock/out-of-stock items, not pre-orders.

4. **No `COMING_SOON` example exists in the current live snapshot.** At recon time all 3 future-dated products found (across both collections) were already `available: true` (i.e., already open pre-orders). This does not mean the `COMING_SOON` branch is untested logic-wise — the Shopify "PreQuik" pre-order-manager app installed on the product page confirms an announce→open workflow exists on this store — but there is no real example to point to today. **Do not delete the `COMING_SOON` branch just because it's unexercised in the fixture**; it will matter the next time a sealed pre-order is announced before opening.

5. **No pre-order/`Preorder` tag on this store**, unlike `sites/outpost.py`/`sites/derivegeek.py`. Don't look for one — the `body_html` "Date de sortie" future-date check is the substitute signal here.

6. **Odd one-off price observed: `"One Piece Card Game Promotion Pack x Round One"` at `9999.00 €`.** Likely a "technically orderable but not really for sale" placeholder price (a promo/contest item) rather than a genuine listing price. Not a parsing bug — pass it through as-is; `config.GREAT_DEAL_THRESHOLD`/deal-detection logic will simply never flag it as a deal.

7. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server`/`cf-cache-status` headers) but serves the JSON API cleanly to a standard `requests`/Firefox UA — no CAPTCHA, no JS challenge, `200 OK` with clean JSON on every request made during recon.

8. **Encoding.** Responses are UTF-8 JSON; accented French/Japanese text decodes correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.

9. **`agents.md` / UCP notice in `robots.txt`.** Same pattern as `specs/outpost.md` gotcha #10 — the site explicitly documents a UCP/MCP shopping endpoint for AI agents that *complete purchases*. Irrelevant here: this scraper only reads public catalogue JSON for alerting, never checkout, and robots.txt explicitly allows the collection JSON paths used.

10. **Fixture files are curated samples, not full page dumps.** The live `cards-anime-one-piece` collection is 812 products across 4 pages (~2 MB combined JSON); checking that in whole would bloat the repo for no test benefit. `fixtures/japondemande_pokemon.json` and `fixtures/japondemande_one_piece.json` are hand-picked 13-product subsets of the real, live API responses (not synthesized) covering: an open pre-order (future release + available), a past-release in-stock sealed item, a past-release out-of-stock sealed item, a starter deck, a sealed item with no release-date info, and several single-card entries (both available and sold-out) to prove the sealed-filter (gotcha #1) and the availability mapping all behave correctly on realistic mixed data.

## Suggested skeleton

```python
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(r"Date de sortie\s*:\s*([0-9]{2}/[0-9]{2}/[0-9]{4})", re.I)

# Shopify's hard cap for products.json; also our stop signal — a page shorter
# than this is the last one.
PAGE_SIZE = 250

# Mirrors config.CARD_KEYWORDS — see spec gotcha #1: this store mixes single
# cards into the same collections as sealed goods, so filter client-side.
SEALED_KEYWORDS = [
    "display", "booster", "box", "etb", "elite trainer", "bundle", "tin",
    "blister", "collection", "deck", "pack", "carton", "premium",
    "upc", "starter", "coffret", "boite", "presentoir",
    "tri-pack", "tripack", "demarrage",
]


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("ascii").lower()


def _is_sealed(title: str) -> bool:
    norm = _normalize(title)
    return any(kw in norm for kw in SEALED_KEYWORDS)


@register
class JaponDemande(BaseScraper):
    name = "japondemande"
    base_url = "https://japondemande.com"

    _collections = [
        "cards-games-pokemon",     # Pokémon Card Game (1 page)
        "cards-anime-one-piece",   # One Piece Card Game (4 pages)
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
                if not _is_sealed(p.get("title", "")):
                    continue  # skip single cards — see spec gotcha #1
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

        body_html = p.get("body_html", "")
        m = RELEASE_RE.search(body_html)
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(release, available),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(release: str | None, available: bool) -> Availability:
        if release:
            release_date = datetime.strptime(release, "%d/%m/%Y")
            if release_date.date() > datetime.now().date():
                return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"japondemande"` to `SITES` in `config.py`
- [ ] Write `sites/japondemande.py` per the field mapping and skeleton above
- [ ] **Decide and confirm** whether to apply the sealed-goods title filter (gotcha #1) — recommended, given the ~80% single-card noise reduction it gives, but flagged here rather than silently baked in since it deviates from "yield everything, let the central filter decide"
- [ ] Add `tests/test_japondemande.py` asserting parse of `fixtures/japondemande_pokemon.json` and `fixtures/japondemande_one_piece.json` (load with `json.loads(Path(...).read_text())`, call `_parse_product()` directly on each product — no HTML/BeautifulSoup involved), covering: an open pre-order (PREORDER), a sold-out sealed item (OUT_OF_STOCK), an in-stock sealed item (IN_STOCK), and (if the sealed filter is applied) that single-card entries are excluded
- [ ] Verify: `.venv/bin/python run.py --site japondemande --dry-run`
- [ ] Confirm pre-order states are split: future-release + `available:false` → `COMING_SOON`, future-release + `available:true` → `PREORDER` (so the `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`)
- [ ] Confirm the per-run request count matches the Request budget: **5 requests** (1 + 4), `limit=250` used throughout, no `collections.json` discovery request at runtime (handles are hardcoded), no redundant `cartes`/`cards-anime`/`one-piece`/`pokemon` (universe) collection fetches

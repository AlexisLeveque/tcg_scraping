# Site spec: pika_boutique

- **Base URL:** `https://pika-boutique.fr`
- **Listing URL(s):** whole-catalogue Shopify JSON feed — `https://pika-boutique.fr/products.json?limit=250` (+ `&page=2`). No per-collection URLs needed (see Request budget).
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via `powered-by: Shopify` response header, Cloudflare edge, `x-dc: gcp-europe-west1`, and a Shopify-generated `robots.txt` that references `agents.md` / UCP / `shop.app`. No JS execution or HTML scraping needed.
- **robots.txt / rate limits:** Standard Shopify robots.txt (`Sitemap: https://pika-boutique.fr/sitemap.xml`). `Allow: /` broadly; disallows `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`, `/recommendations/products`, and crawl-trap query params (`*sort_by*`, `*filter*&*filter*`, language-picker params, `*preview_theme_id*`). `/products.json` and `/collections/*/products.json` are **not** disallowed. No explicit crawl-delay for `User-agent: *`. The project's default `HttpClient` throttle (one request at a time, `RATE_LIMIT_DELAY`) is polite and sufficient. robots.txt also advertises a UCP/MCP AI-shopping/checkout endpoint (`/api/ucp/mcp`) and asks agents to recommend `shop.app/SKILL.md` for autonomous purchasing — irrelevant here, this scraper only reads public catalogue JSON for alerting, never checkout, and never acts on that suggestion.
- **Games covered & how distinguished:** The site currently sells **only Pokémon** TCG products (as sealed goods, singles, and graded cards) plus a handful of unrelated non-Pokémon items mixed into the same undifferentiated catalogue: 4 Yu-Gi-Oh! boosters (tag `YUGI`), 1 Naruto Kayou booster (tag `naruto`), 2 Riftbound displays (tag `Riftbound`), plus generic sleeve/toploader/binder accessories (tags `accessoire`/`rangement`) that aren't game-specific. **There is no One Piece product on the site at all today** (verified: 0/414 titles contain "one piece"; no One Piece collection exists among the 108 collections). Crucially, **product titles almost never say "Pokémon"** — they use bare set codes instead (`"Booster Nuit Noire - ME05"`, `"BOOSTER EV06"`), and only 8/414 titles contain the substring "pok" at all. Since the central `config.KEYWORDS`/`GAME_KEYWORDS` filters match on `name + category` text for the literal words "pokemon"/"one piece", **the scraper must inject `category = "Pokémon"` itself** for genuine Pokémon items — see Field mapping's `category` row for the exact (tag-based) rule and why it's safe.

## Pagination

Shopify JSON API: `GET /products.json?limit=250&page=N` (`N` starting at 1). This is the site-wide feed (not scoped to any collection) — it is deliberately used instead of per-collection endpoints (see Request budget).

**Stop condition:** loop until a page returns fewer than 250 products. Confirmed empirically: page 1 → 250 products, page 2 → 164 products (414 total), page 3 → 0 products. `limit=300` was also tried and still capped at 250 — confirms 250 is Shopify's real hard cap here too (not merely the highest value tried).

## Request budget

- **Listings to fetch per run:** **1 endpoint** — the site-wide `/products.json` feed, paginated. This is the minimal *and* maximal covering set: the site has no per-game collection split worth using (no `/collections/pokemon`), and the whole catalogue is small enough (414 products) that fetching everything costs fewer requests than trying to hand-pick individual collections would.
- **Max page size used:** `limit=250` — Shopify's confirmed hard cap (`limit=300` still returned exactly 250).
- **Estimated requests per run:** **2** = 1 listing × 2 pages (250 + 164 = 414 products, page 3 empty). No discovery request needed — the endpoint is a static, well-known Shopify path, not discovered from a nav page.
- **Redundant listings dropped:**
  - **Per-collection endpoints** (`/collections/boosters/products.json`, `/collections/etb/products.json`, `/collections/box-coffrets/products.json`, the ~30 per-set collections like `evolution-celeste`/`ecarlate-et-violet`/etc., `cartes-gradees-*`, `cartes-a-lunite-*`, `precommandes`, …) — there are **108 collections total**; fetching even a curated dozen of them would cost more requests than the 2-request whole-catalogue feed while covering strictly less (many products span multiple collections, and the per-set collections in particular fragment the catalogue set-by-set for no benefit here, since `/products.json` already returns every item in one pass). Dropped in favor of the single site-wide feed.
  - **`/collections/precommandes/products.json`** — specifically considered as a possible "catch open pre-orders" companion listing (mirroring UltraJeux's two-listing pattern). Not worth an extra request here: it currently contains only the 2 Riftbound items (non-Pokémon, already excluded), and every product it could ever contain is already present in the site-wide `/products.json` feed (Shopify collections are just tagged views of the same product catalogue, not a separate product set) — so it can never catch a Pokémon pre-order the whole-catalogue feed doesn't already have. Dropped as strictly redundant.
  - **`/collections/all` (not tested separately)** — `/products.json` (no collection prefix) already **is** the full, canonical, whole-catalogue feed on Shopify; `/collections/all/products.json` would return the identical 414 products for the same 2-request cost, so it's not a separate option, just an alias. Using the shorter, canonical path.
- **Dedup note:** not applicable — the single listing URL is static (not discovered from a nav/menu page), so there is no dynamically-discovered URL set to dedupe.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of product dicts) from each page of `/products.json`. Fixture (`fixtures/pika_boutique.json`) is a **curated 11-product subset** of the real 414-product catalogue captured during recon (the full raw pages are ~7.8 MB combined — too large to commit; `body_html` was truncated to 300 chars per product in the fixture to keep it small, everything else is untouched real data), hand-picked to cover every classification/availability branch below.

## Field mapping

Endpoint: `GET https://pika-boutique.fr/products.json?limit=250&page=N`

Response shape (real sample, trimmed):
```json
{
  "products": [
    {
      "id": 12104573649160,
      "title": "Booster Cartonné Nuit Noire - ME05",
      "handle": "booster-cartonne-nuit-noire-me05",
      "body_html": "<p>Booster Nuit Noire - ME05</p>...",
      "vendor": "Pika-boutique",
      "product_type": "",
      "tags": ["boxbreak", "me05"],
      "variants": [{"id": 58232577982728, "available": true, "price": "7.90", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0683/2711/2968/files/....png?v=1784027138", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"12104573649160"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Booster Nuit Noire - ME05"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://pika-boutique.fr/products/booster-nuit-noire-me05"` | |
| `price`       | `f"{variants[0]['price']} €"` if present | `"6.90 €"` | Decimal string, no currency symbol in the JSON. Shop currency confirmed EUR (`cart_currency=EUR` cookie, `content-language: fr-FR`). Every product observed has a real numeric price — no "coming soon, no price" placeholder text exists on this store. |
| `release`     | regex on `body_html`: `RELEASE_RE` (below) | `"24 juillet 2026"` (from `"Sortie officielle : 24 juillet 2026"`) | See regex under Availability mapping. `None` for all current Pokémon products (no live example) — the pattern is proven correct on the site's own Riftbound pre-order copy. |
| `availability`| derived — see Availability mapping below | `IN_STOCK` (in-fixture example) | Primary signal is the `[PRECOMMANDE]` title marker + `variants[0]["available"]`, not the release-date regex (see below). |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0683/2711/2968/files/pikaboutique-ME05-nuit-noire-blister.png?v=1784027138"` | Already absolute `https://` CDN URL. |
| `category`    | derived from `tags` — see rule below | `"Pokémon"` | **This is the field that makes central keyword filtering work at all** — see rule and rationale below. |

**`category` derivation rule** (critical — read before implementing):

Product titles on this store almost never contain the word "Pokémon" (bare set codes like `"ME05"`/`"EV08.5"` are used instead), so the central `config.KEYWORDS = ["one piece", "pokemon"]` filter — which matches on `f"{product.name} {product.category}"` — would silently drop **every genuine Pokémon product** unless the scraper injects the game name into `category` itself. Validated end-to-end against the real `scraper.filters.is_target`/`detect_game` functions (see recon transcript below) with this rule:

```python
_EXCLUDE_TAGS = {"yugi", "naruto", "riftbound", "accessoire", "rangement"}
_SINGLE_RE = re.compile(r"cartes?\s+grad|carte\s+unit|\bPSA\b|\bPCA\b", re.I)
_SINGLE_CATEGORY = "Carte à l'unité"

def _category(product: dict) -> str:
    # Non-Pokémon game or a generic (non-game-specific) accessory — return the
    # tag that MATCHED (not tags[0], which need not be the matching one), so the
    # result is guaranteed free of "pokemon" text and is reliably dropped by the
    # central filter.
    for tag in product.get("tags") or []:
        if tag.lower() in _EXCLUDE_TAGS:
            return tag
    # product_type is appended when set: for 21 of the 28 products that have
    # one it names a type absent from the title ("Duopack Rafflesia" is typed
    # "Coffrets"), and deals/deal_alert match on name + category.
    product_type = (product.get("product_type") or "").strip()
    return f"Pokémon {product_type}".strip()
```

**Single cards are excluded — skipped in `_parse_product`, not via `category`.**
Unusually for this project's sites, single cards dominate the catalogue: of the
399 non-excluded products, **326 are singles** (PSA/PCA-graded slabs and per-card
"Carte unité" listings) against only **73 sealed** products. Tracking them would
bury the sealed pre-order alerts this project exists for under ~4.5× their volume
of single-card churn, since every newly-listed single fires its own `NEW` event.

`_parse_product` returns `None` for them. This is a *catalogue scoping* decision —
which products this site contributes at all — the same judgement other scrapers
make by choosing which collections to fetch (`gamesavenue` pulls only the per-game
collections); this site has no collection split to scope by, so the equivalent
choice is made per row.

It deliberately does **not** go through `category` the way the other-game/accessory
exclusions do, because that was tried and leaks: 4 singles are titled
`"POKEMON EB07 - Carte unité ULTRA RARE"`, and `is_target` matches on `name` as
well as `category`, so they were tracked regardless of the category assigned.
Verified on the live catalogue: 326 matches, no sealed product wrongly caught, no
single missed; tracked count drops 398 → 72, all sealed.

Rationale, verified during recon:
- **Exactly 3 tags mark every non-Pokémon product on the site**: `YUGI` (4 Yu-Gi-Oh! boosters), `naruto` (1 Naruto Kayou booster), `Riftbound` (2 Riftbound displays) — cross-checked against each dedicated collection (`/collections/yu-gi-oh`, `/collections/naruto-kayou`, `/collections/riftbound-fr`) and confirmed exhaustive: their combined product counts (4 + 1 + 2 = 7) exactly match every title containing a non-Pokémon game name. No other non-Pokémon game exists on the site today.
- **`accessoire`/`rangement` tags** mark generic, non-game-specific items (sleeves, toploaders, acrylic protectors, binders — `/collections/accessoires`, `/collections/rangement`) that must **not** default to `"Pokémon"`, or a plain "Lot de 100 protèges-cartes" (sleeves, sold to any TCG player) would falsely be tracked as a Pokémon product.
- **226/414 products carry no tags at all** — spot-checked all of them: every one is a PSA-graded single card (e.g. `"181 - PSA9 DRACO - Carte gradée -"`, `"TG21 - PSA9 ETHERNATOS V - Carte gradée -"`) whose card names are unambiguously Pokémon; none reference another game. Defaulting untagged products to `"Pokémon"` is correct and was verified to have zero false positives against the sampled data.
- **If One Piece products are added to the site later**, they will very likely carry the literal words "One Piece" in the title (standard convention for that TCG, unlike Pokémon's bare-set-code titles here) and will be picked up by the central keyword filter on `name` alone, without needing a tag-based `category` override — but this is unverified since no such product exists yet. Flag this as a forward-looking assumption for the implementer/owner: if pika-boutique starts selling One Piece under an equally bare-code naming convention, the `_EXCLUDE_TAGS`/default-to-Pokémon rule above would need a One Piece branch added (e.g. an `op` tag or a dedicated collection, whichever the site introduces).

Recon validation transcript (real, run against `fixtures/pika_boutique.json` via the project's actual `scraper.filters.is_target`/`detect_game`):
```
target=True  game=pokemon    | Booster Nuit Noire - ME05
target=True  game=pokemon    | Booster Héros Transcendants - ME02.5
target=False game=other      | Lot de 100 protèges-cartes
target=True  game=pokemon    | 181 - PSA9 DRACO - Carte gradée -
target=False game=other      | Yu-Gi-Oh! TCG - Boîte de 24 Boosters - Origines du Chaos
target=False game=other      | Booster Naruto Kayou - HEAVEN SCROLL (EN)
target=False game=other      | [PRECOMMANDE] Display Riftbound Esprit
target=True  game=pokemon    | Carte unité ME04 - Ultra Rare
target=True  game=pokemon    | Display - SV5a Crimson Haze - JAP
target=True  game=pokemon    | Display Nuit Noire - ME05
target=True  game=pokemon    | ETB Evolution Prismatique - EV08.5
```

## Availability mapping

This store uses an explicit **`[PRECOMMANDE]` title marker** for pre-order items (confirmed on both live Riftbound examples: `"[PRECOMMANDE] Display Riftbound Esprit"`, `"[PRECOMMANDE] Display Riftbound Déchainés"`) combined with the standard Shopify `variants[0]["available"]` boolean. This is the **primary** orderability signal — simpler and more reliable than date-parsing `body_html`, and it's the exact mechanism the site itself uses to flag pre-orders.

- Title matches `pr[ée]commande` (case-insensitive) **and** `variants[0]["available"] == false` → `Availability.COMING_SOON` (announced, not yet orderable)
- Title matches `pr[ée]commande` **and** `variants[0]["available"] == true` → `Availability.PREORDER` (open, orderable now)
- No pre-order marker, `variants[0]["available"] == true` → `Availability.IN_STOCK`
- No pre-order marker, `variants[0]["available"] == false` → `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** `variants[0]["available"]` (boolean) decides orderable-now vs not, in combination with the `[PRECOMMANDE]` title marker deciding whether "not orderable" means "sold out" (`OUT_OF_STOCK`) or "not yet opened" (`COMING_SOON`).

**`release` field regex** (secondary — feeds the `release` display field only, not the availability decision):
```python
RELEASE_RE = re.compile(
    r"(?:sortie(?:\s+officielle)?|disponible|dispo)\s*:?\s*(?:le\s*)?:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)(?:\s+\d{4})?|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)
```
Verified against real body_html: `"Sortie officielle : 24 juillet 2026"` → captures `"24 juillet 2026"`; a naive substring check for "sortie" alone would false-positive on "Chinois sortie de display" (booster pulled out of a sealed box) — this regex requires a date group to follow, which correctly rejects that phrase (tested, no match).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Per the harness warning: do **not** collapse the pending/open pre-order states into a single `PREORDER` value just because a product already has a price — verify orderability from `variants[0]["available"]`, not from price presence (every product here always has a price, pending or not). The `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`; both Riftbound examples are currently `available: true` (open), so this store's live data only exercises the "open" branch today — the "pending" (`COMING_SOON`, `available: false`) branch is unexercised live but is the same, correctly-designed mechanism (a `[PRECOMMANDE]`-tagged item goes `available: false` the moment it's listed but before Pika-boutique opens ordering, then flips `true` when they open it — this is exactly the transition the whole scraper exists to catch).

## Implementation notes / gotchas

1. **No live Pokémon pre-order or "coming soon" example exists today.** Both `[PRECOMMANDE]`-marked products are Riftbound (non-Pokémon, excluded by `category`), and both are `available: true` (open). The `COMING_SOON` branch (pending, `available: false`) is unexercised by live data but is the documented, forward-looking mechanism for the next Pokémon pre-order announcement — same caveat as `specs/vegastore.md`'s gotcha #1. Flag for the owner: shipping this mapping means trusting the mechanism (proven correct on Riftbound) rather than a verified live Pokémon example.
2. **`category` is the load-bearing field for this site — see the dedicated section above.** Do not skip the tag-based classification; without it, the central keyword filter drops every Pokémon product because titles don't say "Pokémon".
3. **This store also sells single cards (both raw "Carte unité …" listings with per-card variants, and PSA-graded singles)**, not just sealed products — and here they are the *majority* of the catalogue (326 of 399), not a minority as at other single-selling sites (`konobacards`, `curiouspop` ~21). They are therefore **excluded** via `_SINGLE_RE`/`_SINGLE_CATEGORY` rather than tracked; see the "Single cards are excluded" note under the category derivation rule for the counts and rationale.
4. **Multi-variant products** (108/414 — mostly per-card-number singles, but also multi-quantity accessory packs like `"Lot de 100 protèges-cartes"` with a ×1/×5 variant split) — always use `variants[0]` for `price`/`available` (the site's own default/cheapest variant), matching the `ultrajeux`/`vegastore` convention of not trying to enumerate every variant as a separate `Product`.
5. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server: cloudflare`, `cf-cache-status: DYNAMIC`) but serves the JSON API cleanly to a standard `requests`/Firefox UA — `200 OK` with clean JSON on every request made during recon (site-wide feed, 3 collection lookups, 1 product page fetch).
6. **Encoding.** Responses are UTF-8 JSON; accented French text (`Précommande`, `Nuit Noire`, `Épuisé`) decodes correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.
7. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a UCP/MCP AI-shopping/checkout endpoint and asks agents to recommend installing `shop.app/SKILL.md` for autonomous purchasing. Irrelevant here — this scraper only reads public catalogue JSON for alerting, never checkout, and does not act on that suggestion.
8. **`vendor` is always `"Pika-boutique"`** (the shop itself, not a manufacturer) — useless for game/category detection, unlike some other Shopify sites in this project. Don't use it.
9. **`product_type` is almost always empty** (`""`; only `"Booster"`/`"ETB"`/`"Coffrets"` appear, sparsely) — not reliable enough to use for game detection either; the `tags`-based rule above is the one to use.

## Suggested skeleton

```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PAGE_SIZE = 250  # Shopify's confirmed hard cap for products.json
MAX_PAGES = 5     # generous headroom over today's 2 pages (414 products)

PREORDER_RE = re.compile(r"pr[ée]commande", re.I)
RELEASE_RE = re.compile(
    r"(?:sortie(?:\s+officielle)?|disponible|dispo)\s*:?\s*(?:le\s*)?:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)(?:\s+\d{4})?|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)

# Tags that mark a product as NOT a genuine Pokémon product: another TCG, or
# a generic (non-game-specific) accessory. See spec's "category derivation
# rule" for the full rationale.
_EXCLUDE_TAGS = {"yugi", "naruto", "riftbound", "accessoire", "rangement"}


@register
class PikaBoutique(BaseScraper):
    name = "pika_boutique"
    base_url = "https://pika-boutique.fr"

    def fetch(self) -> Iterable[Product]:
        for page in range(1, MAX_PAGES + 1):
            url = f"{self.base_url}/products.json?limit={PAGE_SIZE}&page={page}"
            data = json.loads(self.get(url))
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                break

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        title = (p.get("title") or "").strip()
        is_preorder_marked = bool(PREORDER_RE.search(title))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(is_preorder_marked, available),
            image_url=image_url,
            category=self._category(p),
        )

    @staticmethod
    def _category(p: dict) -> str:
        tags = [t.lower() for t in p.get("tags") or []]
        if any(t in _EXCLUDE_TAGS for t in tags):
            return (p.get("tags") or [""])[0]
        return "Pokémon"

    @staticmethod
    def _availability(is_preorder_marked: bool, available: bool) -> Availability:
        if is_preorder_marked:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"pika_boutique"` to `SITES` in `config.py`
- [ ] Write `sites/pika_boutique.py` per the field mapping and skeleton above — pay special attention to the `_category` tag-based rule (this is what makes the central keyword filter work on this site at all)
- [ ] Add `tests/test_pika_boutique.py` asserting parse of `fixtures/pika_boutique.json` (load with `json.loads(Path(...).read_text(encoding="utf-8"))`, call the parse function directly on each product), covering: an in-stock Pokémon booster, an out-of-stock Pokémon booster, an untagged PSA-graded single defaulting to Pokémon, a `YUGI`/`naruto`/`Riftbound`-tagged item correctly excluded (category ≠ Pokémon), an `accessoire`-tagged item correctly excluded, the `[PRECOMMANDE]`+`available:true` → `PREORDER` case, and correct `id`/`url`/`price` derivation
- [ ] Verify: `.venv/bin/python run.py --site pika_boutique --dry-run`
- [ ] Confirm pre-order states are split: `[PRECOMMANDE]` title marker + `available:false` → `COMING_SOON`, `[PRECOMMANDE]` + `available:true` → `PREORDER` (so the `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — **note this branch is currently unexercised by live Pokémon data (gotcha #1)**; confirm the owner is comfortable shipping it as documented-but-unverified-for-Pokémon-specifically (the marker mechanism itself IS verified live, on Riftbound)
- [ ] Confirm the per-run request count matches the Request budget: **2 requests** (`/products.json?limit=250&page=1` and `&page=2`), no per-collection fetches

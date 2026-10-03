# Site spec: outpost

> **Update 2026-10-03 (coverage audit) — the three collections below no longer cover
> the shop; the scraper reads the root `/products.json` instead.** The `pokemon`
> collection does not hold every Pokémon product: the in-stock ME3 ETBs (FR/EN), ME3
> display/bundle/tripack and ME04 bundle/tripack were never in it, and 19 "30e
> Anniversaire" products left `precommande-pokemon` on release and never entered it
> (still published, silently dropped from tracking). The root catalogue lists every
> published product — **1,852, 8 pages = 8 requests/run** (was 4; `collections.json`'s
> `products_count` of 1,104 for `all` is not the published count). Game comes from
> `product_type` ("Pokemon" / "One Piece") via `category`, as before. Tracked 578 →
> 667: 54 products never seen before (15 in stock), the rest ghosts back in tracking.
> The root also serves the accessory shelf, so `product_type == "Accessories"` is
> dropped in the plugin (3 acrylic cases named "Pokémon/One Piece - Arkane Shield …").
> The fetched/dedupe ordering notes below (gotcha #1) no longer apply.

- **Base URL:** `https://outpostbrussels.be`
- **Listing URL(s):**
  - `https://outpostbrussels.be/collections/precommande-pokemon/products.json?limit=250` — Pokémon pre-order collection (14 items, 1 page). Primary source for **new Pokémon pre-orders**.
  - `https://outpostbrussels.be/collections/pokemon/products.json?limit=250&page=N` — full Pokémon catalogue (498 items, 2 pages). Needed **only** to catch PREORDER → IN_STOCK graduation (see Request budget — preorder items are *not* present here while still pre-ordered).
  - `https://outpostbrussels.be/collections/one-piece-1/products.json?limit=250` — full One Piece catalogue **including** its pre-orders (67 items, 1 page). Covers both new pre-orders and release-graduation for One Piece in a single request.
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via `powered-by: Shopify` response header and a matching `robots.txt` (Shopify-generated, references `shop.app`/UCP). No JS execution needed; no HTML scraping required at all.
- **robots.txt / rate limits:** Standard Shopify robots.txt. `Allow: /` generally; disallows `/cart`, `/checkout`, `/account`, admin/internal paths, and crawl traps (`*sort_by*`, `*filter*&*filter*`, etc.) — none of which we touch. No explicit crawl-delay for `User-agent: *`. The default `HttpClient` throttle (one request at a time, project-wide rate limit) is sufficient and polite. `/collections/<handle>/products.json` is not disallowed.
- **Games covered & how distinguished:** Each listing above is already single-game (URL/collection selects the game), so set `game_hint` per fetch or rely on `product_type` (`"Pokemon"` / `"One Piece"`) — either is reliable. No cross-game listing is used, so no keyword ambiguity.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at 1).

- `limit=250` is the confirmed hard cap for this endpoint (tested; `limit=250` returns exactly up to 250, extra rows are simply not present in a smaller collection).
- **Stop condition:** the `products` array in the response is empty (`len(data["products"]) == 0`). Confirmed empirically:
  - `precommande-pokemon` page 2 → `0` products (1 page total).
  - `one-piece-1` page 2 → `0` products (1 page total).
  - `pokemon` page 2 → `248` products, page 3 → `0` products (2 pages total, 498 products).

## Request budget

- **Listings to fetch per run:** 3 collections — `precommande-pokemon` (1 page), `pokemon` (2 pages), `one-piece-1` (1 page). This is the minimal set that gives full pre-order + release-graduation coverage for both target games (see justification below).
- **Max page size used:** `limit=250` — the real Shopify cap for `products.json` (verified: asking for 250 returns up to 250; no higher limit is honored).
- **Estimated requests per run:** **4** = 1 (`precommande-pokemon`) + 2 (`pokemon`, 498 items ÷ 250/page) + 1 (`one-piece-1`). No discovery request needed — all three collection handles are static and hand-picked from the (one-time, recon-only) `collections.json` inspection; they are hardcoded in the scraper, not re-discovered every run.
- **Redundant listings dropped:**
  - `collections/preorders` (76 items, all TCGs) — its Pokémon subset (14) and One Piece subset (2) are byte-for-byte the same set of products already covered by `precommande-pokemon` and `one-piece-1`. It adds 60 irrelevant Lorcana/MTG items and zero unique Pokémon/One Piece coverage. Dropped.
  - `collections/one-piece-2` (11 items) — verified to be a **strict subset** of `one-piece-1` (`one-piece-2` handles ⊆ `one-piece-1` handles, union = `one-piece-1`). Dropped as fully redundant.
  - Per-category Pokémon collections (`pokemon-booster-display` 2 items, `pokemon-coffret` 3, `pokemon-deck` 26, `elite-trainer-box` 2, `pokemon-tin` 4) — these look stale/under-maintained (e.g. only 2 booster displays site-wide is implausible) and do not reliably cover new SKUs. Not used.
  - There is **no** dedicated `precommande-one-piece` collection — One Piece pre-orders live directly inside `one-piece-1` (tagged `Preorder`), so no extra request is needed for One Piece pre-orders specifically.
- **Dedup note:** these 3 listing URLs are **hardcoded**, not discovered from a nav page, so there is no href-dedup step needed. However: **the same product id can legitimately appear in two of the three listings within a single run** (e.g. a Pokémon item present in both `precommande-pokemon` and `pokemon` during its transition week — see gotcha #1). This is a same-run duplicate-yield concern, not a discovery-dedup concern; handle it in `fetch()` (see Implementation notes).

## Product container

Not applicable (JSON API, no HTML container). Iterate `data["products"]` (a flat list of product objects) from each collection's JSON response.

## Field mapping

Endpoint: `GET https://outpostbrussels.be/collections/<handle>/products.json?limit=250&page=N`

Response shape (abridged, one product):
```json
{
  "products": [
    {
      "id": 15842803319118,
      "title": "Pokémon - Mega Greninja ex Premium Collection Box - EN",
      "handle": "pokemon-mega-greninja-ex-premium-collection-box-en",
      "body_html": "<p>...</p><h3>Additional information</h3><ul><li>Language: English</li><li>Release date: 2026-07-03</li><li>Brand: Pokémon</li></ul>",
      "product_type": "Pokemon",
      "tags": ["Anglais", "Box", "conditional", "crazy", "EN", "FLAG", "pokemon", "Preorder", "Preorders", "welcome"],
      "variants": [{"id": 59716786815310, "available": true, "price": "54.99", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0274/7154/4387/files/....jpg?v=1779446462", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"15842803319118"` | Numeric Shopify product id — globally unique, immutable, stable across collections/runs. |
| `name`        | `product["title"].strip()` | `"Pokémon - Mega Greninja ex Premium Collection Box - EN"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` (or `self.absolute(f"/products/{handle}")`) | `"https://outpostbrussels.be/products/pokemon-mega-greninja-ex-premium-collection-box-en"` | |
| `price`       | `f"{variants[0]['price']} €"` if `variants[0].get("price")` else `None` | `"54.99 €"` | Price is a decimal string, no currency symbol (`"54.99"`); append `" €"`. No true "no price yet" case was observed on this site — see Availability mapping. |
| `release`     | regex on `body_html`: `r"(?:Release date|Date de sortie)\s*:?\s*([0-9]{4}-[0-9]{2}-[0-9]{2})"` | `"2026-07-03"` | Present in the EN listing as `"Release date: YYYY-MM-DD"`, in the FR listing as `"Date de sortie : YYYY-MM-DD"`. **Not present on every product** — e.g. FR-language displays/ETBs in the `precommande-pokemon` fixture omit it (only some FR entries have it; verify per-product, treat as optional and fall back to `None`). |
| `availability`| derived — see Availability mapping below | `PREORDER` | Use `tags` + `variants[0]["available"]`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0274/7154/4387/files/pokemon-mega-greninja-ex-premium-collection-box-en.jpg?v=1779446462"` | Already an absolute `https://` CDN URL — no `self.absolute()` needed, but harmless if applied. |
| `category`    | `product.get("product_type", "")` | `"Pokemon"` (or `"One Piece"`) | Matches the game 1:1 for these listings; also settable via `game_hint` per collection since each listing is single-game. |

Validated against the saved fixtures (`fixtures/outpost_precommande_pokemon.json`, `fixtures/outpost_one_piece.json`, `fixtures/outpost_pokemon_catalog.json`) — see sample extraction below.

## Availability mapping

Priority order (for pre-orders, `available` is the "orderable now?" signal — see gotcha #2):

- `"preorder"`/`"preorders"` in `[t.lower() for t in tags]` **and** `variants[0]["available"] == true` → `Availability.PREORDER` (pre-order **open** — orderable now, has a real price)
- `"preorder"`/`"preorders"` in tags **and** `variants[0]["available"] == false` → `Availability.COMING_SOON` (announced but **not yet orderable**; the site shows it as out of stock). This is what makes `PREORDER_OPEN` fire on the later `COMING_SOON → PREORDER` flip — without it the pre-order-open alert never happens.
- no preorder tag, `variants[0]["available"] == true` → `Availability.IN_STOCK`
- no preorder tag, `variants[0]["available"] == false` → `Availability.OUT_OF_STOCK`

Observed on the fixtures:
- `fixtures/outpost_precommande_pokemon.json` (14 products): all tagged `Preorder` with a real price; `available` is `true` for 4 (→ PREORDER, open) and `false` for 10 (→ COMING_SOON, announced/pending).
- `fixtures/outpost_one_piece.json` (67 products): the 2 OP-17 displays are tagged `Preorder` with `available: false` (→ COMING_SOON, pending), rest split between IN_STOCK/OUT_OF_STOCK by `available`.
- `fixtures/outpost_pokemon_catalog.json` (15-product sample of the 498-item full catalogue): 0 pre-order tags (confirms pre-order items are absent from the `pokemon` collection until released), mix of IN_STOCK/OUT_OF_STOCK by `available`.

```python
@staticmethod
def _availability(tags: list[str], available: bool) -> Availability:
    norm_tags = {t.lower() for t in tags}
    is_preorder = "preorder" in norm_tags or "preorders" in norm_tags
    if is_preorder:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Implementation notes / gotchas

1. **Same-run duplicate product ids across listings.** During a Pokémon item's release week it can appear in both `precommande-pokemon` (as PREORDER) and `pokemon` (as IN_STOCK) within the *same* `fetch()` call — `diff()` iterates the `kept` list in yield order and would otherwise fire two (possibly conflicting) events for the same id in one run, and the final saved snapshot would be whichever listing was yielded last. **Fix in `fetch()`**: accumulate into a `dict[str, Product]` keyed by product id across all three listings before yielding (later listings overwrite earlier ones — since `pokemon`/`one-piece-1` reflect the more current/authoritative state, fetch `precommande-pokemon` first and the catalogue listings after, so the catalogue's view wins on the rare overlap day). Then `yield from that_dict.values()`.

2. **For pre-orders, `available` distinguishes "open" from "announced".** A `Preorder`-tagged item sits at `variants[0]["available"] == false` while it is merely *announced* (the site shows it as out of stock / not orderable), then flips to `true` when the pre-order actually opens. Map `false` → `COMING_SOON` (pending) and `true` → `PREORDER` (open), so a `PREORDER_OPEN` event fires on the transition and the user is alerted the moment it becomes orderable. (Earlier recon wrongly treated all `Preorder`-tagged items as open regardless of `available`; that suppressed the open alert entirely — corrected here.)

3. **Tag hygiene is unverified over time.** It's unconfirmed (can't be from a single snapshot) whether the store reliably strips the `Preorder`/`Preorders` tag the moment a product releases and becomes purchasable in the `pokemon` collection. If the tag lingers, a released product would be misclassified as PREORDER forever (and RELEASED would never fire). Flag as a risk to watch after a few weeks of live runs; no static fix possible from recon alone.

4. **No dedicated One Piece pre-order collection.** Unlike Pokémon, there is no `precommande-one-piece`; One Piece pre-orders live directly inside the general `one-piece-1` collection (tagged `Preorder`). Do not add a separate URL for it — `one-piece-1` alone gives full coverage in 1 request.

5. **`release` regex is not always present.** In the `precommande-pokemon` fixture, only some entries (mostly the EN-language / most-recently-added ones) include a "Release date"/"Date de sortie" line in `body_html`; several FR entries in the same fixture have no match. Treat as optional — `None` is a valid, expected result, not a bug.

6. **`hors-stock`/`en-stock` tags are unreliable; trust `variants[0]["available"]` instead.** Spot-checked a product tagged `en-stock` with `available: false` in the `pokemon` catalogue sample — the tag lags reality. Do not use these two tags for availability; they're store-side manual/legacy tags, not derived from live inventory.

7. **Pagination cap growth.** The `pokemon` collection is already 498 items / 2 pages and will keep growing as more Pokémon products release into it over time; it may need a 3rd page eventually. The `while True` / empty-response stop condition (per Pagination above) handles this automatically — no hardcoded page count.

8. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server: cloudflare` header) but serves the JSON API cleanly to a standard `requests`/Firefox UA with no CAPTCHA or JS challenge.

9. **Encoding.** Responses are UTF-8 JSON; accented French text (é, è, à) decodes correctly with `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.

10. **`agents.md` / UCP notice in `robots.txt`.** The site's `robots.txt` references an "agent instructions" file and a UCP/MCP shopping endpoint aimed at AI shopping agents that *complete purchases*. This scraper only reads public catalogue JSON for alerting — it does not use or need the UCP/MCP checkout flow, and robots.txt explicitly allows the collection JSON paths we use.

## Suggested skeleton

```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(
    r"(?:Release date|Date de sortie)\s*:?\s*([0-9]{4}-[0-9]{2}-[0-9]{2})"
)


@register
class Outpost(BaseScraper):
    name = "outpost"
    base_url = "https://outpostbrussels.be"

    # Order matters: fetch the pre-order-only listing first, then the full
    # catalogues, so that on overlap days (item present in both) the
    # catalogue's more-current view wins when we dedupe by id below.
    _collections = [
        "precommande-pokemon",  # Pokémon pre-orders only (1 page)
        "pokemon",              # full Pokémon catalogue (2 pages) — catches releases
        "one-piece-1",           # full One Piece catalogue incl. its pre-orders (1 page)
    ]

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle in self._collections:
            for product in self._scrape_collection(handle):
                by_id[product.id] = product  # later listings overwrite earlier ones
        yield from by_id.values()

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        page = 1
        while True:
            url = (
                f"{self.base_url}/collections/{handle}"
                f"/products.json?limit=250&page={page}"
            )
            data = json.loads(self.get(url))
            products = data.get("products", [])
            if not products:
                break
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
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
        tags = p.get("tags", [])

        m = RELEASE_RE.search(p.get("body_html", ""))
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(tags, price, available),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(tags: list[str], available: bool) -> Availability:
        norm_tags = {t.lower() for t in tags}
        is_preorder = "preorder" in norm_tags or "preorders" in norm_tags
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"outpost"` to `SITES` in `config.py`
- [ ] Write `sites/outpost.py` per the field mapping and skeleton above — remember the same-run dedup-by-id step (gotcha #1)
- [ ] Add `tests/test_outpost.py` asserting parse of `fixtures/outpost_precommande_pokemon.json`, `fixtures/outpost_one_piece.json`, and `fixtures/outpost_pokemon_catalog.json` (load with `json.loads(Path(...).read_text())`, call `_parse_product()` directly on each product — no HTML/BeautifulSoup involved)
- [ ] Verify: `.venv/bin/python run.py --site outpost --dry-run`
- [ ] Confirm the per-run request count matches the Request budget: **4 requests** (1 + 2 + 1), max page size `limit=250` used throughout, no `collections/preorders` or `collections/one-piece-2` fetch (redundant, dropped), no dynamically-discovered URLs to dedupe (all 3 handles are hardcoded)

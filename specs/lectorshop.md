# Site spec: lectorshop

- **Base URL:** https://lectorshop.com
- **Listing URL(s):** `https://lectorshop.com/products.json?limit=250` — the **whole
  published catalogue** in one endpoint (root, not a collection). No per-game listing is
  needed; see "Request budget" below.
- **Rendering:** JSON API (Shopify storefront `products.json` — no HTML scraping needed).
- **robots.txt / rate limits:** Standard Shopify robots.txt (`https://lectorshop.com/robots.txt`).
  `/products.json` and `/collections/*/products.json` are **not** disallowed (only
  admin/cart/checkout/account/AJAX-internals and filter/sort crawl-traps are). No explicit
  crawl-delay. robots.txt documents an agentic UCP/MCP discovery flow for *transacting*
  agents (checkout) — not relevant to read-only scraping. **Cloudflare 429 observed on
  plain `curl` from the recon sandbox** (`Retry-After: 60`, repeatable across several
  minutes) while `python-requests` (urllib3 TLS fingerprint) got a clean `200` from the
  same IP seconds apart, and Anthropic's own WebFetch infra (different IP) also succeeded
  throughout. This is the same signature `ADDING_A_SITE.md` documents for a TLS-fingerprint
  block — **treat this as another Shopify site needing `impersonate = "chrome"`** (see
  Implementation notes). It may also simply have been this sandbox IP's Cloudflare score
  from unrelated recent activity; either way `impersonate = "chrome"` is required anyway
  per project policy (every Shopify site sets it), so this is not a blocking finding, just
  corroborating evidence.
- **Games covered & how distinguished:** Both **Pokémon** and **One Piece** are sold,
  alongside Lorcana / Riftbound / Naruto Kayou / accessories (all out of scope, dropped by
  central `config.KEYWORDS`/`GAME_KEYWORDS`). There is **no dedicated Pokémon/One Piece
  Shopify collection needed** — game is carried in the product **title**, not `vendor`
  (always the single string `"LECTOR"`, useless for game detection) and not reliably in
  `tags` (only 116/239 products carry a game tag — `pokemon`/`onepiece`/`riftbound`/
  `lorcana` — the rest have `tags: []`). Of 239 published products: **184 have "pokemon"
  in the title, 21 have "one piece"** — both match central `GAME_KEYWORDS`
  (`["pokemon", "pokémon"]` / `["one piece", "one-piece"]`) with no extra work. **3 known
  gaps** (Pokémon products whose title omits the game word entirely — see gotcha 1).

## Pagination
`GET /products.json?limit=250&page=N` — the store-wide root endpoint (not a collection).
Shopify's per-page cap is 250. **The entire published catalogue is 239 products — it fits
on page 1.** Verified live: page 1 returns 239 products, page 2 returns 0. Use the shared
`scraper.shopify.iter_collection_products(self, handle=None)` helper, which already stops
when a page returns fewer than `page_size` products — so today this costs exactly **one**
request, and it will automatically cost a second only once the catalogue grows past 250
published products (no site-specific pagination code needed).

## Request budget
- **Listings to fetch per run:** **1** — the store-wide root `/products.json`. This single
  feed already contains every product currently for sale (in stock, sold out, and
  pre-order/announced), so no separate pre-order or per-game collection is needed at all —
  unlike sites where pre-order state lives in a distinct collection (e.g. `kairyu`'s
  `precommandes`), here the `[PRECOMMANDE]` marker and the `available` flag live directly
  on every product in the root feed (see Availability mapping).
- **Max page size used:** `limit=250` — Shopify's hard cap
  (`scraper.shopify.PAGE_SIZE`), already the max the shared helper uses.
- **Estimated requests per run:** **1** — verified live: `products.json?limit=250&page=1`
  returns all 239 published products, `page=2` returns 0 (confirmed 2026-07-31). This is
  the leanest possible plan for full Pokémon + One Piece coverage: one request captures
  every availability state (in stock, out of stock, pre-order pending, pre-order open) for
  the whole catalogue, games included. Using the shared `iter_collection_products` helper
  means this scales gracefully (an automatic 2nd request) if the catalogue ever exceeds 250
  published items — no manual re-tuning needed.
- **Redundant listings dropped:** Sampled `pokemon-fr` (183 products), `one-piece` (21),
  `japonais` — JP/CN Pokémon (43), `scelle-recent` (117), `scelle-vintage` (38) — **every
  single id in every one of these collections is already present in the root feed** (0
  missing, verified by set-difference on product ids). None of them adds coverage a
  dedicated per-game/per-language collection request would be worth; scraping any of them
  would be a pure duplicate cost. There is also no separate "pre-order" collection on this
  store — pre-order state is a per-product signal in the root feed itself (title marker +
  `available`), not collection membership, so there is nothing analogous to `kairyu`'s
  extra `precommandes` request to make here.
- **Dedup note:** Not applicable — the one listing URL is a hard-coded constant
  (`/products.json`, no handle), not discovered from a nav/menu page, so there is no
  dynamic-URL dedup concern.

## Product container
This is a **Shopify JSON API**, not HTML — there is no CSS "container" to select. Each
element of the top-level `products` array in the JSON response is one product (239 in the
fixture). Use `scraper.shopify.iter_collection_products(self, None)` (handle=`None` reads
the store-wide root, not a collection) to paginate and yield raw product dicts, and
`scraper.shopify.parse_common_fields(p, self.base_url)` for the common fields — same
pattern as `sites/kairyu.py`.

Fixture: `fixtures/lectorshop.json` — the full `products.json?limit=250` page-1 response
(239 products; page 2 verified empty live, not saved as a separate fixture since it adds
nothing).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (numeric Shopify product id) | `"10672954376529"` | Stable & unique — verified 239/239 unique in the fixture. `parse_common_fields` extracts this directly. |
| name          | `product["title"]` | `"[PRECOMMANDE] Display - Pokémon - Equilibre Parfait - ME3 - Scellé - Français"` | Raw, not stripped of the `[PRECOMMANDE]` prefix — matches project convention of leaving the site's own wording intact (cf. `sites/kairyu.py`). |
| url           | `f"{base_url}/products/{handle}"` | `https://lectorshop.com/products/precommande-display-pokemon-equilibre-parfait-me3-scelle-francais` | `parse_common_fields` builds this. |
| price         | cheapest variant `price` (`f"{price} €"`) — only 2/239 products are multi-variant and both have **identical** prices across variants, so `variants[0]` is safe here, but prefer `any(v["available"])` for the availability check (see gotcha 3) | `"195.00 €"` | `parse_common_fields` already rejects a non-positive/placeholder price as `None`. |
| release       | regex over `product["body_html"]`: `exp[ée]di(?:tion\|[ée]es?)[^<]{0,40}?partir du\s*:?\s*([^<.\n]+)` (case-insensitive) | `"30 mars 2026"` | Present on ~14/239 products (site copy mentioning an original ship date); `None` when absent — don't fail the product over it. This text is **not live state** — see gotcha 2. |
| availability  | `[PRECOMMANDE]` title marker + variant `available` (see mapping below) | `COMING_SOON` | **Not** derived from price — see the warning below. |
| image_url     | `product["images"][0]["src"]` | `https://cdn.shopify.com/s/files/1/0785/5515/2721/files/PRECOMMANDE_Display_-_Pok_mon_-_Equilibre_Parfait_-_ME3_-_Scell_-_Fran_ais.svg?v=1772562541` | `None` if `images` empty (none were, in the fixture). Note: served as `.svg` — a Shopify quirk on this store, not an error. |
| category      | `product["product_type"]` | `"Display"`, `"ETB"`, `""` | Empty on 82/239 (34%) products — harmless, since the title itself always carries the type word ("Display", "ETB", "Coffret", …) even when `product_type` is blank. Do **not** add `tags` here (sparse and would duplicate/contradict the title, same reasoning as `sites/kairyu.py` gotcha 3b — though here tags are too sparse to even help, only 116/239 tagged). |

## Availability mapping
The site marks a pre-order with a literal `[PRECOMMANDE]` prefix in the product **title**
(verified: this is the *only* bracketed marker anywhere in the 239 titles — no
`[EPUISE]`/`[SOLDOUT]`/etc. exists), crossed with Shopify's `available` boolean (any
variant available ⇒ orderable). Only 2/239 products currently carry the marker, both with
`available: false`:

- `[PRECOMMANDE]` in title **and** `available: true` -> `Availability.PREORDER`
  (pre-order open — orderable now)
- `[PRECOMMANDE]` in title **and** `available: false` -> `Availability.COMING_SOON`
  (announced, not yet orderable) — **both current live pre-orders are in this state**
  (`[PRECOMMANDE] Display - Pokémon - Equilibre Parfait - ME3`, 195.00 €, and
  `[PRECOMMANDE] ETB - Coffret Dresseur d'Elite - Pokémon - Equilibre Parfait - ME3`,
  55.00 €)
- no `[PRECOMMANDE]` marker **and** `available: true` -> `Availability.IN_STOCK`
- no `[PRECOMMANDE]` marker **and** `available: false` -> `Availability.OUT_OF_STOCK`
  (141/239 products are `available: false` — the large majority of these are ordinary
  sold-out stock, not pre-orders; only the 2 `[PRECOMMANDE]`-marked ones are pending
  pre-orders)

**Orderability signal (state which field decides it):** Shopify variant `available`
(boolean; product-level = `any(v["available"] for v in variants)`). The `[PRECOMMANDE]`
title marker decides *which pair* of states applies (pre-order track vs. normal-stock
track); `available` decides *which state within that pair*.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Both live
> `[PRECOMMANDE]` products in the fixture have a real price (195.00 €, 55.00 €) **and**
> `available: false` — exactly the trap this project's methodology warns about. A real
> price is present the moment the listing goes up, well before the item is orderable; only
> the flip to `available: true` (while the `[PRECOMMANDE]` marker is still present, or is
> removed — untested, no historical example of a graduation available) means the pre-order
> opened, and only that transition should fire `PREORDER_OPEN` (see `scraper/diff.py`). Do
> **not** classify a `[PRECOMMANDE]`-marked, `available: false` product as `PREORDER` just
> because it has a price.

## Implementation notes / gotchas
1. **3 Pokémon products have no "pokemon"/"pokémon" (or any game word) in the title, and
   empty `tags` — they will NOT be tracked by central `config.KEYWORDS`/`GAME_KEYWORDS` as
   currently written**, since both name-based filters require the literal word in
   name+category:
   - `"Mini Tins EB12.5 Zenith Suprême - Epée et Bouclier - Français - Scellé"`
   - `"Coffret Dresseur d'Elite EV4 Faille Paradoxe - Rugit-Lune - Scellé - Français"`
   - `"Display SV8 Super Electric Breaker - Scellé - Japonais"`
   All three are genuine set-coded Pokémon sealed product (Mini Tin, ETB, Display) with
   `product_type: ""` and `tags: []` — no field on the product carries the word "Pokémon".
   This is a small, known gap (3/239, ~1.3%) — flag it to the owner rather than silently
   fixing it site-side; `ADDING_A_SITE.md` says a scraper must yield everything it finds
   and let central filtering decide, so there is no clean per-site fix without hand-coding
   a set-code allowlist (fragile, and out of scope for `fetch()`). Acceptable to ship
   as-is; note it for a future `config.KEYWORDS` refinement if the owner wants full
   coverage (e.g. matching known set-code prefixes).
   > **Update 2026-10-03 (coverage audit): fixed site-side.** The gap had grown to 5 (two
   > JP boosters, "Booster - SV9a - Heat Wave Arena" and "Booster - SV8 - Super Electric
   > Breaker", in stock). The plugin now prepends "Pokémon" to `category` when a title
   > names no game but carries a Pokémon set code (`SV8`, `EV4`, `EB12.5`) or product
   > line ("Coffret Dresseur", "Epée et Bouclier"), and no One Piece code. It also drops
   > graded singles and accessories (`classify.extract_product_type` → `single` /
   > `accessory`: "Cartes - Pokémon - … - PSA 10", "Protection acrylique … pour ETB",
   > two binders). Live: tracked 247 → 249 (+5 −3), requests unchanged.
2. **The `release` regex text is not live state — it can be stale/already-passed.** E.g.
   `"Display - Pokémon - Chaos Ascendants - ME04 - Scellé - Français"` is fully in-stock
   (`available: true`, no `[PRECOMMANDE]` marker) yet its `body_html` still reads
   `"EXPEDITION A PARTIR DU 25 MAI 2026"` (today, per the fixture, is well past that date).
   This is leftover marketing copy from when the item first went up, not a live signal —
   treat `release` as informational only (matches `Product.release`'s "raw text as shown"
   contract), never as an availability signal. Availability comes **only** from the
   `[PRECOMMANDE]` title marker + `available`, per the mapping above.
3. **Multi-variant products are rare here (2/239) but still check `available` across all
   variants, not just `variants[0]`.** E.g. `"Blister plastique - Pokémon - Ultra Prisme -
   SL5 - Scellé - Français"` has 4 illustration variants, 3 `available: true` and 1
   `available: false` (`Solgaleo`) — using `variants[0]` alone would be correct here by
   luck (index 0 happens to be available) but `any(v["available"] for v in variants)` is
   the safe pattern regardless (mirrors `sites/kairyu.py` gotcha 2). Both multi-variant
   products have identical prices across variants, so `variants[0]["price"]` (what
   `parse_common_fields` already returns) is fine for `price`.
4. **`vendor` is always `"LECTOR"`** (the shop's own name) — completely useless for game
   detection, unlike some Shopify sites where `vendor` carries the TCG brand (contrast with
   `sites/kairyu.py`, where `vendor` is `"Pokémon"`/`"Naruto Kayou"`/`"Lorcana"`). Game
   detection here relies entirely on the title text via central `GAME_KEYWORDS` (see gotcha
   1 for the one known gap).
5. **`images[*].src` are `.svg` URLs**, not the usual `.jpg`/`.png`/`.webp` seen on other
   Shopify stores — this is how the store hosts its product photography (verified across
   every sampled product, not a one-off). Not an error; `image_url` should just pass the
   URL through as-is.
6. **Impersonate/TLS.** Per-project policy (`ADDING_A_SITE.md`, enforced by
   `tests/test_throttle_groups.py`), every Shopify site sets both
   `throttle_group = "shopify"` and `impersonate = "chrome"` — do both regardless of the
   429-vs-200 curl/requests split observed during recon (see the robots.txt/rate-limit
   note above); this is not optional per-site tuning here.
7. **Currency is EUR** (confirmed via the `cart_currency=EUR` cookie and `content-language:
   fr-FR` response header) — prices are raw numeric strings with no symbol
   (`"195.00"`), format as `f"{price} €"` like every other French-retailer Shopify site
   here.
8. **No language_hint needed.** This is a mixed French/import store like most others in
   this project (not a whole-catalogue import store like Jap'On Demande): French products
   are listed untagged, imports explicitly say "Japonais"/"Chinois"/"Anglais" in the title.
   Central `filters.is_french_product`'s name-based heuristic applies correctly without an
   override.

## Suggested skeleton
```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

_RELEASE_RE = re.compile(
    r"exp[ée]di(?:tion|[ée]es?)[^<]{0,40}?partir du\s*:?\s*([^<.\n]+)", re.I
)


@register
class LectorShop(BaseScraper):
    name = "lectorshop"
    base_url = "https://lectorshop.com"
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # handle=None reads the store-wide root /products.json — the whole
        # published catalogue (239 products) fits on page 1 today; see
        # specs/lectorshop.md "Request budget".
        for p in iter_collection_products(self, None):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(bool(v.get("available")) for v in variants)

        is_preco = "[PRECOMMANDE]" in common.title.upper()
        if is_preco:
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        m = _RELEASE_RE.search(common.body_html)
        release = m.group(1).strip() if m else None

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=common.price,
            release=release,
            availability=availability,
            image_url=common.image_url,
            category=common.category,  # product_type; empty on ~34%, harmless
        )
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lectorshop" to SITES in config.py
- [ ] Write sites/lectorshop.py per field mapping above
- [ ] Add tests/test_lectorshop.py asserting parse of fixtures/lectorshop.json
- [ ] Verify: `.venv/bin/python run.py --site lectorshop --dry-run`
- [ ] Confirm pre-order states are split: `[PRECOMMANDE]` title marker + no variant
      available -> COMING_SOON, `[PRECOMMANDE]` title marker + any variant available ->
      PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (1 request today —
      root `/products.json?limit=250` page 1 only, page 2 verified empty; the shared
      `iter_collection_products` helper will automatically add a 2nd request only once the
      catalogue exceeds 250 published products)
- [ ] Set both `throttle_group = "shopify"` and `impersonate = "chrome"` (CI-enforced by
      `tests/test_throttle_groups.py`)
- [ ] Flag the 3-product game-detection gap (gotcha 1) to the owner — acceptable to ship
      without a fix, but worth a decision on whether `config.KEYWORDS` should special-case
      known set-code prefixes later

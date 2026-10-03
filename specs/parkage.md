# Site spec: parkage

> **2026-10-03 — the "offset=0 is enough" budget below was wrong.** A pre-order
> scraper also has to see restocks and price moves on products already released,
> and the top 100 hid most of the catalogue: the audit found 111 orderable
> sealed products never tracked (ME03 display FR, ME02.5 ETB FR…), plus ~107
> products frozen in state after sliding out of the window. The scraper now
> walks `offset` at `limit=100` until a short page (`MAX_PAGES = 10`), with
> **`type=sealed`**, which the API honours server-side (verified live: One
> Piece `offset=100` answers 22 sealed instead of 22 sealed + 78 `unite`
> singles). Measured 2026-10-03: Pokémon 512 sealed (6 pages), One Piece 122
> (2 pages) — **8 requests/run** (was 2), all to `back.parkage.com`. The
> default sort is in fact newest-*created* first (`created_date`), not
> `preorder_date`.

- **Base URL:** https://www.parkage.com/fr
- **Listing URL(s):** JSON API — see below. (`/fr/pokemon` and `/fr/boosters-pokemon` etc.
  are HTML pages but are client-side rendered category hubs with no products in the raw
  HTML; the API is the real source.)
- **Rendering:** JSON API (Next.js/React front-end over a headless CMS/backend; the
  storefront calls `back.parkage.com` client-side). No headless browser needed — the API
  is public and unauthenticated.
- **robots.txt / rate limits:** `https://www.parkage.com/robots.txt` and `/sitemap.xml`
  both 307-redirect to `/fr/robots.txt` / `/fr/sitemap.xml`, which 404 — the site has no
  robots.txt at all (no crawl restrictions declared). No documented rate limit; be polite
  (this plan is 2 requests/run, well within normal browsing rate).
- **Games covered & how distinguished:** the API is filtered by `category_id`
  (`4` = Pokémon, `9883` = One Piece Card Game — see "How these ids were found" below).
  Set `game_hint` per listing since each request is already scoped to one game.

## How the API was found

The storefront (`www.parkage.com`) is a Next.js app whose HTML shell contains no product
data — everything is fetched client-side from `https://back.parkage.com` (a Strapi-style
backend, confirmed by its `{"data":null,"error":{"status":404,...}}` 404 shape). The
product-search endpoint and its query-building logic were found by downloading the
site's own JS chunks (`/_next/static/chunks/428-e973a7c8ca77e981.js`) and grepping for
`back.parkage.com`, `/api/parkage/search`, etc. Two helper endpoints matter:

- `GET https://back.parkage.com/api/parkage/permalink/params?name=<slug>&locale=fr` —
  resolves a category page's URL slug to its numeric `category_id`. Used once during
  recon to find `pokemon` → `category_id=4` and `one-piece-card-game` → `category_id=9883`
  (`taxonomies` → `{"name":"category_id","taxonomy_values":[4]}` /
  `[9883]`). **Not needed at runtime** — the ids are stable and hardcoded in the spec.
- `GET https://back.parkage.com/api/parkage/search/get?<query>` — the actual product
  search/listing endpoint. This is what the scraper calls.

## Pagination

`search/get` takes **`limit`** and **`offset`** (not the `page`/`products_per_page`
params visible in `/fr/recherche?...&page=1` URLs — those are UI-level params the
front-end itself converts to `limit`/`offset` before calling the backend; calling the
backend directly with `page=`/`products_per_page=` is silently ignored and always
returns the same first page).

- `limit` is capped server-side at **100** (tested 50/100/120/150/200/250 — everything
  above 100 silently falls back to the default of 20; 100 is the real cap).
- `offset` works normally (`offset=100` returns the next 100, etc.) if you ever need
  page 2, but see the Request budget below — a single `offset=0` page is enough for
  this use case.
- No `page`/`sort_by` params are needed for the recommended plan: with no `sort_by`,
  results come back **ordered by `preorder_date` descending** (verified: fixture's first
  page runs from `2026-09-30` down to `2026-04-08` for Pokémon, and down to `2024-02-27`
  for One Piece) — i.e. "most recently-dated / newest arrivals first", which is exactly
  the set that matters for pre-order/new-release tracking.

## Request budget

- **Listings to fetch per run:** 2 — one `search/get?category_id=4&...` call for Pokémon,
  one `search/get?category_id=9883&...` call for One Piece. No `preorder=`/`new_products=`
  filter is used: the **unfiltered, default-sorted** listing already interleaves
  currently-open pre-orders, not-yet-orderable pre-orders, and just-released items in one
  request, because the default sort is `preorder_date DESC`. A separate `preorder=1`
  listing was tested and considered but dropped (see "Redundant listings dropped").
- **Max page size used:** `limit=100` (the real server-side cap; see Pagination).
- **Estimated requests per run:** **2** (1 listing × 2 games, offset=0 only, no
  pagination needed — see justification below).
- **Redundant listings dropped:**
  - A `preorder=<timestamp>` filtered listing (mimicking the front-end's own "open
    pre-orders now" query — the front-end sends the *current* datetime as the `preorder`
    param, not `1`; sending `preorder=1` returns unfiltered results due to the
    truthiness check `e.preorder[0]` — see `n.preorder=e.preorder&&e.preorder[0]?
    <nowTimestamp>:""` in the JS) was tested and does return a tighter, purely-open-preorder
    list. It was **not** added as a second per-game request because everything it returns
    is already inside the unfiltered top-100 (same items, same `isPreorder`/`canSelling`
    fields) — it would only earn its request if the open-preorder tail fell past position
    100 in the unfiltered listing, which was not observed (Pokémon: 1 open preorder in the
    unfiltered top-100; One Piece: 15, both comfortably inside the first page).
  - A `new_products=1` listing was tried and returned 0 results at recon time (either an
    unstable/misfiring filter or the site currently has none flagged "new" — either way it
    adds nothing the default-sorted listing doesn't already surface, since "new" items by
    definition have a recent `preorder_date`/`created_date` and sort to the top anyway).
  - Extra `offset=100/200/...` pages were tested (present, real data, not an artifact) but
    dropped: at `limit=100`, the unfiltered top page already reaches back 3+ months
    (Pokémon) to 2+ years (One Piece) of `preorder_date`, which is far more history than a
    5-minute-cadence pre-order scraper needs — new/opening items will appear in the top
    100 long before a human could miss them. If the catalogue's pace ever pushes real
    pre-order-relevant items past position 100, add one more `offset=100` request per
    game (raising the total to 4/run) — but recon found no evidence this is currently
    needed.
- **Dedup note:** not applicable — both listing URLs are static and hardcoded
  (`category_id=4` / `category_id=9883`), nothing is dynamically discovered from a nav
  page, so there is no duplicate-URL risk to guard against.

## Product container

Not HTML — the "container" is one element of the JSON array at `data.list[]` in the
`search/get` response. 100 products per fixture page (both `fixtures/parkage_pokemon.json`
and `fixtures/parkage_one_piece.json` were saved with `limit=100&offset=0`).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(item["id"])` | `"1135271"` | Numeric backend id; stable & unique site-wide. |
| name          | `item["name"]`  | `"Ultra Pro - Portfolio 9 cases Pokémon - ME05/PBL : Méga-Évolution 05 - Nuit Noire"` | Already localized (fr) — prefer this over `name_fr`/`name_en`. |
| url           | `f"{base_url}/{id}-{slugify(name)}"` | `https://www.parkage.com/fr/1135271-ultra-pro-portfolio-9-cases-pok-mon-me05-pbl-m-ga-volution-05-nuit-noire` | **Verified the slug is cosmetic**: `GET /fr/1131855-x` (garbage slug) still 200s and renders the correct product — the site resolves by the leading numeric id only. Any reasonable slugify (lowercase, non-alnum → `-`) is fine; even `f"{base_url}/{id}-x"` would work if slugify is skipped, but a real slug is nicer for logs/Discord links. |
| price         | `f"{item['price']:.2f} €"` if `item.get("price")` else `None` | `"12.00 €"` | `price` is a plain float (e.g. `12`, `39.9`). `0` (or missing) means no real price yet — treat `price in (None, 0)` as "no price" → `None`, matching the not-yet-orderable examples seen (`price: 0` on `canSelling: False` items). |
| release       | `item["preorder_date"]` (raw string) | `"2026-09-30 00:00:00"` | Format `YYYY-MM-DD HH:MM:SS`. Despite the name, this field is populated on **every** product (not just true pre-orders) — treat it as "release/arrival date shown", not proof of pre-order status; use `isPreorder`/`canSelling` for that (see below). |
| availability  | derived from `isPreorder` + `canSelling` + `isStock`/`stock` | `PREORDER` | See mapping below. |
| image_url     | `f"https://embedded.parkage.com/files/img/{item['image_url_1']}"` | `https://embedded.parkage.com/files/img/products/pokemon/mega-evolution/cri/up16922.png` | `image_url_1` is a relative path with **no leading slash**; the image host (`embedded.parkage.com`) is a separate subdomain from both `www.` and `back.` — found by grepping a rendered product-detail page's `<img>` src, not guessable from the API payload alone. Guard for empty string. |
| category      | `item.get("type")` | `"sealed"` | Coarse only (`"sealed"` was the only value seen for both games in the fixtures — likely also `"single"`/`"accessory"` elsewhere). The listing's `taxonomies` field (which would give a proper category label) is `None` on `search/get` results — it's only populated by the `permalink/params` lookup endpoint, which isn't part of the per-run request budget. Fine to leave coarse; game is already known from which listing was fetched (`game_hint`). |

## Availability mapping

Backend flags, straight from the payload (no HTML wording to map):

- `isPreorder == True and canSelling == False` → `Availability.COMING_SOON`
  (announced, not yet orderable — e.g. `"One Piece Card Game Box - IB-08 : Illustration
  Box Vol.8"`, `price: 39.9`, `canSelling: False`, `isStock: False`, `stock: -10`. Note a
  real price does **not** imply orderability here — see the warning below.)
- `isPreorder == True and canSelling == True` → `Availability.PREORDER`
  (open, orderable now — e.g. `"Deck pour débutant One Piece Card Game - ST-36"`,
  `price: 19`, `canSelling: True`, `isStock: True`, `stock: -5`.)
- `isPreorder == False and isStock == True and canSelling == True` → `Availability.IN_STOCK`
  (e.g. `"Coffret Pokémon Bundle Booster - ME05/PBL"`, `price: 39.9`, `stock: 131`.)
- `isPreorder == False and canSelling == False` (regardless of `isStock`) →
  `Availability.OUT_OF_STOCK` (e.g. `"Carton des 6 figurines Pokémon Re-Ment - Romantic
  Collection"`, `price: 95`, `canSelling: False`, `isStock: False`, `stock: 0`.)
- Anything not matching the above (defensive fallback) → `Availability.UNKNOWN`.

**Orderability signal (state which field decides it):** `canSelling` (boolean). This is
the exact flag the front-end itself uses to show/hide the "add to cart" button — it is
`False` on both not-yet-open pre-orders and OOS releases, and `True` exactly when the
item can be bought right now (with or without a live pre-order flag).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Two live
> examples proved this matters here: `"One Piece Card Game Box - IB-08"` (`isPreorder:
> True`, **`canSelling: False`**, `price: 39.9`) has a real, non-zero price yet is **not**
> orderable — it must map to `COMING_SOON`, not `PREORDER`, even though it has a price.
> Only when `canSelling` flips to `True` does it become `PREORDER`, and that
> `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`.

## Implementation notes / gotchas

- **Not HTML** — `self.get(url)` returns JSON text; `json.loads(self.get(url))` (or
  `self.get(url)` + `response.json()` if `self.get` returns a `requests.Response` — check
  `scraper/base.py` for the exact helper signature) rather than `self.soup(html)`.
- **`price=0` means "no price yet", not "free".** Every `COMING_SOON` example seen either
  has `price: 0` or a real leftover price from a previous listing state — don't trust
  `price` alone for availability, always use `canSelling`/`isPreorder` (see mapping above).
- **`image_url_1` has no leading slash** and lives on a *third* subdomain
  (`embedded.parkage.com`), separate from the API host (`back.parkage.com`) and the
  storefront (`www.parkage.com`). `self.absolute()` won't help here since it's not
  relative to `base_url` — build the URL by hand with the `embedded.parkage.com` prefix.
- **Product URL slugs are cosmetic** — the site resolves by the leading numeric id
  regardless of what follows the dash. Don't over-engineer slugify (accents, apostrophes,
  etc. can be crudely stripped); it only affects link readability, never correctness.
- **`preorder_date` is not a proof of "is a pre-order"** — it's populated on already-
  released items too (used generically as a sort/"recently arrived" key). Use it only as
  the `release` display field, never to derive `availability`.
- **The backend's own `page=`/`products_per_page=` query params (as seen in `/fr/
  recherche?...&page=1` URLs) are decorative** — they're consumed by the *front-end*,
  which converts them into `limit=`/`offset=` before calling `back.parkage.com`. Calling
  `search/get` with `page=`/`products_per_page=` directly is silently ignored (always
  returns the same first 20). Use `limit=100&offset=0` instead — see Pagination.
- **No stable HTML fixture was saved** because the site is JSON-API-driven; the two
  fixtures are the raw JSON responses (`fixtures/parkage_pokemon.json`,
  `fixtures/parkage_one_piece.json`), each `search/get?category_id=<id>&limit=100&offset=0`
  with no other params (the exact request the scraper should make).
- **Category ids are hardcoded, not re-discovered per run**: `4` (Pokémon), `9883` (One
  Piece). They were resolved once via `permalink/params` during recon (see "How the API
  was found") — no need to call that endpoint at runtime, which would add 2 more
  requests/run for no benefit (these ids are structural, not going to change).

## Suggested skeleton

```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    return _SLUG_RE.sub("-", name.lower()).strip("-")


@register
class Parkage(BaseScraper):
    name = "parkage"
    base_url = "https://www.parkage.com"

    _API = "https://back.parkage.com/api/parkage/search/get"
    _IMG_BASE = "https://embedded.parkage.com/files/img/"

    # (category_id, Game) — one request per game per run.
    _LISTINGS = [
        (4, Game.POKEMON),
        (9883, Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for category_id, game in self._LISTINGS:
            url = f"{self._API}?category_id={category_id}&limit=100&offset=0"
            data = json.loads(self.get(url))
            for item in data.get("data", {}).get("list", []):
                product = self._parse_item(item, game)
                if product is not None:
                    yield product

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        item_id = item.get("id")
        name = item.get("name")
        if not item_id or not name:
            return None

        price_val = item.get("price") or 0
        price = f"{price_val:.2f} €" if price_val else None

        is_preorder = bool(item.get("isPreorder"))
        can_sell = bool(item.get("canSelling"))
        is_stock = bool(item.get("isStock"))
        if is_preorder and can_sell:
            availability = Availability.PREORDER
        elif is_preorder and not can_sell:
            availability = Availability.COMING_SOON
        elif not is_preorder and is_stock and can_sell:
            availability = Availability.IN_STOCK
        elif not is_preorder and not can_sell:
            availability = Availability.OUT_OF_STOCK
        else:
            availability = Availability.UNKNOWN

        image_path = item.get("image_url_1") or ""
        image_url = f"{self._IMG_BASE}{image_path}" if image_path else None

        return Product(
            id=str(item_id),
            name=name,
            url=f"{self.base_url}/fr/{item_id}-{_slugify(name)}",
            game=game,
            category=item.get("type") or "",
            price=price,
            release=item.get("preorder_date") or None,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "parkage" to SITES in config.py
- [ ] Write sites/parkage.py per field mapping above
- [ ] Add tests/test_parkage.py asserting parse of `fixtures/parkage_pokemon.json` and
      `fixtures/parkage_one_piece.json` (both are `search/get` JSON responses, not HTML —
      load with `json.loads(FIXTURE.read_text())`)
- [ ] Verify: `.venv/bin/python run.py --site parkage --dry-run`
- [ ] Confirm pre-order states are split: `isPreorder and not canSelling` -> COMING_SOON,
      `isPreorder and canSelling` -> PREORDER (so the COMING_SOON -> PREORDER flip fires
      PREORDER_OPEN) — verified against the `IB-08`/`ST-36` (COMING_SOON) vs `ST-31..36`
      deck (PREORDER) examples in `fixtures/parkage_one_piece.json`.
- [ ] Confirm the per-run request count matches the Request budget: exactly 2 requests
      (`category_id=4` and `category_id=9883`, each `limit=100&offset=0`), no
      `page=`/`products_per_page=` params (they're no-ops against the backend directly),
      no extra `preorder=`/`new_products=` calls, no discovered/dynamic URLs to dedupe.

# Site spec: thal_tcg

- **Base URL:** https://thal-tcg.com
- **Listing URL(s):** none in the HTML sense — see "Rendering" below. The two data
  sources to fetch are:
  - `https://tfrvcwruyducxzbxlabx.supabase.co/rest/v1/products?select=*&visible=eq.true&order=created_at.desc&limit=1000`
    (the "Précommandes" catalogue — pre-orders, all games, all lifecycle stages)
  - `https://tfrvcwruyducxzbxlabx.supabase.co/rest/v1/shop_products?select=*&visible=eq.true&is_draft=eq.false&order=created_at.desc&limit=1000`
    (the "Produits" catalogue — in-stock/immediate-buy items, TCG + accessories)
- **Rendering:** JSON API (Supabase PostgREST) — **not Shopify, not WooCommerce**.
  The site is a custom React SPA (Vite + TanStack Start/Router) whose HTML shell is
  server-rendered for SEO (title/meta/JSON-LD only), but the product grid itself is
  populated **client-side** by the browser calling Supabase's REST API directly with
  a public "publishable" (anon) API key baked into the JS bundle. A plain `curl`/
  `requests` fetch of `/products` or `/shop/tcg` returns valid HTML but the product
  grid is empty ("Toutes (0)", "Aucun résultat ne correspond à votre recherche.") —
  this is *not* a block, it is simply that the listing query only runs after
  hydration. Confirmed evidence:
  - Raw HTML of `https://thal-tcg.com/products` (saved, see below) shows literally
    `(0)` and "Aucun résultat" — no products in the initial HTML.
  - The bundled JS (`https://thal-tcg.com/assets/index-ptE46pRC.js`) contains a
    literal Supabase project URL and publishable key:
    `https://tfrvcwruyducxzbxlabx.supabase.co` /
    `sb_publishable_ieBJ7AOGZyBJFx9k9E3JNg_0lYXpcro` (this is the client-safe anon
    key the site itself ships to every visitor's browser — not a secret, and not
    bypassing any auth).
  - The listing chunk (`https://thal-tcg.com/assets/products.index-M-RB7VlE.js`)
    contains the literal query the site runs:
    `b.from("products").select("*").eq("visible",!0).order("created_at",{ascending:!1})`
  - The shop chunk (`shop.tcg-DRqyWUBp.js`) contains:
    `from("shop_products").select("*").eq("visible",!0).eq("is_draft",!1).eq("domain","TCG").order("created_at",{ascending:!1})`
    (the `domain` filter is dropped in the request plan below — see "Request budget")
  - Hitting those two REST endpoints directly with `curl` + the `apikey` header
    returns full JSON: 68 rows from `products`, 16 rows from `shop_products`
    (verified live, 2026-09-12).
  - Individual product detail pages (e.g. `/products/op18-en-display`,
    fetched raw) **do** render fully server-side (name, price, description, badges,
    "Restants"/"Max par personne" stats, FAQ) — only the *listing* is client-fetched.
    This confirms the listing emptiness is a hydration artifact, not a genuine "no
    products" state.
- **robots.txt / rate limits:** `thal-tcg.com/robots.txt` allows `User-agent: *` /
  `Allow: /` (Cloudflare's managed block only targets named AI crawlers — Amazonbot,
  GPTBot, ClaudeBot, etc. — not a generic `requests` client) and disallows only
  `/admin`, `/account`, `/checkout*`, `/auth`, `/reset-password`,
  `/collection/share`, `/order-closed` — none of which we touch. We never fetch HTML
  from `thal-tcg.com` at all in the request plan below; both requests go to
  `tfrvcwruyducxzbxlabx.supabase.co`, the site's own public data API, using the
  exact same anon key and endpoint shape the site's own frontend uses for every
  visitor. No robots.txt was checked on `supabase.co` — irrelevant, since this is a
  documented per-project REST API meant for exactly this kind of client-side
  consumption, not a scrape workaround.
- **Games covered & how distinguished:** One Piece TCG, Pokémon TCG, Dragon Ball TCG,
  Yu-Gi-Oh TCG all appear in the live data (`category` field, e.g. `"One Piece TCG"`,
  `"Pokemon TCG"`). Only One Piece / Pokémon are targets; the other two are yielded
  too (per the "never re-implement `is_target`" rule) and will be dropped centrily by
  `config.KEYWORDS`/`GAME_KEYWORDS`, since `category` and `name` never mention
  "pokemon"/"one piece" for them. Measured 2026-09-12: `products` table — One Piece
  62, Dragon Ball 4, Pokémon 1, Yu-Gi-Oh 1; `shop_products` table — One Piece 14,
  Pokémon 2.

## Pagination
No pagination needed. PostgREST returns the *entire* matching result set in one
response (subject to the project's `db-max-rows` cap, which Supabase defaults to well
above what this shop has). Verified live via `Prefer: count=exact` — response header
`content-range: 0-67/68` on the `products` query: **68 of 68**, nothing truncated, no
`Range`/pagination required. Add `&limit=1000` explicitly as a self-documenting
ceiling (current tables: 68 + 16 rows) and, as a cheap defensive guard, log a warning
if a response ever comes back with exactly 1000 rows (a sign the true count may
exceed the cap and pagination would then be needed — not expected to trigger for a
long time given current catalogue size).

## Request budget
- **Listings to fetch per run:** exactly 2 — the `products` table (all pre-orders,
  every lifecycle stage) and the `shop_products` table (all in-stock/buy-now items).
  Both already cover every game in one shot; there is no per-game or per-category
  variant to add on top.
- **Max page size used:** N/A — no pagination; `limit=1000` is a ceiling, not a page
  size, and both tables return their full contents in a single response (68 and 16
  rows respectively as of 2026-09-12, i.e. nowhere near the ceiling).
- **Estimated requests per run: 2.** One GET to `/rest/v1/products`, one GET to
  `/rest/v1/shop_products`. This is a JSON API even leaner than the Shopify baseline
  CLAUDE.md cites (~4 req/run) — there is no per-collection split to reassemble, no
  page walking, and both games ride the same two requests.
- **Redundant listings dropped:** The site's own frontend also queries
  `shop_products` **twice more**, filtered by `domain=eq.TCG` and `domain=eq.accessory`
  separately (for the two category tiles on `/shop`), plus a `select=id,{count:exact,
  head:true}` count-only variant for each, plus a `select=image_url&limit=4` preview
  variant for each. All of that is UI chrome for the category-tile page and is
  strictly a subset of `select=*` over the whole `shop_products` table with no
  `domain` filter — so this plan drops the `domain` filter entirely and reads the
  *whole* table in one request instead of two-or-more per-domain requests. Nothing
  is lost: `is_target`/game detection still runs centrally on `category`/`name`, so
  `accessory`-domain rows (sleeves, playmats) are yielded and simply won't match
  Pokémon/One Piece keywords, exactly like any other non-target product on any
  other site.
- **Dedup note:** N/A — nothing is discovered dynamically; both endpoints are fixed,
  hardcoded URLs. No per-page or per-collection URL list to dedupe.

## Product container
Not HTML — each JSON array element **is** one product. `products` returned 68
elements, `shop_products` returned 16, both confirmed via
`json.load(...)` on the saved fixtures (`len(data)` == 68 / 16).

## Field mapping

### `products` table (pre-orders — `fixtures/thal_tcg_products.json`)

| Product field | Source field | Sample value | Notes |
|---------------|-------------|--------------|-------|
| id            | `id` (UUID) | `"0b5f1d75-e077-48c4-9b73-93183b9d5c85"` | Prefix e.g. `f"po-{row['id']}"` to keep the two tables' ids visibly distinct in state/history even though a real UUID collision between tables is not realistically possible (see "Replatform id collision" precedent — cheap insurance, not because a collision was observed). |
| name          | `name` | `"OP18 EN — Display"` | |
| url           | `f"{base_url}/products/{row['slug']}"` | `https://thal-tcg.com/products/op18-en-display` | Already absolute — `slug` needs no escaping seen so far. |
| price         | `price_cents` (int, minor units, **no currency field** — site is EUR-only, "€" used throughout the UI) | `170000` → `"170,00 €"` | Format as `f"{cents//100},{cents%100:02d} €"`. `None`/`0` → no price (rare/unseen but guard it). `old_price_cents` also exists (usually `null`) — not needed for `Product.price`, could inform a "was X" note later if ever wanted. |
| release       | `release_date` (ISO `YYYY-MM-DD`, nullable) | `"2026-11-20"` | Raw ISO string, pass through as-is. Can lag/mismatch the prose in `description` (one row had `release_date: "2025-11-07"` while its `description` said "Fin septembre 2026" — a shop-entered-data inconsistency, not a parsing bug; pass through what the field says). |
| availability  | derived from `state` (see mapping below) | `PREORDER` | |
| image_url     | `image_url` | `https://pub-4cd29c2e92444759babb1d3624b36377.r2.dev/images/…` | Already absolute (R2/Cloudflare CDN). |
| category      | `category` | `"One Piece TCG"` | Game only, no product type (see "Suggested skeleton" note on `category`). |

### `shop_products` table (in-stock — `fixtures/thal_tcg_shop_products.json`)

| Product field | Source field | Sample value | Notes |
|---------------|-------------|--------------|-------|
| id            | `id` (UUID), prefixed | `f"sp-{row['id']}"` | Same rationale as above. |
| name          | `name` | `"Ichiban Kuji Monkey.D.Luffy OP13-001 Promo Japonaise Scellée"` | |
| url           | `f"{base_url}/shop/{row['slug']}"` | `https://thal-tcg.com/shop/ichiban-kuji-monkey-d-luffy-op13-001-promo-japonaise-scellee` | |
| price         | `price_cents` | `2900` → `"29,00 €"` | Same formatting as above. |
| release       | — | `None` | This table has no release-date field — it's the in-stock catalogue, already released. |
| availability  | derived from `stock_total` (see below) | `IN_STOCK` | No `state` field on this table at all. |
| image_url     | `image_url` | (absolute R2 URL) | |
| category      | `category` | `"One Piece TCG"` / `"Pokemon TCG"` | `domain` field (`"TCG"` / `"accessory"`) is a separate axis, not needed for `Product.category`; leaving `category` as-is is enough for game detection and matches the pattern above. |

## Availability mapping

### `products` (pre-orders) — from `state`

- `"reservation_open"` → `Availability.PREORDER` — **inferred, not empirically
  observed live** (0 of 68 live rows are in this state as of 2026-09-12; every other
  state was observed). Per the site's own FAQ text (shipped in the page HTML):
  *"Une fois la précommande ouverte, vous réservez votre stock sans paiement
  immédiat."* — a reservation is something the customer can do **right now**
  (no payment yet, but a real, actionable commitment), which is the ORDERABLE side of
  the framework's split, not "announced but not orderable."
- `"payment_open"` → `Availability.PREORDER` — **empirically observed** (50 of 68 live
  rows). Confirmed orderable from the detail page for
  `https://thal-tcg.com/products/op18-en-display` (state `payment_open`, live
  2026-09-12): price `170,00 €`, `"Restants: 36"`, `"Max / personne: 3"`, an active
  (non-`disabled`) quantity selector and a `"Précommander maintenant"` submit button.
  The page also carries a `bg-info` badge reading `"Paiement ouvert"` — the state name
  shown verbatim to shoppers. A **separate**, unrelated red "Clôturé" badge also
  appears below it — traced to `ReservationTimer-BvTsgJR3.js`: it renders a
  **countdown to a `reservation_deadline` field** (`null` on this row) and falls back
  to the static text `"Clôturé"` once that deadline (if any) has passed, **independent
  of `state`**. Do **not** read that badge/text as an availability signal — it means
  "the original reservation window's deadline has elapsed," not "this product is
  closed." `state` is the only field to key off.
- `"closed"` → `Availability.OUT_OF_STOCK` — round closed to new orders. Observed rows
  in this state routinely carry `stock_total: 0` or `null`.
- `"awaiting_reception"` / `"shipping"` / `"delivered"` → `Availability.OUT_OF_STOCK` —
  post-order fulfillment stages for orders already placed; no longer accepting new
  ones. All three observed with `stock_total` at `0`/`null` on every sampled row.

**Orderability signal:** the `state` column on the `products` row. `reservation_open`
and `payment_open` are the two ORDERABLE states (map to `PREORDER`); the other four are
UNORDERABLE (map to `OUT_OF_STOCK`). No genuinely "announced but not yet orderable"
(`COMING_SOON`) state was found in the enum or in live data — every `visible=true` row
is already in one of these six lifecycle stages, and a not-yet-open product is simply
kept `visible=false` (never returned by our query, i.e. invisible by construction, the
same shape as a Shopify product still in draft).

> ⚠️ Per the project-wide guardrail: `reservation_open`/`payment_open` are genuinely
> orderable-now states (verified above), so both map to `PREORDER`, not `COMING_SOON`.
> The transition that should fire `PREORDER_OPEN` here is a **new row appearing** with
> `state` already `reservation_open`/`payment_open` (first time seen) — not a
> within-state transition, since there is no observed "pending" state before it.

### `shop_products` (in-stock) — from `stock_total`

- `stock_total > 0` (or `null`) → `Availability.IN_STOCK`.
- `stock_total <= 0` → `Availability.OUT_OF_STOCK`.

No `state` field exists on this table — it is a plain "in stock, buy now" catalogue.
**Caveat, flagged rather than asserted:** all 16 live rows currently have
`stock_total >= 1` (min observed: 1), so there is no live evidence either way for what
happens when an item sells out — it may get `stock_total` driven to 0 while staying
`visible=true` (in which case the rule above catches it directly), or it may be
flipped to `visible=false`/removed from the listing instead (in which case it simply
stops appearing, and the runner's default "state merge carries, doesn't prune"
behaviour is exactly the safe fallback — the last known snapshot is kept rather than
lost). Given this ambiguity, **do not** set `absence_means_unavailable` without
further live evidence — the safe default (`False`) costs nothing here since the
`stock_total` check already covers the case we could confirm.

## Implementation notes / gotchas

- **This site is neither Shopify nor WooCommerce.** Do not reach for
  `scraper/shopify.py` or `scraper/woocommerce.py` — this is a raw Supabase
  PostgREST backend with its own two flat tables. Write plain `self.get_json(url)`
  calls; there is no shared per-platform helper for this shape yet.
- **Fetch the Supabase host, not `thal-tcg.com`.** `base_url` should stay
  `https://thal-tcg.com` (for building product URLs via `self.absolute`/manual
  f-strings), but the two data requests target
  `https://tfrvcwruyducxzbxlabx.supabase.co/rest/v1/...` directly — a different
  host, so it gets its own independent per-host throttle clock for free
  (`scraper/http.py` keys throttling on the request URL's netloc). No
  `throttle_group`/`impersonate` needed — this is not Shopify and nothing indicated
  a TLS-fingerprint block (plain `requests` reached both the HTML and the REST API
  fine).
- **Required header:** `apikey: sb_publishable_ieBJ7AOGZyBJFx9k9E3JNg_0lYXpcro` on
  every request to the Supabase host. This is the exact same public, client-safe key
  the site ships to every visitor's browser (Row-Level-Security-gated, not a secret)
  — verified by reading it out of the site's own shipped JS bundle
  (`assets/index-ptE46pRC.js`). No `Authorization: Bearer` header is required for
  these two read-only, publicly-visible tables (tested live: `apikey` alone returns
  200 with full data).
- **This key can rotate.** If Supabase project keys are ever regenerated (unlikely,
  but it is a build-time constant baked into whatever JS bundle is currently
  deployed), the fetch will start failing with 401/403 — that is a legitimate
  site-changed failure to alarm on, not a bug in the scraper. No mitigation needed
  beyond normal alarm behaviour.
- **`is_test` field exists on both tables** (`false` on every live row seen) — could
  theoretically be used to exclude test fixtures the shop owner creates, but no live
  example of `is_test: true` was observed to confirm it actually appears in the
  `visible=true` result set. Worth an `if row.get("is_test"): continue` guard in the
  site file as cheap insurance even without direct evidence, since a stray test row
  slipping into a live catalogue would otherwise alert as a real product.
  the site's shipped JS is bundled once at build/deploy time, so it will be current for as
  long as the deployed frontend is unchanged.
- **`is_draft` on the `products` table is NOT a "hidden" flag — do not filter on
  it.** 8 of the 68 live rows carry `is_draft: true` (the "Promo Round One" batch,
  all `payment_open`). The storefront's pre-order listing query filters on
  `visible` only (`products.index-M-RB7VlE.js`), and a draft's detail page is live
  and orderable: `/products/franky-promo-round-1-st21-011` (draft) shows "Paiement
  ouvert", "Restants" and an active "Précommander maintenant", identical to its
  published sibling `/products/sanji-promo-round-1-op15-047` (verified 2026-09-12).
  The `shop_products` query keeps `is_draft=eq.false` because the site's own shop
  query does.
- **The `products` and `shop_products` tables are otherwise unrelated by id** —
  `products` rows carry a `transferred_to_shop_product_id` field (currently `null` on
  every sampled row) suggesting the shop owner can manually link a completed
  pre-order round to a follow-up `shop_products` listing for repeat/overflow sales.
  Both rows would legitimately coexist and are **not** duplicates of each other (a
  precommande's historical record vs. a fresh in-stock SKU) — do not attempt to merge
  or dedupe across the two tables; yield both, with their table-prefixed ids, and let
  the normal per-`(site, id)` dedup handle it.
- **Currency:** every price is EUR; there is no currency field on either table (unlike
  the WooCommerce Store API's `prices.currency_code`). Hardcode `€`.
- **Language:** not modeled as a field. Titles are almost entirely French (site is
  aimed at French collectors — `language_hint` on the scraper class is not
  appropriate since Japanese/English/Chinese import products are also listed, e.g.
  "OP18 EN — Display", "OP18 JP — Case", "One Piece Card Game Special Card Set Vol.2
  Chinois Simplifié" — leave `Product.language` unset and let the core's
  name-based inference run, exactly as on any multi-language import shop).

## Suggested skeleton

```python
from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

SUPABASE_URL = "https://tfrvcwruyducxzbxlabx.supabase.co"
SUPABASE_ANON_KEY = "sb_publishable_ieBJ7AOGZyBJFx9k9E3JNg_0lYXpcro"

PRODUCTS_URL = (
    f"{SUPABASE_URL}/rest/v1/products"
    "?select=*&visible=eq.true&order=created_at.desc&limit=1000"
)
SHOP_PRODUCTS_URL = (
    f"{SUPABASE_URL}/rest/v1/shop_products"
    "?select=*&visible=eq.true&is_draft=eq.false&order=created_at.desc&limit=1000"
)

# state -> orderable now?
_PREORDER_STATES = {"reservation_open", "payment_open"}
_CLOSED_STATES = {"closed", "awaiting_reception", "shipping", "delivered"}


@register
class ThalTcg(BaseScraper):
    name = "thal_tcg"
    base_url = "https://thal-tcg.com"

    def fetch(self) -> Iterable[Product]:
        yield from self._fetch_products()
        yield from self._fetch_shop_products()

    def _fetch_products(self) -> Iterable[Product]:
        rows = self.get_json(PRODUCTS_URL, headers={"apikey": SUPABASE_ANON_KEY})
        if len(rows) >= 1000:
            logger.warning("[%s] products hit the 1000-row cap; may be truncated", self.name)
        for row in rows:
            if row.get("is_test"):
                continue
            product_id = row.get("id")
            slug = row.get("slug")
            if not product_id or not slug:
                continue
            state = row.get("state")
            if state in _PREORDER_STATES:
                availability = Availability.PREORDER
            elif state in _CLOSED_STATES:
                availability = Availability.OUT_OF_STOCK
            else:
                availability = Availability.UNKNOWN
            yield Product(
                id=f"po-{product_id}",
                name=row.get("name") or "",
                url=f"{self.base_url}/products/{slug}",
                price=_format_price(row.get("price_cents")),
                release=row.get("release_date"),
                availability=availability,
                image_url=row.get("image_url"),
                category=row.get("category") or "",
            )

    def _fetch_shop_products(self) -> Iterable[Product]:
        rows = self.get_json(SHOP_PRODUCTS_URL, headers={"apikey": SUPABASE_ANON_KEY})
        if len(rows) >= 1000:
            logger.warning("[%s] shop_products hit the 1000-row cap; may be truncated", self.name)
        for row in rows:
            if row.get("is_test"):
                continue
            product_id = row.get("id")
            slug = row.get("slug")
            if not product_id or not slug:
                continue
            stock = row.get("stock_total")
            availability = (
                Availability.OUT_OF_STOCK
                if stock is not None and stock <= 0
                else Availability.IN_STOCK
            )
            yield Product(
                id=f"sp-{product_id}",
                name=row.get("name") or "",
                url=f"{self.base_url}/shop/{slug}",
                price=_format_price(row.get("price_cents")),
                availability=availability,
                image_url=row.get("image_url"),
                category=row.get("category") or "",
            )


def _format_price(cents: int | None) -> str | None:
    if not cents or cents <= 0:
        return None
    euros, remainder = divmod(cents, 100)
    return f"{euros},{remainder:02d} €"
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "thal_tcg" to SITES in config.py
- [ ] Write sites/thal_tcg.py per field mapping above (raw `self.get_json`, no
      Shopify/WooCommerce helper — this platform has neither)
- [ ] Add tests/test_thal_tcg.py asserting parse of `fixtures/thal_tcg_products.json`
      and `fixtures/thal_tcg_shop_products.json` (both are the actual JSON API
      responses, not HTML — load with `json.loads(Path(...).read_text())`)
- [ ] Verify: `.venv/bin/python run.py --site thal_tcg --dry-run`
- [ ] Confirm pre-order states are split correctly: `reservation_open` /
      `payment_open` → `PREORDER` (both are orderable-now per the FAQ text and the
      live `payment_open` example verified above); `closed` /
      `awaiting_reception` / `shipping` / `delivered` → `OUT_OF_STOCK`. No
      `COMING_SOON` state exists in the observed data — do not invent one.
- [ ] Confirm the per-run request count matches the Request budget: **2 requests**,
      one to `/rest/v1/products`, one to `/rest/v1/shop_products`, both unpaginated,
      both without a `domain`/category filter (that filter would only add redundant
      per-domain requests for no coverage gain).
- [ ] Double-check the `apikey` header is present on both requests (a request without
      it will 401, which must not be mistaken for "no products").

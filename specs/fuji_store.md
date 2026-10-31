# Site spec: fuji-store

- **Base URL:** https://fuji-store.fr (note: `www.fuji-store.fr` 301-redirects here — call
  the API on the bare `fuji-store.fr` host to avoid the extra hop)
- **Listing URL(s):** JSON API — see below. No HTML listing is needed.
  - Pokémon: `https://fuji-store.fr/?rest_route=/wc/store/v1/products&category=16&orderby=id&order=asc&per_page=100&page=N`
  - One Piece: `https://fuji-store.fr/?rest_route=/wc/store/v1/products&category=27&orderby=id&order=asc&per_page=100&page=N`
  - **Since 2026-10-31 `rest_route`, not `/wp-json/wc/store/...`:** after the 2026-09
    outage the host answers that path (every `/wp-json/` URL further down) a bare
    9-byte Apache 403, while `/wp-json/` itself and `rest_route` work, and
    responses are `max-age=0`. Runs on a 25–35 min `SITE_MIN_INTERVAL` band, because
    this shared host may have added that rule over our former ~2,600 requests/day.
    The category pages also answer again, so HTML is the fallback if this door shuts.
- **Rendering:** JSON API — WooCommerce **Store API** (`wp-json/wc/store/v1`), the
  official public REST layer WooCommerce ships with every install. Public,
  unauthenticated, no headless browser needed.
- **robots.txt / rate limits:** `https://fuji-store.fr/robots.txt` disallows only
  `/wp-admin/`, WooCommerce log/upload paths, and `?add-to-cart=` URLs — none of that
  applies to the Store API reads used here. No documented rate limit; be polite (this
  plan is 9 requests/run against the site's own host).
- **Games covered & how distinguished:** WooCommerce product **category** id.
  `category=16` → "Pokémon" (611 products total, singles + sealed). `category=27` →
  "One Piece" (103 products total). Each request is scoped to one game already, so set
  `game_hint` per listing (`"pokemon"` / `"one_piece"`).

## Pagination

Standard WordPress REST pagination: `page=N` (1-indexed), `per_page=100` (the real cap —
`per_page=200` returns HTTP 400 `rest_invalid_param`: *"per_page doit être compris entre 1
et 100"*). Total pages are given directly in the `X-WP-TotalPages` response header (also
derivable from `X-WP-Total` ÷ 100), so the scraper can either read that header or just
loop until a page returns an empty array — recommend reading `X-WP-Total`/`X-WP-TotalPages`
from the first response instead of guessing, since it means one fewer wasted request than
"stop on an empty page":
- Pokémon (`category=16`): `X-WP-Total: 611`, `X-WP-TotalPages: 7`.
- One Piece (`category=27`): `X-WP-Total: 103`, `X-WP-TotalPages: 2`.

## Request budget

- **Listings to fetch per run:** 2 covering listings (Pokémon category, One Piece
  category), paginated to their full depth. No `preco=1` / `nouveaute=1`-style second
  listing is needed: the Store API returns `is_in_stock`, `is_purchasable` and the raw
  `price` for every product in one pass, so a PREORDER → IN_STOCK (or COMING_SOON →
  PREORDER) transition is caught on the *same* listing the next run, unlike UltraJeux's
  HTML site where a product physically moves to a different catalogue page.
- **Max page size used:** `per_page=100` — the server-enforced maximum (verified: 200 is
  rejected with 400).
- **Estimated requests per run:** **9** = 7 pages (Pokémon, `X-WP-Total=611`) + 2 pages
  (One Piece, `X-WP-Total=103`). No discovery request needed — the two category ids (16,
  27) are stable WooCommerce term ids, hardcoded in the scraper (found once via
  `GET /wp-json/wc/store/v1/products/categories?per_page=100`, not needed at runtime).
- **Redundant listings dropped:** considered scraping the ~13 granular sealed-type
  subcategories instead (`booster-francais-pokemon`, `display-japonais-pokemon`,
  `coffret-inter-pokemon`, etc. — one WooCommerce category each) to cut out single-card
  clutter from the parent "Pokémon" category. Rejected: their combined product count
  (~236) is smaller, but because each subcategory needs its own request and none has
  more than 100 items, that plan costs **13 requests** (one per subcategory) vs. **7**
  for the one parent-category listing at `per_page=100` — worse despite fetching fewer
  total products. The parent-category plan also needs no subcategory-id discovery step
  and can't miss a new subcategory the store adds later. Singles-vs-sealed filtering is
  left to the framework's central `KEYWORDS`/`EXCLUDE_KEYWORDS`, not the scraper.
- **Dedup note:** not applicable — no URLs are discovered dynamically; both category ids
  are hardcoded constants and each page is fetched exactly once per run.

## Product container

Not HTML — the "container" is one JSON object per array element in the response body
(a top-level JSON array of product objects). 100 products per page in the fixture
(`fixtures/fuji_store_pokemon.json`, page 1 of the Pokémon listing).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, cast to str) | `98358` | WooCommerce product id — stable & unique site-wide. |
| name          | `product["name"]` | `"TRIPACK NUIT NOIRE – ME05 – FRANCAIS 2026 POKEMON"` | HTML entities (`&#8211;` = "–") — use `html.unescape()`. |
| url           | `product["permalink"]` | `"https://fuji-store.fr/produit/tripack-nuit-noire-me05-francais-2026-pokemon/"` | Already absolute; `self.absolute()` is a no-op safety net, permalink needs no resolution. |
| price         | `product["prices"]["price"]` | `"2190"` | **Integer minor-units string, not a display string** — `currency_minor_unit` is `2`, so divide by 100 and format, e.g. `"21.90 €"` or reuse `product["price_html"]` (already-formatted `"21,90&nbsp;€"` HTML, needs a strip/unescape). `"0"` = no price yet (pending pre-order — see mapping below). |
| release       | derived from `product["description"]` (regex) | `"Sortie prévue le 4 septembre 2026"` | No structured release-date field; description prose contains `"Sortie le DD mois YYYY"` / `"Sortie prévue le DD mois YYYY"` / `"Disponible à partir du DD mois YYYY"`. Extract via regex (`r"sortie[^<.]{0,60}"` case-insensitive) if present; `None` otherwise — this is a best-effort text field, not required for the availability decision (see below). |
| availability  | derived (see mapping below) | `Availability.IN_STOCK` | Derived from `prices.price`, `is_in_stock`, `is_purchasable`, and the `tags` list (`"precommande"` slug). |
| image_url     | `product["images"][0]["src"]` | `"https://fuji-store.fr/wp-content/uploads/2026/07/tripack-...-preview.png"` | `images` can be an empty list — guard with `if product["images"]`. |
| category      | `product["categories"][0]["name"]` | `"Pokémon"` | `categories` is a list (a product can carry >1 term, e.g. a franchise-hub term alongside a type term); first entry is the primary one in every sample checked. Unescape HTML entities. |

## Availability mapping

WooCommerce's Store API gives three raw signals per product: `prices.price` (a string,
`"0"` when no price has been set), `is_in_stock` (bool), and the product's `tags` list
(may include a `{"slug": "precommande", ...}` tag the store applies to pending
announcements). There is **no separate "preorder" boolean** — the same `is_in_stock`
field is reused for both "genuinely out of stock" and "not yet released", so the price
and tag are what separate the two pre-order states:

- **`prices.price == "0"`** (regardless of `is_in_stock`/`is_purchasable`) →
  `Availability.COMING_SOON` — pre-order **pending**, no price set yet. Confirmed sample:
  id `97862` "DISPLAY SHINOBI SHIREN 1ST ED – SET 2 …" — `price: "0"`,
  `is_in_stock: false`, `add_to_cart.text: "Voir"` (a "view" link, not a real add-to-cart
  button) — see `fixtures/fuji_store_preorder_sample.json`.
- **`prices.price != "0"` and `is_in_stock == true`** → `Availability.IN_STOCK`, **unless**
  the extracted `release` text names a date that is still in the future relative to the
  scrape time, in which case → `Availability.PREORDER` (pre-order **open** — priced and
  purchasable, but the release date hasn't happened yet). No live example of this exact
  state existed in Pokémon/One Piece at recon time (every dated product found already had
  a past release date — see "Implementation notes" below) — implement the date-compare
  rule anyway since it is exactly the transition this scraper exists to catch; the
  `97858` "COFFRET DEMARREZ VOTRE COLLECTION RAIPONCE" sample (price `2490`, in stock,
  still tagged `precommande` from before its release) shows the site *does* leave the
  `precommande` tag on a product after it becomes orderable, so the tag alone must **not**
  gate `PREORDER` — always confirm with the date.
- **`prices.price != "0"` and `is_in_stock == false`** → `Availability.OUT_OF_STOCK` — an
  already-released product that has sold out (e.g. id `97879`-style old-set boosters/
  displays seen throughout the fixtures, all with real prices, `is_in_stock: false`,
  `add_to_cart.text: "Voir"`, and release dates in the past).

**Orderability signal (state which field decides it):** `is_in_stock` decides
purchasability at the moment of scraping; `prices.price == "0"` is what decides whether a
pre-order is still *pending* (no price yet) versus *open* (priced, and purchasable once
`is_in_stock` flips true). The transition that matters for alerts is
`prices.price` going from `"0"` to a real value **together with** `is_in_stock` flipping
to `true` — that is the `COMING_SOON → PREORDER`/`IN_STOCK` flip the engine's `diff.py`
watches for.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Do not treat
> `prices.price == "0"` items as `PREORDER` just because they carry a `precommande` tag or
> appear on a "coming soon" listing — they are `COMING_SOON` until a real price and
> `is_in_stock: true` appear. Conversely, don't let a stale `precommande` tag left on an
> already-purchasable product override `IN_STOCK` — only an unexpired future release date
> should promote a purchasable item to `PREORDER` instead of `IN_STOCK`.

## Implementation notes / gotchas

- **Use the bare host `fuji-store.fr`, not `www.fuji-store.fr`.** `www.` 301-redirects to
  the bare domain; calling the API directly on `fuji-store.fr` saves a redirect hop on
  every one of the 9 requests/run.
- **HTML entities everywhere.** `name`, `categories[].name`, and `description` all come
  back with HTML entities (`&#8211;` for en-dash, `&rsquo;` for a curly apostrophe, etc.)
  — run `html.unescape()` on any text field before use.
- **`price` is a raw minor-units integer string, not a formatted price.** `"2190"` means
  21.90 €, not €2190 — always divide by `currency_minor_unit` (`2` for EUR here). Don't
  copy `price_html` verbatim without stripping the `&nbsp;`/tag markup if you want a plain
  string; either divide-and-format `prices.price` yourself or clean up `price_html`.
- **No release-date field — it's regex'd out of `description` prose.** This is best-effort
  only; if the regex doesn't match, leave `release=None` and fall back to the
  price/stock-only availability rule (skip the future-date `PREORDER` promotion, default to
  `IN_STOCK` when purchasable).
- **The `categories` catalogue mixes singles and sealed product in one parent term.**
  "Pokémon" (16) and "One Piece" (27) contain individual cards, graded cards, binders,
  sleeves, etc. alongside boosters/displays/ETBs. This scraper does **not** pre-filter —
  per the framework contract, `config.KEYWORDS`/`EXCLUDE_KEYWORDS` handle targeting
  centrally. Don't add ad-hoc category-name filtering in `fetch()`.
- **A stale `precommande` tag can outlive the actual pre-order.** Sample `97858` shows a
  product that is already `is_in_stock: true` with a real price but still carries the
  `precommande` tag from before release — confirms the tag must never be used alone to
  decide `PREORDER` (see mapping above).
- The Store API is CORS-enabled (`access-control-expose-headers` on every response) and
  clearly meant for the storefront's own React/JS cart widget, so it's stable, documented
  WooCommerce behaviour — not an internal/undocumented endpoint that could disappear.

## Suggested skeleton

```python
import html
import re
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(r"sortie[^<.]{0,60}", re.IGNORECASE)
MONTHS_FR = {"janvier": 1, "février": 2, ..., "décembre": 12}


@register
class FujiStore(BaseScraper):
    name = "fuji-store"
    base_url = "https://fuji-store.fr"

    _categories = [
        (16, "pokemon"),
        (27, "one_piece"),
    ]

    def fetch(self):
        for category_id, game_hint in self._categories:
            yield from self._scrape_category(category_id, game_hint)

    def _scrape_category(self, category_id, game_hint):
        page = 1
        total_pages = None
        while total_pages is None or page <= total_pages:
            resp = self.get_response(  # or self.get + capture headers, per BaseScraper API
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page=100&page={page}"
            )
            if total_pages is None:
                total_pages = int(resp.headers.get("X-WP-TotalPages", "1"))
            for item in resp.json():
                product = self._parse_product(item, game_hint)
                if product is not None:
                    yield product
            page += 1

    def _parse_product(self, item, game_hint):
        product_id = str(item["id"])
        name = html.unescape(item["name"])
        url = item["permalink"]
        price_minor = item["prices"]["price"]
        price = (
            None
            if price_minor == "0"
            else f"{int(price_minor) / 10 ** item['prices']['currency_minor_unit']:.2f} €"
        )
        release = self._extract_release(item["description"])
        availability = self._availability(price_minor, item["is_in_stock"], release)
        images = item.get("images") or []
        image_url = images[0]["src"] if images else None
        categories = item.get("categories") or []
        category = html.unescape(categories[0]["name"]) if categories else None

        return Product(
            id=product_id,
            name=name,
            url=url,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _extract_release(description):
        m = RELEASE_RE.search(html.unescape(description or ""))
        return m.group(0) if m else None

    @staticmethod
    def _availability(price_minor, is_in_stock, release):
        if price_minor == "0":
            return Availability.COMING_SOON
        if is_in_stock:
            # promote to PREORDER only if `release` names a still-future date
            if FujiStore._is_future(release):
                return Availability.PREORDER
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

    @staticmethod
    def _is_future(release_text):
        # parse "DD mois YYYY" out of release_text using MONTHS_FR and compare
        # to date.today(); return False if no date is found.
        ...
```

(Note: whatever `BaseScraper` helper exposes response headers — check `scraper/base.py`
for the actual signature; if `self.get()` only returns parsed HTML/text, either add a
lightweight header-reading helper or just paginate by looping until an empty page /
`X-WP-Total` is read once and cached locally within the loop.)

## Ready-to-go checklist for the implementation agent

- [ ] Add "fuji-store" to SITES in config.py
- [ ] Write sites/fuji_store.py per field mapping above
- [ ] Add tests/test_fuji_store.py asserting parse of `fixtures/fuji_store_pokemon.json`,
      `fixtures/fuji_store_one_piece.json`, and `fixtures/fuji_store_preorder_sample.json`
      (the pending-pre-order / `COMING_SOON` case)
- [ ] Verify: `.venv/bin/python run.py --site fuji-store --dry-run`
- [ ] Confirm pre-order states are split: `price == "0"` -> COMING_SOON,
      priced + in stock + future release date -> PREORDER, priced + in stock + past/no
      release date -> IN_STOCK, priced + not in stock -> OUT_OF_STOCK (so the
      COMING_SOON -> PREORDER/IN_STOCK flip fires PREORDER_OPEN/RELEASED correctly)
- [ ] Confirm the per-run request count matches the Request budget: 9 requests/run
      (7 Pokémon pages + 2 One Piece pages at per_page=100), no redundant listings, no
      dynamically-discovered URLs to dedupe

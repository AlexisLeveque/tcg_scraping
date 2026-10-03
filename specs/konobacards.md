# Site spec: konobacards

> **Update 2026-10-03 (coverage audit).** "Every product title is game-prefixed" no longer
> holds: the « Nos reprises » shelf (`pokemon-nos-reprises` 187, `one-piece-nos-reprises` 293,
> second-hand sealed product) titles products without the game ("Battle Heart Tin: Pokebox
> Pikachu EX", 580 €), and so does at least one deck ("Deck combat Miraidon Ex"), so the
> searches below never saw them. The scraper now reads one category listing per game first —
> `category=124,187` (Pokémon) and `category=129,293` (One Piece), game label folded into
> `category` — then the two searches, kept for uncategorised products (the Nuit Noire
> pre-orders were only ever found by search); dedup on id, **10 requests/run** (was 5), all
> with `_fields=` + `orderby=id`. Accessory leaf terms (`classeurs`, `sleeves`,
> `sleeves-accessoires`, `tapis-accessoires-one-piece`, and the `accessoires-generaux`
> leaves) are now dropped in the plugin — but not `livrets`, which holds sealed One Piece
> Premium Card Collections.

- **Base URL:** `https://www.konobacards.fr`
- **Listing URL(s):** WooCommerce Store API text search, 1 query per game (no category
  discovery needed):
  - Pokémon: `https://www.konobacards.fr/wp-json/wc/store/v1/products?search=pokemon&per_page=100&page=N`
  - One Piece: `https://www.konobacards.fr/wp-json/wc/store/v1/products?search=one+piece&per_page=100&page=N`
- **Rendering:** JSON API — the **WooCommerce Store API** (`/wp-json/wc/store/v1/products`),
  the same public, unauthenticated REST endpoint WooCommerce's own Cart/Checkout blocks use.
  No API key needed, confirmed by a plain `curl` returning full JSON. This is **not** a
  Shopify site (site runs WordPress + WooCommerce — `wp-json` link header, `wp-sitemap.xml`,
  `wc/v3`/`wc/store/v1` namespaces all present). Prefer this JSON API over HTML scraping the
  category pages: it returns structured price/stock fields directly, with response headers
  `X-WP-Total` / `X-WP-TotalPages` for exact pagination math.
- **robots.txt / rate limits:** Standard WordPress robots.txt — disallows only
  `/wp-admin/`, `wc-logs`/`wc-uploads` transient dirs, and `add-to-cart` query URLs.
  `Allow: /wp-admin/admin-ajax.php`. No crawl-delay, no disallow on `/wp-json/`. Sitemap:
  `https://www.konobacards.fr/wp-sitemap.xml`. The project's default `HttpClient` throttle
  is polite and sufficient; no special handling needed.
- **Games covered & how distinguished:** the store uses one **fine-grained, per-product-type
  category per product** (e.g. `displays-pokemon`, `boosters-one-piece`, `coffrets-one-piece`,
  `etb`, `pokebox`) rather than a single umbrella "Pokémon"/"One Piece" category — see
  "Redundant listings dropped" below for why category-based scraping was rejected in favour
  of the **`search=` text query**, which matches the game name appearing in every product
  title (`"Pokémon – …"` / `"One Piece – …"`) regardless of which of the ~8-15 sub-categories
  it's filed under. Every sampled product name is consistently prefixed with the game name,
  confirmed across 335 products (214 Pokémon + 121 One Piece) with **zero id overlap** between
  the two searches and **zero duplicate ids** within either search's paginated results.

## Pagination

`GET /wp-json/wc/store/v1/products?search=<query>&per_page=100&page=N`, `N` starting at 1.
`per_page=100` is the **confirmed hard cap** — `per_page=150` returns HTTP 400. The response
also carries `X-WP-Total` / `X-WP-TotalPages` headers (exact total product count / exact page
count for the current query), so pagination can be driven either by those headers or simply
by **looping until a page returns fewer than 100 items** (or an empty array) — no "next page"
link parsing needed, this is plain REST offset pagination.

Confirmed counts at recon time:
- `search=pokemon`: **x-wp-total: 214** → 3 pages (100 + 100 + 14, page 3 < 100 → stop).
- `search=one+piece`: **x-wp-total: 121** → 2 pages (100 + 21, page 2 < 100 → stop).

Note: `search=pokemon` (no accent) and `search=pokémon` (accented, URL-encoded) return the
**identical** `x-wp-total: 214` — the site's search is accent-insensitive, so use the plain
ASCII query string (`pokemon`, `one+piece`) to avoid URL-encoding accented characters.

## Request budget

- **Listings to fetch per run:** 2 search queries (`pokemon`, `one piece`), each fully
  paginated. This is the minimal covering set for full game coverage — see below for why
  category-based scraping was rejected.
- **Max page size used:** `per_page=100` — the confirmed real cap (150 → HTTP 400).
- **Estimated requests per run:** **5** = `search=pokemon` (3 pages: 100+100+14) +
  `search=one+piece` (2 pages: 100+21). No discovery request needed: both search terms are
  static and hardcoded directly in the scraper — there is no category/handle list to fetch
  first.
- **Redundant listings dropped:** Initially considered scraping WooCommerce's per-category
  listings (`categorie-produit/…`) or the `products?category=<id>` JSON filter instead.
  Rejected because **products are tagged with exactly one leaf category each**, not a shared
  parent — e.g. a Pokémon display is only in `displays-pokemon` (id 143), never also in the
  umbrella `pokemon` category (id 124); a One Piece booster box is only in
  `boosters-one-piece` (id 130), never also in `one-piece` (id 129). Verified by sampling
  products from `category=130`, `category=143`, `category=124` and inspecting each product's
  own `categories` array — confirmed no product carries both a leaf and a parent term.
  Achieving full coverage via categories would therefore require enumerating and fetching
  **8–15+ separate category ids per game** (`pokemon`, `displays-pokemon`, `etb`, `pokebox`,
  `bundle-pokemon`, `pokemon-nos-reprises`, … and the One Piece equivalents), each a separate
  paginated request — far more than the 5-request text-search plan, for the same coverage
  (confirmed: `search=pokemon`'s 214 hits is a superset of every Pokémon-labelled category's
  products, since search matches the title text directly and every title is game-prefixed).
  The text-search plan is strictly leaner and doesn't need a category-discovery request at
  all (no dedup-of-discovered-URLs concern either, since there are only 2 static query
  strings, not a discovered list).
- **Dedup note:** Not applicable here — the 2 listing URLs are hardcoded (no
  dynamically-discovered category/series links to dedupe). Do confirm no id appears twice
  *within* one search's paginated results (verified clean against the fixtures: 0 duplicate
  ids in either search, 0 id overlap between the two searches).

## Product container

Not HTML — each response is a **JSON array**; one array element = one product. No CSS
selector; parse with `json.loads(self.get(url))`.

Verified against the fixtures: `fixtures/konobacards_pokemon_p1.json` (100 products),
`fixtures/konobacards_pokemon_p2.json` (100), `fixtures/konobacards_pokemon_p3.json` (14),
`fixtures/konobacards_one_piece_p1.json` (100), `fixtures/konobacards_one_piece_p2.json`
(21) — 214 + 121 = 335 products total, matching the `X-WP-Total` headers exactly.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringify) | `"18187"` | WooCommerce post id — stable & globally unique on the site. |
| name          | `html.unescape(product["name"])` | `"Pokémon – Mewtwo VSTAR Collection Set Gift Box"` | Raw JSON has HTML entities (`&#8211;`) — must `html.unescape`. |
| url           | `product["permalink"]` | `"https://www.konobacards.fr/produit/pokemon-mewtwo-vstar-collection-set-gift-box/"` | Already absolute; `self.absolute()` is a no-op safety net, not required. |
| price         | derived from `product["prices"]["price"]` (minor units, cents) | `"300,00 €"` | `None`/`""` in `prices.price` = no price yet (not observed live, but the standard WooCommerce Store API convention — treat as COMING_SOON, see below). Format: `f"{int(minor)/100:.2f}".replace(".", ",") + " €"`. Do **not** use `price_html` text extraction — its `&nbsp;` collapses unpredictably under BeautifulSoup `get_text(strip=True)` (produces `"300,00€"` with the space silently eaten). |
| release       | *(no structured field)* | — | The Store API has no release-date field. `description` (HTML) sometimes contains free text like `"Sortie officielle : 17 juillet 2026"` (seen on a Naruto Mythos pre-order) but this is unstructured/inconsistent — treat as optional best-effort regex, not required. Leave `release=None` if not extracting it. |
| availability  | derived (see mapping below) | `PREORDER` | Primary signal: `product["is_in_stock"]` (bool). Secondary signal: whether `product["name"]` (unescaped) matches a "Précommande"/"Précommandes" prefix. |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://www.konobacards.fr/wp-content/uploads/2026/07/big_1470-1.jpg"` | |
| category      | `product["categories"][0]["name"]` if `categories` non-empty else `""` | `"Pokémon"` (or e.g. `"Coffrets"`, `"Displays"` for leaf-only categories) | This is the site's own **leaf** category name (see Request-budget note) — often generic (`"Coffrets"`, `"Boosters"`) rather than game-specific, so don't rely on it for game detection; the product `name` always carries the game prefix and is what the central filter should key off. |

## Availability mapping

WooCommerce here has **no dedicated "pre-order" field or tag** (`product["tags"]` is `[]` on
every sampled product) — pre-order state is conveyed purely through a **`"Précommande"` /
`"Précommandes"` prefix in the product name**, combined with the stock boolean:

Rules are applied in this order — **`is_in_stock` is consulted before the missing-price
fallback**, so an item you can actually buy is never reported as "à venir" just because its
price field is empty:

- Name matches `Précommande(s)` prefix **and** `is_in_stock: false` →
  `Availability.COMING_SOON` (pre-order **announced but not yet orderable** — confirmed live
  on a Naruto Mythos item, id 18122: `"Précommande – Naruto Mythos – Pack Chunin – Français"`,
  `is_in_stock: false`, `stock_availability: {"text": "Rupture de stock", "class":
  "out-of-stock"}`, and its `add_to_cart.text` is `"Lire la suite"` — i.e. no add-to-cart
  button is shown, matching the "announced, not orderable" wording. Same site-wide convention
  applies to Pokémon/One Piece pre-orders even though none happened to be in this state at
  recon time.)
- Name matches `Précommande(s)` prefix **and** `is_in_stock: true` →
  `Availability.PREORDER` (pre-order **open, orderable now** — confirmed live on 3 Pokémon
  items, e.g. id 18101 `"Précommande – Pokémon – Boîte de 36 Boosters – Nuit Noire"`,
  `is_in_stock: true`, `stock_availability: {"text": "…en stock", "class": "in-stock"}`,
  `add_to_cart.text: "Ajouter au panier"`.)
- No "Précommande" prefix **and** `is_in_stock: true` → `Availability.IN_STOCK`
  (regular released, orderable product — 70/335 sampled products).
- No "Précommande" prefix, `is_in_stock: false`, **and no price at all** (`prices.price`
  empty/`None`) → `Availability.COMING_SOON` (standard WooCommerce "not yet priced"
  convention: announced but not yet on sale; not observed on a live Pokémon/One Piece item
  during recon, but the correct fallback per the Store API contract).
- No "Précommande" prefix **and** `is_in_stock: false` → `Availability.OUT_OF_STOCK`
  (regular sold-out product — 262/335 sampled products; the large majority of the catalogue
  is currently out of stock).

**Orderability signal (state which field decides it):** `product["is_in_stock"]` (bool) —
this is the exact field that flips COMING_SOON → PREORDER once a pre-order opens. It's
corroborated by `product["stock_availability"]["class"]` (`"in-stock"` / `"out-of-stock"`,
redundant with `is_in_stock`) and by `product["add_to_cart"]["text"]` (`"Ajouter au panier"`
when orderable vs `"Lire la suite"` when not — a WooCommerce product template detail, don't
rely on this text for logic, `is_in_stock` is the clean boolean). **Do not use
`is_purchasable`** — it is `true` on both the open (18101) and the pending (18122) examples,
so it does not distinguish the two states; it is a WooCommerce "product page exists"
flag, not an orderability flag.

**Regex for the name prefix** (validated against the fixtures):
`re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)` — matches `"Précommande"`, `"Précommandes"`,
`"Precommande"` (no accent, not seen live but safe to include) as a prefix anywhere in the name.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `Preorder`
> tag. The engine fires the "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the
> `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); if you classify a pending
> pre-order as `PREORDER` up front, its value never changes when it opens, no event fires,
> and the user is never told it became orderable. A real price alone does **not** mean a
> pre-order is open — verify orderability from the stock signal, not the price.

## Implementation notes / gotchas

- **Not Shopify.** This is WooCommerce (WordPress). Do not reuse `scraper/shopify.py`
  helpers — write a small dedicated fetch loop per the pagination rule above.
- **Text-search over category-listing, deliberately.** See "Redundant listings dropped" —
  category ids only ever hold their own leaf products, never a parent's, so category-based
  scraping would both cost more requests *and* need a category-discovery step. The `search=`
  query is simpler, cheaper, and self-contained (2 hardcoded strings, no discovery request).
- **HTML entities in `name`** (`&#8211;` for the en-dash separator, `&rsquo;` for `’`, etc.)
  — always `html.unescape()`. Confirmed via `Pokémon &#8211; Mewtwo VSTAR …` →
  `Pokémon – Mewtwo VSTAR …`.
- **No variable/variant products observed** — `has_options` is `false` and `variations` is
  `[]` on every sampled Pokémon/One Piece product (335/335), so `prices.price` is always a
  single fixed value, never a range. If a variable product ever appears, `prices.price_range`
  would be non-null and `has_options` true — worth a defensive `if` in the implementation,
  but not required to cover what's live today.
- **Majority out-of-stock is normal for this shop**, not a scraping bug — 262/335 sampled
  products are `is_in_stock: false` (older sets/sold-out restocks kept listed rather than
  removed). This is expected; don't treat a high OUT_OF_STOCK ratio as a parsing error.
- **`category` field is a leaf WooCommerce term**, often a generic type name ("Coffrets",
  "Boosters", "Displays") shared across games — it is *not* a reliable game signal on its
  own. Game detection should rely on the `name` prefix (the central `scraper/filters.py`
  keyword/game detection already does this from `name`+`category` text, so this is handled
  for free — just don't assume `category` alone says "Pokémon"/"One Piece").
- **`price_html` is not a safe raw-price source** — its `&nbsp;` handling under
  `BeautifulSoup(...).get_text(strip=True)` silently drops the space before the currency
  symbol (tested: produces `"300,00€"` not `"300,00 €"`). Build `price` from the numeric
  `prices.price` (minor units) instead, per the field mapping above.
- No JS rendering, no anti-bot/Cloudflare challenge encountered — plain `curl` with a
  standard browser UA got a clean `200` and valid JSON on every request made during recon.

## Suggested skeleton

```python
from __future__ import annotations

import html
import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PREORDER_RE = re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)


@register
class KonobaCards(BaseScraper):
    name = "konobacards"
    base_url = "https://www.konobacards.fr"

    # WooCommerce Store API text search — one query per game. Search matches the
    # game name that's always prefixed onto every product title, regardless of
    # which (of 8-15+) leaf category the product happens to be filed under.
    _search_queries = ["pokemon", "one+piece"]

    def fetch(self) -> Iterable[Product]:
        for query in self._search_queries:
            yield from self._scrape_search(query)

    def _scrape_search(self, query: str) -> Iterable[Product]:
        page = 1
        while True:
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?search={query}&per_page=100&page={page}"
            )
            data = json.loads(self.get(url))
            if not data:
                break
            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product
            if len(data) < 100:
                break
            page += 1

    def _parse_item(self, item: dict) -> Product | None:
        product_id = item.get("id")
        if not product_id:
            return None
        name = html.unescape(item.get("name", ""))

        price = None
        minor = item.get("prices", {}).get("price")
        if minor not in (None, ""):
            price = f"{int(minor) / 100:.2f}".replace(".", ",") + " €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_preorder = bool(PREORDER_RE.search(name))
        availability = self._availability(price, is_preorder, is_in_stock)

        images = item.get("images") or []
        image_url = images[0]["src"] if images else None

        categories = item.get("categories") or []
        category = categories[0]["name"] if categories else ""

        return Product(
            id=str(product_id),
            name=name,
            url=item.get("permalink", ""),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(price, is_preorder, is_in_stock) -> Availability:
        if price is None:
            return Availability.COMING_SOON
        if is_preorder:
            return Availability.PREORDER if is_in_stock else Availability.COMING_SOON
        return Availability.IN_STOCK if is_in_stock else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "konobacards" to SITES in config.py
- [ ] Write sites/konobacards.py per field mapping above
- [ ] Add tests/test_konobacards.py asserting parse of the fixtures (5 JSON files:
      `konobacards_pokemon_p{1,2,3}.json`, `konobacards_one_piece_p{1,2}.json`, plus
      `konobacards_preorder_sample.json` for the COMING_SOON/PREORDER split)
- [ ] Verify: `.venv/bin/python run.py --site konobacards --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable (`is_in_stock: false`
      + "Précommande" name prefix) -> COMING_SOON, open/orderable (`is_in_stock: true` +
      "Précommande" prefix) -> PREORDER (so the COMING_SOON -> PREORDER flip fires
      PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (5 requests: 3 pages for
      `search=pokemon` + 2 pages for `search=one+piece`, `per_page=100` used throughout, no
      category-discovery request, no duplicate/redundant fetches)

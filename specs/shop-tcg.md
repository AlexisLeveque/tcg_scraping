# Site spec: shop-tcg

- **Base URL:** https://shop-tcg.fr
- **Listing URL(s):**
  - `https://shop-tcg.fr/wp-json/wc/store/v1/products?per_page=100&category=pokemon`
  - `https://shop-tcg.fr/wp-json/wc/store/v1/products?per_page=100&category=one-piece`
- **Rendering:** JSON API (WooCommerce Store API — no HTML parsing needed at all)
- **robots.txt / rate limits:** `robots.txt` disallows only `/wp-admin/`,
  `?add-to-cart=`, and a couple of upload paths (irrelevant to us). No crawl-delay.
  The Store API is the same one the theme's own product grid uses client-side, so
  it's a first-class, public, unauthenticated endpoint — no bot-detection observed
  (plain `curl` with a browser UA got clean `200`s throughout recon).
- **Games covered & how distinguished:** WooCommerce product categories. The site has
  a dedicated `pokemon` category (slug `product-category/pokemon/`, 22 products) and a
  dedicated `one-piece` category (slug `product-category/one-piece/`, 61 products).
  Filtering the Store API by `category=<slug>` returns only that game's products, so
  each listing already sets `game_hint` implicitly — no name-sniffing needed. (The
  wider site also sells Magic, Yu-Gi-Oh, Riftbound, Naruto, Palworld, etc., all safely
  excluded by not querying those categories.)

## Pagination
Not needed in practice: `per_page=100` (the API's real cap — `150` returns HTTP 400)
comfortably covers both categories in one page each (`pokemon` totals 22,
`one-piece` totals 61 — confirmed via the `X-WP-Total` / `X-WP-TotalPages` response
headers, both `X-WP-TotalPages: 1` at `per_page=100`).

If a category ever exceeds 100 products, paginate with `&page=N` (1-indexed) and stop
when `X-WP-TotalPages` (response header) is reached, or when the page returns fewer
than `per_page` items / an empty array.

## Request budget
- **Listings to fetch per run:** 2 — one Store API call per game category
  (`category=pokemon`, `category=one-piece`). Each product's `categories` array already
  includes cross-tags like `precommandes`, `etb`, `display-pokemon`, etc., so
  pre-order items are already included in the same per-game listing — no extra
  "précommandes" or "new releases" listing is needed to catch them.
- **Max page size used:** `per_page=100` — confirmed real cap (`per_page=150` → HTTP
  400 Bad Request). Both categories' full catalogues (22 and 61 products) fit in a
  single page at this size.
- **Estimated requests per run:** **2** (1 page × 2 categories). This is at the low
  end even for a lean JSON-API site.
- **Redundant listings dropped:** A store-wide `/wp-json/wc/store/v1/products?per_page=100`
  (no category filter) was considered — it would return every product on the site
  (Magic, Yu-Gi-Oh, Naruto, etc.) in fewer requests only if it fit one page, but the
  full catalogue is far larger than 100 (would need many pages), so per-category
  fetches are strictly cheaper here. A separate `category=precommandes` listing (68
  products, confirmed via `X-WP-Total`) was also considered and dropped: every
  Pokémon/One Piece item in it already appears in the `pokemon` / `one-piece` category
  listings (verified — e.g. product 72346 "ETB Pokémon ME05…" carries both `pokemon`
  and `precommandes` category slugs), so scraping it too would just be a duplicate
  fetch of the same rows.
- **Dedup note:** No dynamically-discovered URLs here (fixed category slugs), so the
  usual href-dedupe warning doesn't apply. Product `id` (WooCommerce numeric post ID)
  is globally unique across the whole site, so even if a product were ever tagged into
  both category listings in the future, the framework's per-site dedup would collapse
  it to one `Product` safely.

## Product container
Not HTML — each element of the top-level JSON array **is** one product. 22 products
in `fixtures/shop-tcg_pokemon.json`, 61 in `fixtures/shop-tcg_one-piece.json`.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `p["id"]`       | `72346`      | WooCommerce numeric post ID — stable, unique site-wide. Cast to `str`. |
| name          | `p["name"]`     | `"ETB Pokémon ME05 Méga-Évolution Nuit Noire FR — Sortie le 17 juillet 2026"` | ~~HTML-entity-decoded already~~ — *corrected 2026-10-03:* accents arrive as real UTF-8, but punctuation does **not**: the API sends `&#038;`, `&#8217;`, `&#8211;`. The plugin now reads the name through `scraper.woocommerce.parse_common_fields`, which unescapes it. Release date is often embedded in the title itself (see `release` below). |
| url           | `p["permalink"]` | `"https://shop-tcg.fr/product/etb-pokemon-me05-mega-evolution-nuit-noire-fr/"` | Already absolute — no `self.absolute()` needed, but harmless to call it. |
| price         | `p["prices"]["price"]` ÷ `10**p["prices"]["currency_minor_unit"]`, formatted with `p["prices"]["currency_suffix"]` | raw `"6590"`, minor_unit `2` → `"65.90 €"` (*2026-10-03:* now `"65,90 €"`, via `woocommerce.format_price`) | Price is a **minor-unit integer string** (cents), not a decimal — must divide by `10**currency_minor_unit` (always `2` on this site) before formatting. Every product carries a price, even ones not yet orderable (`Rupture de stock` items still have a price) — so `price` alone does **not** signal availability here (unlike UltraJeux); use `stock_availability`/`categories` instead (see below). |
| release       | regex on `name`: `r"[Ss]ortie[^—\-]*"` | `"Sortie le 17 juillet 2026"` / `"Sortie 2026"` (truncated — some titles cut the date short before the em-dash) | No structured release-date field in the API; extracted from the free-text title. Inconsistent formats seen: `"Sortie le 17 juillet 2026"`, `"Sortie 2026-07-17"`, `"sortie 13/07/2026"` (lowercase, in parens). Treat as a best-effort raw string; `None` if the regex doesn't match (most in-stock/plain items have no "Sortie" text at all). |
| availability  | derived — see mapping below | `PREORDER` | |
| image_url     | `p["images"][0]["src"]` (list may be empty) | `"https://shop-tcg.fr/wp-content/uploads/2026/07/135da3b1-etb-pokemon-chaos-ascendant-me05-fr-1.webp"` | Guard for empty `images` list → `None`. |
| category      | `p["categories"][0]["name"]` (or join all names) | `"Pokémon"` | Full array is richer: e.g. `[{"name":"Pokémon"},{"name":"ETB"},{"name":"Précommandes TCG"}]` — consider joining the non-root ones (`"ETB"`, type-level) into `category` for the deal-type rules (`DEAL_ALERT_RULES` matches on category text for display/etb/etc.), since the plain product name doesn't always say "ETB"/"display" explicitly. |

## Availability mapping
Do **not** use `is_in_stock` alone — WooCommerce's own boolean collapses "genuinely
out of stock" and "on backorder / preorder" together in a way that loses the
distinction this project cares about. Instead use `stock_availability.class` (a
string enum WooCommerce already computes), refined by the `precommandes` category tag
for the ambiguous `out-of-stock` case:

- `stock_availability.class == "in-stock"` → `Availability.IN_STOCK`
  (e.g. `"4 en stock"`)
- `stock_availability.class == "available-on-backorder"` → `Availability.PREORDER`
  **(pre-order open — orderable now)**. Confirmed: `is_purchasable: true` and
  `add_to_cart.text == "Ajouter au panier"` (real add-to-cart button, not
  "more info"). Wording seen: `"Disponible sur commande"`.
- `stock_availability.class == "out-of-stock"` **and** `"precommandes"` is in
  `[c["slug"] for c in p["categories"]]` → `Availability.COMING_SOON`
  **(pre-order announced, not yet orderable)**. Confirmed: `is_purchasable: true`
  (Woo still marks it purchasable at the product-settings level) but
  `add_to_cart.text == "Lire la suite"` — i.e. the button is "read more", **not** a
  real add-to-cart, so it cannot actually be bought right now despite having a
  price. Wording seen: `"Rupture de stock"`.
- `stock_availability.class == "out-of-stock"` **and** `"precommandes"` NOT in
  categories → `Availability.OUT_OF_STOCK` (a previously-released, now genuinely
  sold-out product — e.g. `71805 "Coffret Pokémon Premiers Partenaires…"`, no
  `precommandes` tag, `add_to_cart.text == "Lire la suite"`).
- Anything else / missing `stock_availability` → `Availability.UNKNOWN`

**Orderability signal (state which field decides it):** `add_to_cart.text` is the
ground truth — `"Ajouter au panier"` = a real, working add-to-cart button (orderable
right now); `"Lire la suite"` = no cart action available (not orderable), regardless
of whether a price is shown. `stock_availability.class` + the `precommandes` category
tag are used above only to *classify which flavor* of not-yet-orderable state a
`Lire la suite` product is in (COMING_SOON pre-order vs. plain OUT_OF_STOCK); the
implementer could equivalently gate on `add_to_cart.text != "Ajouter au panier"` as a
sanity cross-check.

> ⚠️ Marketing copy in the product description can say "précommande ouverte, stock
> sécurisé" (see product 72346's `description` field) even when the real stock signal
> (`stock_availability.class == "out-of-stock"`, `add_to_cart.text == "Lire la
> suite"`) says the item cannot actually be added to cart yet. **Trust the stock
> signal, not the description text** — this is exactly the "real price alone does
> not mean a pre-order is open" trap called out in the general recon guidance.

## Implementation notes / gotchas
- **Price is cents-as-string, not decimal.** `prices.price` is `"6590"` for €65.90;
  always divide by `10 ** prices.currency_minor_unit` (`2` throughout this site).
  Format with `prices.currency_suffix` (`" €"`) for a UltraJeux-style raw string,
  e.g. `f"{amount:.2f}{p['prices']['currency_suffix']}"` → `"65.90 €"`.
- **`per_page=150` returns HTTP 400**, not a smaller page — the real cap is `100`.
  Don't request above it.
- **No pagination is currently needed** for either category (both fit in one page at
  `per_page=100`), but implement the `page=N` + total-pages-header loop anyway so the
  scraper doesn't silently drop products if either category's catalogue grows past
  100 — cheap insurance, and it costs nothing extra today since the loop exits after
  one page.
- **`images` can be an empty list** (rare, but guard it) — index `[0]` unsafely and
  you'll crash on those products.
- **`release` is unstructured** — it's substring-extracted from the free-text
  `name`, not a dedicated field, so format varies (`"Sortie le 17 juillet 2026"`,
  `"Sortie 2026"` truncated, `"sortie 31/07/2026"` lowercase-in-parens). Treat it as
  a raw display string only; don't try to parse it into a date.
- **Categories array order isn't guaranteed stable** — don't assume `categories[0]`
  is always the root game category; filter for the slug (`pokemon`/`one-piece`)
  explicitly when checking for the `precommandes` tag, rather than assuming position.
- **This is a live JSON API, not a saved page** — the fixtures
  (`fixtures/shop-tcg_pokemon.json`, `fixtures/shop-tcg_one-piece.json`) are point-in-time
  snapshots; live data will differ on the next run (new products, stock changes). Tests
  should assert structural parsing (fields present, availability logic correct per
  fixture), not exact catalogue contents.
- **Encoding:** UTF-8 throughout, no ISO-8859-1 concerns like UltraJeux.
- **Auth:** none required; it's a public, unauthenticated REST endpoint.

## Suggested skeleton
```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(r"[Ss]ortie[^—-]*")


@register
class ShopTcg(BaseScraper):
    name = "shop-tcg"
    base_url = "https://shop-tcg.fr"

    _categories = ["pokemon", "one-piece"]
    _api = "https://shop-tcg.fr/wp-json/wc/store/v1/products"

    def fetch(self) -> Iterable[Product]:
        for category in self._categories:
            yield from self._scrape_category(category)

    def _scrape_category(self, category: str) -> Iterable[Product]:
        page = 1
        while True:
            resp = self.get(
                f"{self._api}?per_page=100&category={category}&page={page}"
            )
            data = json.loads(resp)
            if not data:
                break
            for p in data:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(data) < 100:
                break
            page += 1

    def _parse_product(self, p: dict) -> Product | None:
        pid = str(p.get("id") or "")
        if not pid:
            return None

        prices = p.get("prices") or {}
        price = self._format_price(prices)

        m = RELEASE_RE.search(p.get("name", ""))
        release = m.group(0) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        cat_names = [c["name"] for c in p.get("categories", [])]
        category = ", ".join(cat_names)

        return Product(
            id=pid,
            name=p.get("name", ""),
            url=p.get("permalink", ""),
            price=price,
            release=release,
            availability=self._availability(p),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _format_price(prices: dict) -> str | None:
        raw = prices.get("price")
        if not raw:
            return None
        minor = prices.get("currency_minor_unit", 2)
        amount = int(raw) / (10 ** minor)
        suffix = prices.get("currency_suffix", "")
        return f"{amount:.2f}{suffix}"

    @staticmethod
    def _availability(p: dict) -> Availability:
        sa = p.get("stock_availability") or {}
        cls = sa.get("class")
        if cls == "in-stock":
            return Availability.IN_STOCK
        if cls == "available-on-backorder":
            return Availability.PREORDER
        if cls == "out-of-stock":
            slugs = {c["slug"] for c in p.get("categories", [])}
            if "precommandes" in slugs:
                return Availability.COMING_SOON
            return Availability.OUT_OF_STOCK
        return Availability.UNKNOWN
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "shop-tcg" to SITES in config.py
- [ ] Write sites/shop-tcg.py per field mapping above
- [ ] Add tests/test_shop_tcg.py asserting parse of fixtures/shop-tcg_pokemon.json
      and fixtures/shop-tcg_one-piece.json (both categories, since neither is a
      strict subset of the other)
- [ ] Verify: `.venv/bin/python run.py --site shop-tcg --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable ->
      COMING_SOON (`out-of-stock` + `precommandes` category), open/orderable ->
      PREORDER (`available-on-backorder`) — so the COMING_SOON -> PREORDER flip
      fires PREORDER_OPEN
- [ ] Confirm the per-run request count matches the Request budget: exactly 2
      requests (one per category, `per_page=100`, single page each) — no store-wide
      fetch, no separate `precommandes` listing, no per-page pagination beyond what's
      needed

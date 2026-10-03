# Site spec: figuyatta

> **Update 2026-10-03 (coverage audit).** The two leaf listings below (422/423) are **not**
> the whole Pokémon/OP catalogue: the shop files many sealed products under the parent
> `Cartes / TCG` (id 101) *alone* (SV11B/SV11W and M1S/M1L JP displays, Premium Trainer Box
> M1, File Sets, Special Premium Collection…). The scraper now reads `category=101` (~485
> products, 5 pages, with `_fields=…,add_to_cart,tags` and `orderby=id`) and lets the
> keyword gate drop the other games in it. Loose single cards ("One Piece – Carte Usopp
> OP11-003 JP (Round One)", "Luffy Ichibankuji op13-001 JP") are now dropped in the plugin.
> Backordered imports show "Ajouter au panier" and are read `IN_STOCK` (orderable now).

- **Base URL:** `https://www.figuyatta.com`
- **Listing URL(s):** WooCommerce Store API, filtered by category id — one request per
  target-game category (no HTML pages involved):
  - Pokémon TCG: `https://www.figuyatta.com/wp-json/wc/store/v1/products?category=422&per_page=100&page=N`
  - One Piece Card Game: `https://www.figuyatta.com/wp-json/wc/store/v1/products?category=423&per_page=100&page=N`
- **Rendering:** JSON API — the **WooCommerce Store API** (`/wp-json/wc/store/v1/products`),
  the same public, unauthenticated REST endpoint WooCommerce's own Cart/Checkout blocks use.
  No API key needed, confirmed by plain `curl` returning full JSON with `200`. This is
  WordPress + WooCommerce (same stack as `konobacards` — `wp-json` namespaces, `wp-sitemap.xml`
  index at `sitemaps.xml`), **not** Shopify. Prefer this JSON API over HTML category pages: it
  returns structured price/stock/tag fields directly, with `X-WP-Total` / `X-WP-TotalPages`
  response headers for exact pagination math.
- **robots.txt / rate limits:** Standard WordPress robots.txt — disallows only `/wp-admin/`,
  `wc-logs`/`woocommerce_transient_files`/`woocommerce_uploads` dirs, and `add-to-cart` query
  URLs. `Allow: /wp-admin/admin-ajax.php`. No crawl-delay, no disallow on `/wp-json/`. Sitemap:
  `https://www.figuyatta.com/sitemaps.xml`. The project's default `HttpClient` throttle is
  polite and sufficient; no special handling needed.
- **Games covered & how distinguished:** Figuyatta is primarily an anime/manga **figure and
  goods** store (categories: Figurines, Goodies, Peluches, Gashapon, Acryliques, …) with a
  small dedicated TCG section. Two **leaf** product categories exist that are exactly what we
  want and nothing more:
  - `id=422`, slug `pokemon-tcg`, name "Pokémon TCG" — **26 products** at recon time.
  - `id=423`, slug `one-piece-card-game`, name "One Piece Card Game" — **12 products** at
    recon time.
  Both categories nest under a shared parent `id=101` slug `cartes` ("Cartes / TCG", 427
  products site-wide, shared with Riftbound/Magic/Final Fantasy TCG/etc — do **not** use this
  parent, see "Redundant listings dropped"). A plain **`search=pokemon`** text query, by
  contrast, returns **172** hits site-wide because it also matches non-TCG merch (Pokémon
  plushes, keychains, "Funism" figures, magnets — confirmed live, ids 69520/69519/68236/etc.,
  all with `categories: []`). Category filtering is therefore both **leaner** and **more
  precise** than a name search here — see Request budget below.

## Pagination

`GET /wp-json/wc/store/v1/products?category=<id>&per_page=100&page=N`, `N` starting at 1.
`per_page=100` is the **confirmed hard cap** — `per_page=150` returns HTTP 400
(`rest_out_of_bounds`, message: "per_page doit être compris entre 1 (inclus) et 100
(inclus)"). Loop until a page returns fewer than 100 items (or an empty array, confirmed:
`category=422&page=2` → `[]`) — no "next page" link parsing needed, plain REST offset
pagination. Both target categories fit in **a single page today** (26 and 12 products, both
< 100), so in practice each category costs exactly 1 request/run; keep the loop in the
implementation anyway so it self-scales if either category's count ever crosses 100.

Confirmed counts at recon time (`X-WP-Total` header):
- `category=422` (Pokémon TCG): **26** → 1 page.
- `category=423` (One Piece Card Game): **12** → 1 page.

Note: `category=` also accepts the slug directly (`category=pokemon-tcg` returns the
identical `x-wp-total: 26`) — either works; this spec uses the numeric term id since it's the
immutable WooCommerce primary key (a slug could theoretically be renamed, the id never
changes).

## Request budget

- **Listings to fetch per run:** 2 category-filtered queries (`category=422`,
  `category=423`), each paginated (1 page each today). This is the minimal covering set for
  full Pokémon/One Piece **TCG** coverage on this site.
- **Max page size used:** `per_page=100` — the confirmed real cap (150 → HTTP 400).
- **Estimated requests per run:** **2** = `category=422` (1 page: 26 items) +
  `category=423` (1 page: 12 items). No discovery request needed: both category ids are
  static and hardcoded directly in the scraper — there is no category-list-fetch step
  required first (the ids were determined once during recon via
  `/wp-json/wc/store/v1/products/categories`, not needed at runtime).
- **Redundant listings dropped:**
  - **The parent "Cartes / TCG" category (`id=101`, 427 products)** — rejected because it's a
    shared umbrella across *every* TCG the store carries (Pokémon, One Piece, Riftbound,
    Magic, Final Fantasy TCG, …), not just our two target games. Fetching it would cost ~5
    requests/run (427 items ÷ 100/page) just to then filter back down to the 38 products the
    two leaf categories already give directly for 2 requests. Confirmed every Pokémon/One
    Piece TCG product tagged `pokemon-tcg`/`one-piece-card-game` is *also* tagged with the
    parent `Cartes / TCG` category (unlike konobacards, categories here are **not**
    mutually-exclusive leaves) — but going through the parent only adds cost, no coverage.
  - **A `search=pokemon` / `search=one+piece` text query** — rejected (unlike konobacards,
    where search was the *right* choice) because this store's catalogue is dominated by
    non-TCG merchandise sharing the game name in the title. `search=pokemon` alone returns
    **172** hits (vs. 26 in the real TCG category) — mostly plushes, keychains, and figures
    (`categories: []` — not filed under any TCG category) that would flood tracking/Discord
    with irrelevant products. The two leaf categories are a strict, clean subset.
  - **A tag-based `tag=171` ("Précommande") query** — rejected as an *extra* request: the
    `tags` array (including the `precommande` tag when present) is already returned inline on
    every product from the category-filtered fetch, so there is nothing this separate query
    would add; see the Availability section — the signal used is per-item, not a separate
    listing.
- **Dedup note:** Not applicable — the 2 listing URLs are hardcoded category ids (no
  dynamically-discovered category/series links to dedupe). Confirmed **zero id overlap**
  between the two categories (26 + 12 = 38 unique ids, verified against the fixture) and zero
  duplicate ids within either category's single page.

## Product container

Not HTML — each response is a **JSON array**; one array element = one product. No CSS
selector; parse with `json.loads(self.get(url))`.

Verified against `fixtures/figuyatta.json` (the concatenation of both category responses:
26 Pokémon TCG + 12 One Piece Card Game = **38 products total**, matching the `X-WP-Total`
headers exactly for both categories). A second, small fixture
`fixtures/figuyatta_preorder_open_sample.json` holds **1** extra product (id 69719, a
Riftbound TCG item, *not* Pokémon/One Piece) included purely to give the implementation a
concrete example of the **open/orderable** pre-order state, since neither target category
happened to contain one at recon time (see Availability mapping below) — do not yield this
product from the real scraper, it exists only to validate the `PREORDER` branch in tests.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringify) | `"69936"` | WooCommerce post id — stable & globally unique on the site. Zero overlap confirmed between the two categories. |
| name          | `html.unescape(product["name"])` | `"Pokémon – Bundle ME05 Nuit Noire (FR)"` | Raw JSON has HTML entities (`&#8211;` en-dash, `&#8217;`/`&rsquo;` apostrophe) on **31/38** sampled products — always `html.unescape()`, same gotcha as konobacards. |
| url           | `product["permalink"]` | `"https://www.figuyatta.com/produit/pokemon-bundle-me05-nuit-noire-fr/"` | Already absolute; `self.absolute()` is a no-op safety net, not required. |
| price         | derived from `product["prices"]["price"]` (minor units, cents) | `"39,90 €"` | Format: `f"{int(minor)/100:.2f}".replace(".", ",") + " €"`. `currency_code` is `"EUR"` on every sampled product. Every one of the 38 target-category products has a non-empty price, even out-of-stock ones (the site keeps showing the last known price rather than hiding it) — so the "missing price" COMING_SOON fallback is a defensive/未observed case here, not the primary signal (see Availability). Do **not** use `price_html` — see konobacards' spec for the same `&nbsp;`-collapsing gotcha with BeautifulSoup text extraction; build from the numeric `prices.price` instead. |
| release       | *(no structured field)* | — | The Store API has no release-date field. `short_description` occasionally has free text (e.g. id 69861: `"Début des envois entre le 17 et 21 Juillet"`) but it's unstructured/inconsistent — leave `release=None`, not required. |
| availability  | derived (see mapping below) | `IN_STOCK` | Primary signal: `product["is_in_stock"]` (bool). Secondary signal: `product["add_to_cart"]["text"] == "Précommander"` (pre-order button label) — equivalently, `any(t["slug"] == "precommande" for t in product["tags"])`, since every "Précommander"-labelled product also carries this tag (confirmed 1:1 across 119 tag-171 products site-wide). |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://i2.wp.com/embedded.parkage.com/files/img/products/pokemon/mega-evolution/pbl/pome056b_box3d_20260506.jpg?w=698&resize=698,1023&ssl=1"` | Images are hotlinked via a Jetpack/Photon CDN (`i2.wp.com`) on some products, plain `wp-content/uploads` on others — both are already-absolute URLs, no special handling needed. |
| category      | `product["categories"]` — use the **non-parent** entry, e.g. the 2nd element | `"Pokémon TCG"` | Unlike konobacards, a product here carries **both** the shared parent (`"Cartes / TCG"`) and its own leaf (`"Pokémon TCG"` / `"One Piece Card Game"`) — e.g. `categories: [{"name": "Cartes / TCG"}, {"name": "Pokémon TCG"}]`. Either is fine for the central game-detection filter (product `name` is always game-prefixed too), but prefer the leaf (`categories[-1]["name"]` or a `!= "Cartes / TCG"` filter) for a more specific label in the Discord embed. |
| language      | derived from `product["tags"]` — first tag whose `slug` is in `{"fr","en","jp","cn","kr"}` | `"fr"` | **Set `Product.language` explicitly per-item** rather than leaving it `None`. See the gotcha below: the central `is_french` name-regex only recognises `EN`/`JP`(`JAP`/`JPN`)/`VO` codes, **not** `CN` or `KR` — and 6/38 sampled products are Chinese imports tagged `(CN)` in the name with a `cn` product tag. Reading the tag directly sidesteps that gap entirely and is strictly more reliable than the name regex, since every observed language variant here is tagged (`fr`/`en`/`jp`/`cn`, no `kr` seen in the 2 target categories but present site-wide per `/products/tags`). Not every product carries a language tag (e.g. id 67452 "Booster ME04 Chaos Ascendant (FR)" has `tags: []`) — when no matching tag is present, leave `language=None` and let the central name-heuristic fall back (it correctly reads "(FR)" as French by default, no explicit EN/JP/VO marker present). |

## Availability mapping

There is **no dedicated "pre-order" category** — pre-order state is conveyed by the
`add_to_cart.text` button label (`"Précommander"`, distinct from the normal `"Ajouter au
panier"` / `"Lire la suite"` labels), equivalently by the `precommande` product tag (both are
100% correlated: every product with `add_to_cart.text == "Précommander"` also carries a tag
`{"slug": "precommande"}`, confirmed across all 119 `tag=171` products site-wide), **combined
with** `is_in_stock` to split pending vs. open:

Confirmed distribution across the 119 site-wide `tag=171` ("Précommande") products (not all
Pokémon/One Piece — sampled to establish the pattern since the two target categories only had
2 pre-order examples, both pending):

| `is_in_stock` | `add_to_cart.text` | count | meaning |
|---|---|---|---|
| `True`  | `"Précommander"`      | 38 | **open — orderable now** |
| `False` | `"Précommander"`      | 26 | **pending — announced, not yet orderable** |
| `True`  | `"Ajouter au panier"` | 6  | released (tag left over from before restock) |
| `False` | `"Lire la suite"`     | 30 | plain out-of-stock (not a pre-order at all) |
| (other rarer combos: `is_purchasable: False` edge cases, 7 total, not seen in target categories) |

Mapping rules, in order:

- `add_to_cart.text == "Précommander"` **and** `is_in_stock: False` →
  `Availability.COMING_SOON` (pre-order **announced but not yet orderable** — confirmed live
  on both target-category examples: id 69861 "Weekly Shonen Jump 33 2026 (…One Piece 29th
  Anniversary Luffy P-159)" and id 69542 "One Piece Magazine Vol. 21 Heroines Special", both
  `is_in_stock: False`, `stock_availability: {"text": "Rupture de stock", "class":
  "out-of-stock"}`, `add_to_cart.url` is just the plain permalink — no direct add-to-cart
  action available from the listing.)
- `add_to_cart.text == "Précommander"` **and** `is_in_stock: True` → `Availability.PREORDER`
  (pre-order **open, orderable now** — confirmed live site-wide, e.g. id 69719 "Riftbound:
  League of Legends TCG – Radiance Vault FR" (not a target-game product, kept only as
  `fixtures/figuyatta_preorder_open_sample.json` to exercise this branch in tests):
  `is_in_stock: True`, `add_to_cart.url` contains `add-to-cart=69719` — a real, direct
  purchase action. **Neither target category (Pokémon TCG / One Piece Card Game) happened to
  have an open pre-order at recon time** — both observed pre-orders there are pending. The
  implementation must still handle this branch correctly; validate it against the extra
  fixture.)
- No `"Précommander"` label **and** `is_in_stock: True` → `Availability.IN_STOCK` (10/38
  target-category products).
- No `"Précommander"` label, `is_in_stock: False`, **and no price at all**
  (`prices.price` empty/`None`) → `Availability.COMING_SOON` (standard WooCommerce
  "not-yet-priced" convention; not observed on any of the 38 target-category products — every
  one has a price even when out of stock — but keep as a defensive fallback, same as
  konobacards).
- No `"Précommander"` label **and** `is_in_stock: False` → `Availability.OUT_OF_STOCK` (26/38
  target-category products — the majority; this store keeps older/depleted listings up
  rather than removing them, so a high OUT_OF_STOCK ratio here is expected, not a parsing
  bug).

**Orderability signal (state which field decides it):** `product["is_in_stock"]` (bool) —
this is the exact field that flips COMING_SOON → PREORDER once a pre-order opens.
Corroborated by `product["stock_availability"]["class"]` (`"in-stock"` / `"out-of-stock"`,
redundant with `is_in_stock`) and by whether `product["add_to_cart"]["url"]` contains
`add-to-cart=` (present only when actually orderable). **Do not use `is_purchasable`** — like
konobacards, it is `True` on both pending and open pre-orders in the common case (it only
turns `False` in a handful of unrelated edge cases, e.g. products needing manual
configuration — not seen on any Pokémon/One Piece product), so it does not distinguish the
two pre-order states.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `Preorder`
> tag. The engine fires the "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the
> `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); if you classify a pending
> pre-order as `PREORDER` up front, its value never changes when it opens, no event fires,
> and the user is never told it became orderable. A real price alone does **not** mean a
> pre-order is open — verify orderability from the stock signal, not the price.

## Implementation notes / gotchas

- **Not Shopify.** This is WooCommerce (WordPress), same stack/API family as `konobacards` —
  do not reuse `scraper/shopify.py` helpers; write a small dedicated fetch loop per the
  pagination rule above (same shape as `sites/konobacards.py`).
- **Category filter, not text search, deliberately.** This is the opposite conclusion from
  konobacards: there, `search=` was the leaner and cleaner choice because every product title
  was game-prefixed and categories were fragmented 8-15+ ways per game. Here, `search=` is
  the **wrong** choice — the store's catalogue is dominated by non-TCG merch sharing the game
  name (172 hits for `search=pokemon` vs. 26 real TCG products) — while there happen to be
  exactly two clean, dedicated leaf categories (`pokemon-tcg` id 422, `one-piece-card-game` id
  423) that already give the precise target set for 2 cheap requests. Don't copy the
  konobacards search pattern here without checking category cleanliness first.
- **HTML entities in `name`** (`&#8211;` en-dash, `&#8217;`/`&rsquo;` apostrophe, etc.) —
  always `html.unescape()`. Confirmed: `"Pokémon &#8211; Booster ME05 Nuit Noire (FR)"` →
  `"Pokémon – Booster ME05 Nuit Noire (FR)"`.
- **Language: set `product.language` from the `tags` array, don't rely solely on the name
  heuristic.** The store tags imports with `fr`/`en`/`jp`/`cn`/`kr` product tags (confirmed
  via `/wp-json/wc/store/v1/products/tags`: `cn` count 18, `en` 69, `fr` 119, `jp` 58, `kr`
  20). The central `scraper.filters.is_french` regex only recognises `EN`/`JP`/`JAP`/`JPN`/`VO`
  markers in the name — it has **no notion of `CN` or `KR`** — so a Chinese-import product
  like id 69523 "Pokémon – Tripack Gem Pack (CN)" (tag `cn`) would silently default to
  "French" under the name-only heuristic. Reading the product's own `tags` array and setting
  `Product.language` explicitly (map the tag slug directly: `fr`→`"fr"`, `en`→`"en"`,
  `jp`→`"jp"`, `cn`→`"cn"`, `kr`→`"kr"`) fixes this per-item, with no core-code change needed
  — `is_french_product` already prefers an explicit `product.language` over the name
  heuristic. This is **not** a whole-catalogue `language_hint` situation (unlike Jap'On
  Demande) — most figuyatta TCG products *are* French and untagged-by-language is still the
  common case (12/38 sampled have no language tag at all and are indeed plain French
  releases) — so leave `language_hint` unset on the class and just do the per-item tag lookup
  in `fetch()`.
- **Categories are not mutually exclusive here** (unlike konobacards): every Pokémon/One Piece
  TCG product also carries the shared parent `"Cartes / TCG"` category alongside its own leaf.
  Don't be surprised the `categories` array has 2 entries; use the leaf (non-`"Cartes / TCG"`)
  one for the `category` field.
- **`price_html` is not a safe raw-price source** (same gotcha as konobacards, not
  independently re-verified here but the underlying WooCommerce `&nbsp;`-in-markup behaviour
  is a platform-level quirk, not site-specific) — build `price` from the numeric
  `prices.price` (minor units) instead.
- **A high OUT_OF_STOCK ratio is normal**, not a scraping bug — 26/38 sampled target-category
  products are `is_in_stock: False` (older/restocked sets kept listed rather than removed),
  matching the same pattern already documented for konobacards.
- No JS rendering, no anti-bot/Cloudflare challenge encountered — plain `curl` with a standard
  browser UA got a clean `200` and valid JSON on every request made during recon.

## Suggested skeleton

```python
from __future__ import annotations

import html
import json
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

_LANG_TAG_SLUGS = {"fr", "en", "jp", "cn", "kr"}


@register
class Figuyatta(BaseScraper):
    name = "figuyatta"
    base_url = "https://www.figuyatta.com"

    # WooCommerce Store API, filtered by the site's own dedicated leaf category
    # per game — not a text search (see spec's "Redundant listings dropped" for
    # why search=pokemon would pull in ~150 non-TCG merch items here).
    _category_ids = [422, 423]  # Pokémon TCG, One Piece Card Game

    def fetch(self) -> Iterable[Product]:
        for category_id in self._category_ids:
            yield from self._scrape_category(category_id)

    def _scrape_category(self, category_id: int) -> Iterable[Product]:
        page = 1
        while True:
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page=100&page={page}"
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
        is_preorder = item.get("add_to_cart", {}).get("text") == "Précommander"
        availability = self._availability(price, is_preorder, is_in_stock)

        images = item.get("images") or []
        image_url = images[0]["src"] if images else None

        categories = item.get("categories") or []
        # leaf, non-parent category for a specific label
        leaf = [c for c in categories if c.get("name") != "Cartes / TCG"]
        category = (leaf or categories or [{}])[0].get("name", "")

        language = None
        for tag in item.get("tags") or []:
            if tag.get("slug") in _LANG_TAG_SLUGS:
                language = tag["slug"]
                break

        return Product(
            id=str(product_id),
            name=name,
            url=item.get("permalink", ""),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            language=language,
        )

    @staticmethod
    def _availability(price, is_preorder, is_in_stock) -> Availability:
        if is_preorder:
            return Availability.PREORDER if is_in_stock else Availability.COMING_SOON
        # `is_in_stock` outranks the price fallback: an item you can actually
        # buy is never "à venir", whatever its price field says. (Checking
        # `price is None` first would map an in-stock unpriced item to
        # COMING_SOON — see sites/konobacards.py for the same ordering.)
        if is_in_stock:
            return Availability.IN_STOCK
        if price is None:
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "figuyatta" to SITES in config.py
- [ ] Write sites/figuyatta.py per field mapping above
- [ ] Add tests/test_figuyatta.py asserting parse of `fixtures/figuyatta.json` (38 products:
      26 Pokémon TCG + 12 One Piece Card Game) and the `PREORDER`-open branch against
      `fixtures/figuyatta_preorder_open_sample.json` (id 69719)
- [ ] Verify: `.venv/bin/python run.py --site figuyatta --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable (`is_in_stock: false`
      + `add_to_cart.text == "Précommander"`) -> COMING_SOON, open/orderable
      (`is_in_stock: true` + same label) -> PREORDER (so the COMING_SOON -> PREORDER flip
      fires PREORDER_OPEN)
- [ ] Confirm `product.language` is set from the product's own `tags` array
      (`fr`/`en`/`jp`/`cn`/`kr`) rather than left to the name-only heuristic, so `CN`/`KR`
      imports aren't misrouted into the French-only deal channels
- [ ] Confirm the per-run request count matches the Request budget (2 requests:
      `category=422` + `category=423`, `per_page=100` used, no `search=`/parent-category
      fetch, no duplicate/redundant fetches)

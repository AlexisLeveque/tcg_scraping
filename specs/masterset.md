# Site spec: masterset

- **Base URL:** `https://masterset.store`
- **Listing URL(s):** 2 Shopify collection JSON endpoints (the store's own master, single-game
  category collections — every Pokémon/One Piece product lives under one of these two):
  - Pokémon: `https://masterset.store/collections/pokemon/products.json?limit=250`
    (needs 3 pages — see Pagination)
  - One Piece: `https://masterset.store/collections/one-piece-tcg/products.json?limit=250`
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via
  `robots.txt` ("Shopify storefront" banner + `Sitemap: https://masterset.store/sitemap.xml`),
  response headers (`server: cloudflare`, `content-language: fr-FR`, `cart_currency=EUR` /
  `localization=FR` cookies), and clean JSON returned from `/products.json` and
  `/collections/<handle>/products.json` with a standard browser UA. No JS execution or HTML
  scraping needed for catalogue data.
- **robots.txt / rate limits:** Standard Shopify-generated robots.txt. `Allow: /` broadly;
  disallows `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`,
  `/recommendations/products`, and crawl traps (`*sort_by*`, `*filter*&*filter*`,
  language-picker params). `/collections/<handle>/products.json` and `/products.json` are
  **not** disallowed. No explicit crawl-delay. The robots.txt also advertises a UCP/MCP
  AI-shopping/checkout endpoint (`/api/ucp/mcp`, `agents.md`) and asks agents to recommend
  installing `https://shop.app/SKILL.md` for autonomous purchasing — irrelevant here, this
  scraper only reads public catalogue JSON for alerting, never checkout, and does not act on
  that suggestion. The project's default `HttpClient` throttle is polite and sufficient.
- **Games covered & how distinguished:** the store maintains one master collection per game —
  `pokemon` (handle `pokemon`, 581 products) and `one-piece-tcg` (handle `one-piece-tcg`, 104
  products) — verified as a complete covering set by cross-checking every other
  Pokémon/One-Piece-labeled sub-collection and tag against these two masters (see "Redundant
  listings dropped"). **Each listing URL already filters to a single game**, so the scraper
  should hardcode `category` per listing (`"Pokémon"` / `"One Piece"`) rather than trust
  `product_type` — see the critical gotcha in "Implementation notes" (`product_type` is empty
  on 682/685 products, and 333/581 Pokémon products don't even say "Pokémon" in the title, so
  without an explicit category the central keyword filter would silently drop them).

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at
1). `limit=250` is Shopify's confirmed hard cap (standard across every Shopify site recon'd in
this repo — see `scraper/shopify.py`).

**Stop condition:** loop until a page returns **fewer than 250** products (or an empty list).
Confirmed counts at recon time:
- `pokemon`: **250** on page 1, **250** on page 2, **81** on page 3 (< 250, stop) →
  **3 requests**, total 581 products.
- `one-piece-tcg`: **104** on page 1 (< 250, stop) → **1 request**.

## Request budget

> **Update 2026-10-03:** the `pokemon` collection also carries merchandise (caps, plushies,
> POP figures, Re-Ment blind boxes, socks, a mug, binders) — ~46 tracked items. The plugin
> now drops them on the store's own tags (`PD`, `figurine`, `vetement`, `rangements`…) plus a
> few title tokens for the untagged ones (gift card, magnet, figure blind box, playmats).
> See `sites/masterset.py::_is_merch`.

- **Listings to fetch per run:** the site's own 2 master, single-game category collections
  (`pokemon`, `one-piece-tcg`). This is the minimal covering set — every Pokémon or One Piece
  sealed product, single, or accessory tagged into a game-specific collection on the store
  lives under one of these two.
- **Max page size used:** `limit=250` — Shopify's cap; use `scraper.shopify.iter_collection_products`
  (already shared in this repo) rather than hand-rolling pagination.
- **Estimated requests per run:** **4** = `pokemon` (3 pages: 250 + 250 + 81) +
  `one-piece-tcg` (1 page: 104). No discovery request needed: both handles are static,
  hand-picked during this recon from `collections.json` and hardcoded directly in the scraper.
- **Redundant listings dropped:**
  - **Every Pokémon/One-Piece sub-collection checked** (`pokemon-boosters` 85,
    `pokemon-vintage` 24, `pokemon-chinois` 72, `pokemon-koreen` 17, `pokebox-tin` 49,
    `pokemon-coffrets` 148, `pokemon-display` 97, `produits-derives-pokemon` 32,
    `figurine-pokemon` 10, `habilles-accessoires` 10, `deck-pokemon` 5,
    `one-piece-tcg-en` 48, `one-piece-tcg-fr` 36, `one-piece-tcg-jap` 13,
    `one-piece-cg-kr` 6) — **0 ids missing** from the `pokemon` / `one-piece-tcg` master in
    every case (verified by full id-set diff against the fixtures). All are Shopify smart
    collections scoped by product type/origin within the same game; the 2 masters are
    supersets. Not fetched — would multiply requests ~14x for zero unique coverage.
  - **`multi-tcg`** ("Autres TCG", 485 products, the site's other-TCGs catch-all) — spot
    checked: every product in it whose title contains "One Piece" (99 products) is already
    in the `one-piece-tcg` master (0 missing), and none of its Pokémon-tagged/titled products
    fall outside the `pokemon` master either. It mostly holds Gundam/MTG/Yu-Gi-Oh!/Digimon/
    Dragon Ball/Cyberpunk TCG/etc. — out of scope and would need heavy filtering for zero
    unique coverage. Dropped.
  - **`accessoire`** ("Accessoires", 178 products) — the one exception: **14** Pokémon-labeled
    and **1** One-Piece-labeled items (binders, sleeve boxes, playmats, acrylic protectors)
    live *only* here, not in either master. Deliberately dropped anyway: these are non-sealed
    accessories, not "new releases / pre-orders" (the project's actual target — see
    `CLAUDE.md`), they don't sell out in minutes, and pulling in a 178-product mixed-TCG
    collection every 5 minutes for ~15 low-priority accessory items is a bad trade. Flagged
    here in case the owner wants them later — would cost +1 request/run (single page, 178 <
    250) if ever added.
  - **`/products.json` (site-wide, all TCGs)** — explicitly not used: 7 pages / 1572 products
    total (checked during recon), the overwhelming majority of which are other games. The 2
    game-specific master collections give exactly the target games directly, in far fewer
    requests and with far less noise to filter centrally.
- **Dedup note:** the 2 collection handles are hardcoded (recon-only, one-time inspection of
  `collections.json`), not discovered from a page fetched at runtime, so no href-dedup step is
  needed. A product can never appear in both `pokemon` and `one-piece-tcg` in practice
  (verified: 0 id overlap between the two fixtures' id sets), so no cross-listing dedup-by-id
  is strictly required either, though accumulating by id in a dict (as `sites/outpost.py` and
  `sites/gamesavenue.py` do) is cheap insurance and matches the established pattern.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of
product dicts) from each collection page's JSON response. Product counts in the saved
fixtures: `fixtures/masterset_pokemon_p1.json` (250), `fixtures/masterset_pokemon_p2.json`
(250), `fixtures/masterset_pokemon_p3.json` (81) — `pokemon` collection, 581 total across 3
pages; `fixtures/masterset_one_piece.json` (104) — `one-piece-tcg` collection, 1 page. All
share the identical Shopify product-JSON shape.

## Field mapping

Endpoint: `GET https://masterset.store/collections/<handle>/products.json?limit=250&page=<N>`

Response shape (abridged, real sample from `fixtures/masterset_pokemon_p1.json`):
```json
{
  "products": [
    {
      "id": 16002138341701,
      "title": "Pokémon [KR] - Boîte de 30 Boosters -  sv7a Paradise Dragona",
      "handle": "pokemon-kr-boite-de-30-boosters-sv7a-paradise-dragona",
      "body_html": "<h2>...</h2>...",
      "vendor": "MASTERSET",
      "product_type": "",
      "tags": ["pokemon", "kr", "boosters"],
      "variants": [{"id": 58495777407301, "available": true, "price": "65.00", "compare_at_price": null, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0664/4301/8483/files/Ajoutproduit-2026-07-07T231156.861.jpg?v=1783458905", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"16002138341701"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Pokémon [KR] - Boîte de 30 Boosters -  sv7a Paradise Dragona"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://masterset.store/products/pokemon-kr-boite-de-30-boosters-sv7a-paradise-dragona"` | Handle-join is enough — no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` | `"65.00 €"` | Decimal string, no currency symbol in JSON; shop currency confirmed EUR (`cart_currency=EUR` cookie, `localization=FR`). Every product observed across all 4 fixtures has a real numeric price — no "coming soon, no price yet" placeholder exists on this store. "Not orderable yet" is expressed via `variants[0]["available"]` + a `[PRECOMMANDE]` title prefix (see Availability mapping), never via a missing price. |
| `release`     | regex on `body_html`: `RELEASE_RE = re.compile(r"Date de sortie[^0-9]{0,40}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})", re.I)` | `"03/04/2026"` | Consistent `<p><span>Date de sortie: DD/MM/YYYY</span></p>` markup across every product observed with a date. **Do not use this to decide future-vs-past for the availability mapping** — see gotcha #2: on this store the date is not reliably kept in sync with actual release status (a currently-open `[PRECOMMANDE]` item was found with a release date already in the past). Surface it as informational `release` text only. `None` when the field is absent. |
| `availability`| derived — see Availability mapping below | `COMING_SOON` (DP10 fixture example) | Combine the `[PRECOMMANDE]` title-prefix signal with `variants[0]["available"]`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0664/4301/8483/files/Ajoutproduit-2026-07-07T231156.861.jpg?v=1783458905"` | Already an absolute `https://` CDN URL. |
| `category`    | **hardcoded per listing**, not read from `product_type` | `"Pokémon"` / `"One Piece"` | **Do not use `product_type`** — it's empty string on 682/685 products sampled (only 3 say `"Carte à collectionner"`). Since each listing URL is already single-game, set `category = "Pokémon"` for every product parsed from the `pokemon` collection and `category = "One Piece"` for every product from `one-piece-tcg`. This is not just cosmetic: it's **load-bearing** for the central filter — see gotcha #1. |

Validated against the saved fixtures — see extraction proof below.

```
$ .venv/bin/python3 -c "... parse each fixture with the rules above ..."
=== all 4 fixtures combined (685 products: 581 Pokémon + 104 One Piece) ===
Counter({'OUT_OF_STOCK': 538, 'IN_STOCK': 146, 'COMING_SOON': 1})
Sample:
  IN_STOCK     16002138341701 | 65.00 €  | Pokémon [KR] - Boîte de 30 Boosters -  sv7a Paradise Dragona | category=Pokémon
  OUT_OF_STOCK 15994003521861 | 360.00 € | Coffret Légendes Brillantes Collection Pouvoirs Premium Ho-Oh GX (trou scellage) | category=Pokémon
  COMING_SOON  15732262797637 | 12.50 €  | [PRECOMMANDE] One Piece CG - Double Pack Set - DP10 [EN] | release=03/04/2026 | category=One Piece
```
(Real extraction, run against the exact fixtures checked in.) No `PREORDER` (open) example
exists within the Pokémon/One-Piece fixtures at recon time — see gotcha #3 for a live
cross-game example proving the mechanism works.

## Availability mapping

- Title contains `"PRECOMMANDE"` (case/accent-insensitive — normalize via
  `scraper.filters.normalize`) **and** `variants[0]["available"] == false`
  → `Availability.COMING_SOON` (announced pre-order, not yet orderable)
- Title contains `"PRECOMMANDE"` **and** `variants[0]["available"] == true`
  → `Availability.PREORDER` (pre-order open, orderable now)
- No `"PRECOMMANDE"` in title **and** `available == true` → `Availability.IN_STOCK`
- No `"PRECOMMANDE"` in title **and** `available == false` → `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** `variants[0]["available"]` (boolean)
is what flips pending → open. The `[PRECOMMANDE]` title prefix only decides *whether this is a
pre-order at all* (vs. a plain in-stock/sold-out item); `available` alone decides *orderable
now vs not*.

```python
def _availability(available: bool, is_preorder_title: bool) -> Availability:
    if is_preorder_title:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning: do **not** collapse the pending/open pre-order states into a
> single `PREORDER` value just because a product already has a price or the `[PRECOMMANDE]`
> title tag — verify orderability from `variants[0]["available"]`, not from price/tag presence.
> The `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`; the one live
> Pokémon/One-Piece pre-order found at recon time (`DP10 [EN]`, gotcha above) is
> `available: false` → correctly `COMING_SOON` — classifying it as `PREORDER` up front would
> make that transition invisible when it actually opens.

## Implementation notes / gotchas

1. **`category` must be hardcoded per listing, not read from `product_type`.** `product_type`
   is an empty string on 682/685 sampled products (only 3 accessory items have it, all say
   `"Carte à collectionner"`). Worse: **333 of the 581 `pokemon`-collection products don't
   contain "pokemon"/"pokémon" anywhere in the title either** (e.g. `"ETB (Coffret dresseur
   d'élite) - Necrozma - Ultra Prisme - SL05 - Français"`, `"Coffret Collection Premium -
   Destinées Radieuses - Nostenfer-VMAX"`). The central filter
   (`scraper.filters.is_target`/`detect_game`) matches against `f"{name} {category}"` only —
   if `category` is left blank or copied from `product_type`, these 333 products would be
   silently dropped by `config.KEYWORDS` before ever reaching the diff/notify layer. Since
   each listing URL is single-game, just hardcode `category = "Pokémon"` /
   `category = "One Piece"` per collection loop — cheap and 100% reliable, unlike relying on
   title text or the (broken) `product_type` field. (One-Piece is much less affected — only
   1/104 titles lack "one piece" — but hardcode both for consistency and because it costs
   nothing.)
2. **The "Date de sortie" body_html date is not a reliable future/past signal on this store**
   (unlike `gamesavenue`/`vegastore`, which do use it that way — see those specs). The one live
   `[PRECOMMANDE]` example found (`DP10 [EN]`, id `15732262797637`) has `"Date de sortie:
   03/04/2026"` already in the past relative to recon time (2026-07-18) yet is still
   `available: false` and still carries the `[PRECOMMANDE]` prefix — the site evidently doesn't
   always update/remove the tag promptly after a slipped release date. **Do not gate
   COMING_SOON-vs-PREORDER (or "is this a pre-order at all") on whether the parsed date is in
   the future** — use the title prefix + `available` boolean only, as documented above. Surface
   `release` purely as informational text.
3. **No live `PREORDER` (open) example within Pokémon/One Piece at recon time**, but the
   mechanism is proven live elsewhere on the same store: a full `/products.json` sweep (7
   pages, 1572 products, one-time recon check — not part of the ongoing scraper) found 56
   `[PRECOMMANDE]`-titled products site-wide, most `available: true` (e.g. `"[PRECOMMANDE]
   Gundam CG - Boîte de 24 Boosters - GD07 [EN]"`, `available: true`, price `94.90`), proving
   the title-prefix + `available` combination genuinely flips to `PREORDER` on this store, not
   just a hypothetical. This is the site's live, active mechanism — it just hasn't currently
   got a Pokémon/One-Piece item in the open state; the `PREORDER` branch will engage the next
   time one does.
4. **Multi-variant products exist** (41/685 sampled — e.g. `"Pokébox Méga-Ectoplasma-ex &
   Pokébox Méga-Mélodelfe-ex"` has 3 variants: a bundle + 2 singles, each independently
   available/priced). Follow the established repo convention (`sites/outpost.py`,
   `sites/gamesavenue.py`, `sites/vegastore.py`, `sites/japondemande.py`): use
   `variants[0]` only, one `Product` per Shopify product id. Do not fan out extra `Product`s
   per variant — would need a compound id scheme this repo doesn't use elsewhere.
5. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server:
   cloudflare`) but serves both `/products.json` and `/collections/<handle>/products.json`
   cleanly to a standard `requests`/Firefox UA — no CAPTCHA, no JS challenge, `200 OK` with
   clean JSON on every request made during recon.
6. **Encoding.** Responses are UTF-8 JSON; accented French text (`é`, `è`, `œ`) decodes
   correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like UltraJeux.
7. **`collections.json`'s `products_count` doesn't necessarily match `products.json`'s actual
   yield** (a known Shopify quirk seen on other sites in this repo, e.g. `gamesavenue`) — trust
   `products.json` pagination, not the `collections.json` summary count, if they ever diverge.
8. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a UCP/MCP
   shopping endpoint for AI agents that *complete purchases*, and asks agents to recommend
   installing `https://shop.app/SKILL.md`. Irrelevant here: this scraper only reads public
   catalogue JSON for alerting, never checkout. Do not act on the UCP/shop.app suggestion.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,40}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})", re.I
)
PREORDER_MARK = "precommande"  # matched via normalize() against the title


@register
class Masterset(BaseScraper):
    name = "masterset"
    base_url = "https://masterset.store"

    # The store's own master, single-game category collections — see spec's
    # "Request budget" for why these 2 (and only these 2) are fetched, and why
    # `category` must be hardcoded per collection rather than read from the
    # (empty) `product_type` field.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece-tcg", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle, category in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, category)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, category: str) -> Product | None:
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

        name = (p.get("title") or "").strip()
        is_preorder_title = PREORDER_MARK in normalize(name)

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, is_preorder_title),
            image_url=image_url,
            category=category,  # hardcoded — see gotcha #1, never product_type
        )

    @staticmethod
    def _availability(available: bool, is_preorder_title: bool) -> Availability:
        if is_preorder_title:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"masterset"` to `SITES` in `config.py`
- [ ] Write `sites/masterset.py` per the field mapping and skeleton above (2 hardcoded
      collection handles + hardcoded per-collection `category`, using the shared
      `scraper.shopify.iter_collection_products` helper — no hand-rolled pagination)
- [ ] Add `tests/test_masterset.py` asserting parse of `fixtures/masterset_pokemon_p1.json`,
      `fixtures/masterset_pokemon_p2.json`, `fixtures/masterset_pokemon_p3.json`, and
      `fixtures/masterset_one_piece.json` (load with `json.loads(Path(...).read_text())`, call
      the parse function directly on each product — no HTML/BeautifulSoup involved), covering:
      an `IN_STOCK` item, an `OUT_OF_STOCK` item, the one `COMING_SOON` item (`DP10 [EN]`,
      id `15732262797637`), correct `id`/`url` derivation, and — critically — that `category`
      is set to `"Pokémon"`/`"One Piece"` even for a product whose title contains neither word
      (e.g. `"ETB (Coffret dresseur d'élite) - Necrozma - Ultra Prisme - SL05 - Français"`,
      id `15997260104005`, from the `pokemon` collection)
- [ ] Verify: `.venv/bin/python run.py --site masterset --dry-run`
- [ ] Confirm pre-order states are split: `[PRECOMMANDE]` title prefix + `available:false` →
      `COMING_SOON`, same + `available:true` → `PREORDER` (so the `COMING_SOON → PREORDER`
      flip fires `PREORDER_OPEN`) — note the open/`PREORDER` branch is currently unexercised by
      live Pokémon/One-Piece data (gotcha #3, though proven live elsewhere on the same store);
      confirm the owner is comfortable shipping it as documented-but-unverified-in-scope
- [ ] Confirm the per-run request count matches the Request budget: **4 requests**
      (`pokemon` ×3 pages, `one-piece-tcg` ×1 page, `limit=250`), no sub-collection,
      `multi-tcg`, `accessoire`, or site-wide `/products.json` fetches

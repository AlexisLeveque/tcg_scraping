# Site spec: hitndrop

- **Base URL:** `https://hitndrop.com`
- **Listing URL(s):** 2 Shopify collection JSON endpoints (the store's own master,
  single-game "Tous les produits" collections — everything Pokémon TCG / One Piece TCG
  sealed product lives under one of these two):
  - Pokémon: `https://hitndrop.com/collections/tcg-pokemon-tous-les-produits/products.json?limit=250`
  - One Piece: `https://hitndrop.com/collections/tcg-one-piece-tous-les-produits/products.json?limit=250`
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via response
  headers (`powered-by: Shopify`, `server: cloudflare`, `x-dc: gcp-europe-west1`,
  `cart_currency=EUR` / `localization=FR` cookies, `content-language: fr-FR`) and a
  Shopify-generated `robots.txt` referencing `agents.md` / UCP / `shop.app`. No JS
  execution or HTML scraping needed for catalogue data.
- **robots.txt / rate limits:** Standard Shopify robots.txt
  (`Sitemap: https://hitndrop.com/sitemap.xml`). `Allow: /` broadly; disallows `/cart`,
  `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`,
  `/recommendations/products`, and crawl traps (`*sort_by*`, `*filter*&*filter*`,
  language-picker params, `+`/`%2B` traps). `/collections/<handle>/products.json` is
  **not** disallowed. No explicit crawl-delay. `products.json` answered `200` with clean
  JSON even **without** a custom User-Agent during this recon — no Cloudflare
  challenge/CAPTCHA observed. The project's default `HttpClient` throttle is polite and
  sufficient. The robots.txt also advertises a UCP/MCP AI-shopping/checkout endpoint
  (`/api/ucp/mcp`) and asks agents to recommend installing `shop.app/SKILL.md` —
  irrelevant here: this scraper only reads public catalogue JSON for alerting, never
  checkout, and does not act on that suggestion.
- **Games covered & how distinguished:** the store maintains one master "Tous les
  produits" collection per game: `tcg-pokemon-tous-les-produits` ("TCG POKÉMON | Tous
  les produits") and `tcg-one-piece-tous-les-produits` ("TCG ONE PIECE | Tous les
  produits"). Each of the 2 listing URLs already filters to a single game, so
  `category` is set per-collection in the scraper (hardcoded, like `masterset.py`
  gotcha #1) rather than trusted from a per-product field — see Field mapping for why
  `product_type` is still safe to use here (unlike masterset, it's non-empty on every
  sampled product, so either hardcoding by collection or reading `product_type` works;
  hardcoding by collection is simplest and matches the reference pattern).

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N`
starting at 1). `limit=250` is Shopify's well-known hard cap (confirmed on other stores
in this repo; not independently re-verified here since both collections are far under
the cap — see below).

**Stop condition:** loop until a page returns **fewer than 250** products (or an empty
list) — use the shared `scraper.shopify.iter_collection_products` helper (already
handles the guarded loop + `MAX_PAGES` bound + non-JSON guard), exactly as
`gamesavenue.py`/`masterset.py` do.

Confirmed counts at recon time (both single-page, well under the 250 cap):
- `tcg-pokemon-tous-les-produits`: **84** products on page 1 → page 2 confirmed empty
  (`{"products": []}`) → **1 request**.
- `tcg-one-piece-tous-les-produits`: **11** products on page 1 → page 2 confirmed empty
  → **1 request**.

Note: `collections.json`'s own `products_count` field is **stale/lags the live
catalogue** on this store (e.g. it reports 255 for the Pokémon master and 54 for the
One Piece master, vs. the 84/11 actually returned by `products.json` and cross-checked
against the live collection page's own "N produits" HTML text, which matches
`products.json` exactly). Trust `products.json`, not `collections.json`, for counts —
same caveat documented in `specs/gamesavenue.md` gotcha #7.

## Request budget

- **Listings to fetch per run:** the store's own 2 master, single-game "Tous les
  produits" collections (`tcg-pokemon-tous-les-produits`,
  `tcg-one-piece-tous-les-produits`). This is the minimal covering set — verified below.
- **Max page size used:** `limit=250`. Both collections return well under the cap (84
  and 11 respectively), so 1 page each.
- **Estimated requests per run:** **2** = `tcg-pokemon-tous-les-produits` (1 page, 84
  products) + `tcg-one-piece-tous-les-produits` (1 page, 11 products). No discovery
  request needed: both handles are static, hand-picked during this recon from
  `collections.json` and hardcoded directly in the scraper. This is the leanest budget
  of any site in this repo so far (gamesavenue/masterset/konobacards all cost 3-5).
- **Redundant listings dropped:**
  - **Per-series/per-type sub-collections** (`boosters-japonais-pokemon`,
    `displays-japonaises-pokemon`, `tcg-pokemon-chinois`, `etb-displays-stades-pokemon`,
    `pokebox-et-coffrets`, `duopacks-tripacks-pokemon`, `japonais`,
    `booster-a-lunite-boxbreak`, plus ~70 individual per-set collections like
    `astres-radieux-eb10`) — spot-checked 7 of these (100+ products total): **every
    single id already appears in the `tcg-pokemon-tous-les-produits` master**, 0 unique
    coverage. Not fetched — would multiply requests by ~15-70x for zero gain.
  - **`one-piece-fr` / `one-piece-jp`** (French/Japanese One Piece sub-listings) —
    spot-checked: `one-piece-jp` is currently empty; `one-piece-fr`'s 13 live products
    are the same 11 in the One Piece master **plus 2 Funko "Mystery Minis" figurines**
    (not TCG product — out of scope, correctly excluded by using the TCG-scoped master
    instead of the broader French-catalogue collection). Dropped — the master is a
    *cleaner*, more precisely-scoped superset, not just a redundant duplicate.
  - **`precommandes`** ("PRÉCOMMANDES", a manually curated cross-TCG pre-order
    collection covering "Pokémon | One Piece | Lorcana et autres" per its own
    description) — currently **empty** (0 live products; `collections.json` claims 1,
    another stale count). Dropped: even when populated, any Pokémon/One Piece item
    placed in it would also live in one of the 2 game master collections (it's a
    cross-cutting curation tag, not an independent catalogue), so it would add a
    request for coverage the 2 master collections already give. Documented as a
    residual risk in Gotchas below in case the store ever adds a pre-order-only SKU
    that isn't also filed under the game master collection.
  - **`/collections/all` (site-wide, 223 live products across every TCG/merch
    category)** — cross-checked every title containing "pokemon"/"pokémon"/"one piece"
    against the 2 master collections: the only misses are 3 Panini "One Piece 25TH
    Anniversary" **collectible-sticker-card** products (not the Bandai One Piece Card
    Game — out of scope) and 6 Funko/FUNISM/RE-MENT **figurines** (not TCG product —
    out of scope). Confirms the 2 master collections are a complete, precisely-scoped
    covering set for actual TCG sealed product; fetching `all` would add 1 request and
    ~130 irrelevant non-Pokémon/One-Piece/non-TCG products to filter out for zero gain.
- **Dedup note:** the 2 collection handles are hardcoded (recon-only, one-time
  inspection of `collections.json` + spot-checks), not discovered from a page fetched
  at runtime, so no href-dedup step is needed at request time. The 2 collections have
  **zero id overlap** (verified against both saved fixtures), so no cross-listing
  merge-by-id is strictly required either — but accumulate by id anyway as cheap
  insurance and to match the established repo pattern (`gamesavenue.py`,
  `masterset.py`).

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat
list of product dicts) from each collection's JSON response. Product counts in the
saved fixtures: `fixtures/hitndrop_pokemon.json` has **84** products;
`fixtures/hitndrop_one_piece.json` has **11**. Both share the identical Shopify
product-JSON shape (no `tags` populated anywhere sampled — see gotcha #2).

## Field mapping

Endpoint: `GET https://hitndrop.com/collections/<handle>/products.json?limit=250&page=<N>`

Response shape (abridged, real sample from `fixtures/hitndrop_pokemon.json`):
```json
{
  "products": [
    {
      "id": 8739254174019,
      "title": "BOOSTER | Flammes Obsidiennes EV03 🇫🇷",
      "handle": "booster-flammes-obsidiennes-ev3-5",
      "body_html": "<h4>...</h4><p>...Date de sortie:</span><span> </span>22 Mai 2026...</p>",
      "vendor": "ASMODEE",
      "product_type": "BOOSTER",
      "tags": [],
      "variants": [{"id": 47096523129155, "available": true, "price": "7.90", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0773/9084/0131/files/....png?v=...", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"8739254174019"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"BOOSTER \| Flammes Obsidiennes EV03 🇫🇷"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://hitndrop.com/products/booster-flammes-obsidiennes-ev3-5"` | Handle-join is enough — no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` | `"7.90 €"` | Decimal string, no currency symbol in the JSON; shop currency confirmed EUR (`cart_currency=EUR` cookie). Every product sampled (95/95) has a real numeric price — no "coming soon, no price yet" placeholder observed on this store. "Not orderable" is expressed purely via `variants[0]["available"]` (see Availability mapping), never via a missing price. |
| `release`     | regex on `body_html`: `RELEASE_RE = re.compile(r"Date de sortie[^0-9]{0,60}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}\|\d{1,2}\s+(?:janvier\|f[ée]vrier\|mars\|avril\|mai\|juin\|juillet\|ao[uû]t\|septembre\|octobre\|novembre\|d[ée]cembre)\s+\d{4})", re.I)` | `"22 Mai 2026"` | Matches the dominant `Date de sortie:</span>...22 Mai 2026` markup (72/95 products) despite variable inline-styling noise between the label and the date (hence the generous `[^0-9]{0,60}?` gap and the widened `re.I` case-insensitivity for `JUIN`/`NOVEMBRE`-style all-caps dates). 23/95 products have no parseable date at all (legacy listings with no "Date de sortie" field, or a bare "Month YYYY" / mid-span-split date this regex intentionally does not match — see gotcha #3) → `release=None` for those, which is fine: they fall through to the non-preorder IN_STOCK/OUT_OF_STOCK branch. |
| `availability`| derived — see Availability mapping below | `IN_STOCK` (92/95 sampled) | Combine `variants[0]["available"]` with whether the parsed `release` date is in the future. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0773/9084/0131/files/boosters_ecarlate_et_violet_flammes_obsidiennes_ev03_pokemon_fr.png?v=1739890305"` | Already an absolute `https://` CDN URL. |
| `category`    | `product.get("product_type", "")` | `"BOOSTER"` | Reliably populated — **0/95** sampled products have an empty `product_type` (unlike masterset's gotcha #1). Values seen: `BOOSTER`, `COFFRET`, `DISPLAY`, `BOOSTER BLISTER`, `TRIPACK`, `ETB`, `MINI TIN`, `DUOPACK`, `DECK`, `BUNDLE`, `UPC`, `POKÉBOX`, `DOUBLE PACK SET`. Useful both for the Discord embed and for `config.DEAL_PACK_DEFAULTS` pack-count fallback. |

Validated against the saved fixtures — see extraction proof below.

```
$ .venv/bin/python3 -c "... parse each fixture with the rules above ..."
=== fixtures/hitndrop_pokemon.json (84 products) + fixtures/hitndrop_one_piece.json (11 products) ===
Counter({'IN_STOCK': 92, 'OUT_OF_STOCK': 3})
Sample (IN_STOCK):
  8739254174019 | IN_STOCK | 7.90 € | BOOSTER | Flammes Obsidiennes EV03 🇫🇷 | category=BOOSTER
Sample (OUT_OF_STOCK — released, sold out; NOT a pending pre-order, see below):
  15328209731907 | OUT_OF_STOCK | 69.90 € | release=22 Mai 2026 | ETB | Chaos Ascendant (ME04) 🇫🇷 | category=ETB
  15353751994691 | OUT_OF_STOCK | 29.90 € | release=19 Juin 2026 | COFFRET | Collection Illustration PREMIERS PARTENAIRES (Série 2) 🇫🇷 | category=COFFRET
  15292395520323 (One Piece) | OUT_OF_STOCK | ... | DISPLAY ONE PIECE | Sang Royal (OP-10) 🇫🇷 | category=DISPLAY
```
(Real extraction, run against the exact fixtures checked in, `today = 2026-07-19`.)

## Availability mapping

Unlike `gamesavenue`/`masterset`, this store has **no tag-based or title-based
pre-order marker at all**: `tags` is an empty array on every one of the 95 sampled
Pokémon/One Piece products, and no title carries a "PRÉCOMMANDE"/"PRÉCO" marker. The
**only** pre-order signal available is the parsed "Date de sortie" (release date) in
`body_html`, compared to today, combined with `variants[0]["available"]`:

- `available == false` **and** parsed release date is in the **future** →
  `Availability.COMING_SOON` (announced pre-order, not yet orderable)
- `available == true` **and** parsed release date is in the **future** →
  `Availability.PREORDER` (pre-order open, orderable now)
- `available == true` and release date is absent/past → `Availability.IN_STOCK`
- `available == false` and release date is absent/past → `Availability.OUT_OF_STOCK`
  (already released, ran out — this is the case for **all 3** `available: false`
  products sampled: their "Date de sortie" values, `22 Mai 2026` / `19 Juin 2026` /
  `25 avril 2025`, are all in the *past* relative to the recon date `2026-07-19` — they
  are sold-out released products, not pending pre-orders, despite having a "Date de
  sortie" field at all)

**Orderability signal (state which field decides it):** `variants[0]["available"]`
(boolean) is what flips pending → open. Whether the parsed release date is in the
future only decides *whether this is a pre-order at all* (vs. a plain
in-stock/sold-out item); `available` alone decides *orderable now vs not*.

```python
def _availability(available: bool, release_is_future: bool) -> Availability:
    if release_is_future:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning: do **not** treat a numeric price, or the mere presence of
> a "Date de sortie" field, as meaning "orderable now" — verify orderability from
> `variants[0]["available"]`. On this store **every** sampled pre-order-shaped product
> (a "Date de sortie" field present) turned out to have a release date already in the
> past, i.e. it is a normal released/sold-out item, not a pending pre-order — but the
> *mechanism* (future-dated release + `available:false`) is the correct forward-looking
> rule for the next real pre-order this store lists, mirroring `gamesavenue.py`'s and
> `masterset.py`'s documented-but-currently-dormant `PREORDER` branch.

## Implementation notes / gotchas

1. **No live example of either pre-order state (`COMING_SOON` nor `PREORDER`) exists in
   this recon's fixtures.** All "Date de sortie" values found are in the past relative
   to the recon date (`2026-07-19`); the 3 `available: false` products are ordinary
   sold-out released items. The `_is_future()` date-comparison mechanism is untested
   against a real future-dated live product — same caveat as `gamesavenue.py`
   (gotcha #1) and `masterset.py` (gotcha #3). Ship it as documented-but-unverified;
   it will start exercising the `COMING_SOON`/`PREORDER` branches automatically the
   next time this store lists a genuine upcoming pre-order.
2. **`tags` is empty on every sampled product (95/95).** Do not build the pre-order
   signal around a tag or a title-prefix convention here (unlike `gamesavenue`'s
   `précommande` tag or `masterset`'s `[PRECOMMANDE]` title prefix) — this store's
   *only* signal is the parsed release date + `available`.
3. **"Date de sortie" markup is inconsistent** — recon found at least 4 shapes in
   `body_html`: `DD Month YYYY` (most common, e.g. `22 Mai 2026`), `DD/MM/YYYY`
   (e.g. `08/11/2024`), a bare `Month YYYY` with no day (e.g. `Juillet 2024`,
   `Mars 2026` — **not matched** by the documented `RELEASE_RE`, same intentional
   omission as `gamesavenue.py`'s "VegaStore bare-month form" gotcha, since a
   day-less date can't be reliably compared to "today"), and one_piece-p1.json / an
   `all_p1.json` spot-check found the date-value itself sometimes **split across two
   nested `<span>` tags** (e.g. `...>22 MAI </span></span><s...` with the year
   trailing outside the matched span) which the regex also does **not** match — these
   degrade to `release=None`, falling back to the `available`-only IN_STOCK/OUT_OF_STOCK
   branch rather than raising. This is a acceptable, documented limitation: it only
   affects the release-date *display* and the (currently dormant) future-date
   pre-order check, never crashes the scraper.
4. **`collections.json`'s `products_count` is stale/unreliable on this store** — every
   collection checked during this recon (not just the 2 masters) reported a higher
   `products_count` in `collections.json` than `products.json` actually returns (e.g.
   many small per-set collections showing non-zero counts in `collections.json` while
   `products.json` returns 0 live products). Always trust `products.json`'s actual
   returned array length, cross-checked here against the live collection page's own
   "N produits" HTML text (matched exactly for both master collections: 84 and 11).
5. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge
   (`server: cloudflare`, `cf-ray`, `cf-cache-status: DYNAMIC`) but serves the JSON API
   cleanly — `200 OK` with clean JSON even without a custom User-Agent, and with the
   Firefox UA used throughout this recon. No CAPTCHA, no JS challenge.
6. **Encoding.** Responses are UTF-8 JSON; accented French text (`é`, `è`, `œ`) and
   emoji flags (🇫🇷/🇯🇵/🇨🇳 embedded directly in many titles, e.g. `"...EV03 🇫🇷"`) decode
   correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns like
   UltraJeux.
7. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a
   UCP/MCP shopping endpoint for AI agents that *complete purchases*, and asks agents to
   recommend installing `https://shop.app/SKILL.md`. Irrelevant here: this scraper only
   reads public catalogue JSON for alerting, never checkout. Do not act on the
   UCP/shop.app suggestion.

## Suggested skeleton

Use the shared `scraper.shopify.iter_collection_products` helper (guarded pagination +
`MAX_PAGES` bound + non-JSON guard) exactly like `gamesavenue.py`/`masterset.py`,
rather than hand-rolling the loop.

```python
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,60}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)
MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12,
}
NUMERIC_DATE_RE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$")
FRENCH_DATE_RE = re.compile(r"^(\d{1,2})\s+([a-zà-ÿ]+)\s+(\d{4})$", re.I)


def _today() -> date:
    return date.today()  # indirection so tests can freeze "now"


@register
class HitNDrop(BaseScraper):
    name = "hitndrop"
    base_url = "https://hitndrop.com"

    # The store's own master, single-game "Tous les produits" collections — see
    # spec's "Request budget" for why these 2 (and only these 2) are fetched.
    _collections = [
        ("tcg-pokemon-tous-les-produits", "Pokémon"),
        ("tcg-one-piece-tous-les-produits", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle, game_label in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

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

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None
        release_is_future = bool(release) and _is_future(release)

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=(p.get("title") or "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(available, release_is_future),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(available: bool, release_is_future: bool) -> Availability:
        if release_is_future:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK


def _is_future(release: str) -> bool:
    # Parse "DD/MM/YYYY" or "DD <mois français> YYYY"; compare to today.
    # Anything unparseable (bare "Month YYYY", split-span dates) -> False.
    # See gamesavenue.py's _is_future for the reference implementation.
    ...
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"hitndrop"` to `SITES` in `config.py`
- [ ] Write `sites/hitndrop.py` per the field mapping and skeleton above (2 hardcoded
      collection handles via `scraper.shopify.iter_collection_products`, no discovery
      request, both single-page today but keep the shared helper's pagination guard)
- [ ] Add `tests/test_hitndrop.py` asserting parse of `fixtures/hitndrop_pokemon.json`
      and `fixtures/hitndrop_one_piece.json` (load with `json.loads(Path(...).read_text())`,
      call the parse function directly on each product — no HTML/BeautifulSoup
      involved), covering: an `IN_STOCK` item, the 3 `OUT_OF_STOCK` items (verify they
      are *not* misclassified as `COMING_SOON` despite having a "Date de sortie"
      field — their dates are in the past), correct `id`/`url`/`category` derivation,
      and that `RELEASE_RE` matches the dominant `DD Month YYYY` / `DD/MM/YYYY` shapes
      while gracefully returning `None` for bare `Month YYYY` / split-span dates
      (freeze "now" via the `_today()` indirection so the future/past comparison is
      deterministic in CI)
- [ ] Verify: `.venv/bin/python run.py --site hitndrop --dry-run`
- [ ] Confirm pre-order states are split: future release date + `available:false` ->
      `COMING_SOON`, future release date + `available:true` -> `PREORDER` (so the
      `COMING_SOON -> PREORDER` flip fires `PREORDER_OPEN`) — **note neither branch is
      currently exercised by live data (gotcha #1)**; confirm the owner is comfortable
      shipping it as documented-but-unverified rather than blocking on it
- [ ] Confirm the per-run request count matches the Request budget: **2 requests**
      (`tcg-pokemon-tous-les-produits` + `tcg-one-piece-tous-les-produits`, 1 page
      each, `limit=250`), no per-set/per-type sub-collection, `one-piece-fr`/`-jp`,
      `precommandes`, or `/collections/all` fetched

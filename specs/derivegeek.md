# Site spec: derivegeek

- **Base URL:** `https://derivegeek.fr`
- **Listing URL(s):**
  - `https://derivegeek.fr/collections/pokemon/products.json?limit=250` — Pokémon collection (73 items, 1 page). Reliable, site-curated Pokémon category.
  - `https://derivegeek.fr/collections/one-piece/products.json?limit=250` — One Piece collection (35 items, 1 page). Reliable, site-curated One Piece category.
  - `https://derivegeek.fr/products.json?limit=250` — full catalogue (145 items, 1 page). **Required, not optional** — see "Why the full catalogue is needed" below: it catches brand-new pre-orders the store hasn't yet added to the `pokemon`/`one-piece` collections.
- **Rendering:** JSON API (Shopify storefront `products.json` / `collections/<handle>/products.json`). Confirmed via `powered-by: Shopify` response header and a Shopify-generated `robots.txt`. No JS execution needed.
- **robots.txt / rate limits:** Shopify-generated. `Allow: /` for `User-agent: *`; the disallow list only covers cart/checkout/account/admin paths and sort/filter crawl traps (`*sort_by*`, `*filter*&*filter*`, `*+*`) — none of which we touch. `/products.json` and `/collections/<handle>/products.json` are unrestricted. No `Crawl-delay`. **Important operational note:** during recon this store intermittently returned a generic Shopify error page instead of JSON — sometimes as `HTTP 503` (retryable, already covered by `HttpClient`'s `status_forcelist`), and at least once as **`HTTP 200` with an HTML "Something went wrong" body** in place of JSON (NOT caught by status-code-based retry). Spacing requests ~4s apart made it fully reliable in testing; back-to-back requests triggered it more often. This looks like a small/low-tier store hitting some backend hiccup or edge throttling, not a deliberate anti-scraping measure. See Implementation notes gotcha #1 — the scraper must defensively handle a non-JSON 200 response.
- **Games covered & how distinguished:** Two mechanisms combined (see Request budget / Field mapping):
  1. Native Shopify collection membership (`pokemon` / `one-piece` handles) — authoritative when present.
  2. A small in-scraper text/set-code classifier applied **only** to full-catalogue products not already seen via a collection — needed because roughly a third of this store's Pokémon product titles never say "Pokémon" (they use French expansion names / internal set codes like `ME05`, `EV8.5` instead), so the engine's central keyword filter (`config.KEYWORDS`) would silently drop them unless the scraper sets `category` itself.

## Why the full catalogue is needed (not just the two collections)

At recon time, four brand-new Pokémon pre-order products (all announced with the same future release date `17/07/2026`, i.e. genuinely hot/upcoming) were present in `/products.json` but **absent from `/collections/pokemon/products.json`**:

- `Display ME05 - Nuit Noire - FR` (id `16097072447823`)
- `Coffret Dresseur d'Elite - ME05 Nuit Noire - ETB-FR` (id `16097071137103`)
- `Bundle 6 boosters - ME05 Nuit Noire - FR` (id `16097137492303`)
- `Tripack - ME05 Nuit Noire - FR` (id `16097075659087`)

They *were* present in the store's per-expansion collection `collections/nuit-noire` (verified: all 4, exactly), proving the store adds new products to a narrow per-set collection immediately but lags on curating them into the broad `pokemon` collection. There is no practical way to enumerate "which per-expansion collection is new this week" without an extra discovery request per set (and the store has 14+ of these narrow collections — not worth a request each). Fetching the full `/products.json` catalogue is the only single cheap request that is guaranteed complete and current. This is exactly the failure mode this project exists to avoid (missing a hot pre-order because it wasn't in the "expected" listing yet), so the extra request is justified.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` and `GET /products.json?limit=250&page=N` (`N` starting at 1).

- `limit=250` is Shopify's documented hard cap for this endpoint.
- **Stop condition:** the `products` array in the response is empty (`len(data["products"]) == 0`).
- Confirmed empirically: `pokemon` page 2 → 0 products; `one-piece` page 2 → 0 products; full catalogue page 2 → 0 products. All three listings fit in a single page today. The `while True` / empty-response stop condition handles future catalogue growth automatically — no hardcoded page count.

## Request budget

- **Listings to fetch per run:** 3 — `collections/pokemon` (1 page), `collections/one-piece` (1 page), `products.json` full catalogue (1 page). This is the minimal set that gives full, current Pokémon/One Piece coverage (see justification above).
- **Max page size used:** `limit=250` — the real Shopify cap for `products.json`/`collections/<handle>/products.json`; confirmed by empty page 2 on all three listings (145, 73, and 35 items respectively, all under the cap).
- **Estimated requests per run:** **3** = 1 (`pokemon`) + 1 (`one-piece`) + 1 (full catalogue). No discovery request needed — the two collection handles are static/hardcoded (found via a one-time, recon-only `collections.json` inspection), not re-discovered every run.
- **Redundant listings dropped:**
  - `collections/nouveautes` ("new releases", 9 items) — considered as a cheap way to catch new pre-orders, but it is **itself incomplete**: it contained the `ME05` *Display*/*Bundle*/*Tripack* but not the `ME05` *ETB*, and contained `ME03`/`ME04` items inconsistently. It cannot be trusted as a substitute for the full catalogue, and everything genuinely new that it does contain is already in the full catalogue. Dropped as redundant + unreliable.
  - The ~14 per-expansion collections (`nuit-noire`, `chaos-ascendant`, `ordre-parfait`, `couronne-stellaire`, `etincelles-deferlantes`, `evolutions-prismatiques`, `fable-nebuleuse`, `flamme-blanche-foudre-noire`, `flamme-fantasmagorique`, `heros-transcendants`, `mascarade-crepusculaire`, `mega-evolution`, `rivalites-destinees`, `aventures-ensemble`) — these are the *freshest* source (see above) but fetching all of them every run costs 14+ extra requests for a benefit the single full-catalogue request already provides (at the cost of needing a small classifier — see Field mapping). Not fetched individually.
  - `collections/cartes-a-lunite` ("singles", Pokémon/One Piece single cards) — checked, currently **0 products** (empty collection at recon time). Not fetched; if the store starts stocking singles this would need to be added, but there is nothing to miss today.
  - `collections.json` itself — only needed once, at recon time, to discover the `pokemon`/`one-piece` handles (which are now hardcoded in the scraper). Not fetched per run.
- **Dedup note:** the two collection handles are hardcoded (no dynamic discovery, so no href-dedup step is needed). Within `fetch()`, however, the **same product id can appear in more than one of the 3 listings** (any `pokemon`/`one-piece` item is by definition also in the full catalogue). Build a `dict[str, Product]` keyed by id, populate from the two collections first (their `category` is authoritative/site-curated), then fill in from the full catalogue **only for ids not already present** (`by_id.setdefault(id, product)`), applying the classifier described below to those gap-fill items only.

## Product container

Not applicable (JSON API, no HTML container). Iterate `data["products"]` (a flat list) from each of the 3 listings.

## Field mapping

Endpoint shape (abridged, one product — identical shape for `/products.json` and `/collections/<handle>/products.json`):

```json
{
  "products": [
    {
      "id": 16097072447823,
      "title": "Display ME05 - Nuit Noire - FR",
      "handle": "display-me05-nuit-noire-fr",
      "body_html": "<p>Magnifique Display Pokémon Méga Evolution Nuit Noire</p><p><strong>Ce produit est en précommande et sera disponible le 17/07/2026. </strong></p>...",
      "product_type": "Display",
      "tags": [],
      "variants": [{"id": 58631, "available": true, "price": "216.00"}],
      "images": [{"src": "https://cdn.shopify.com/s/files/.../DisplayME05.png?v=..."}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"16097072447823"` | Numeric Shopify product id — globally unique, immutable, stable across collections and the full catalogue. |
| `name`        | `product["title"].strip()` | `"Display ME05 - Nuit Noire - FR"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://derivegeek.fr/products/display-me05-nuit-noire-fr"` | |
| `price`       | `f"{variants[0]['price']} €"` if `variants[0].get("price")` else `None` | `"216.00 €"` | Decimal string, no currency symbol; append `" €"`. No true "no price yet" case observed — every product carries a price even while pending pre-order. |
| `release`     | regex on `body_html`: `r"disponible le\s*(\d{2}/\d{2}/\d{4})"` (case-insensitive) | `"17/07/2026"` | Present on 34/40 pre-order items observed. **Not always present** — 6 counter-examples use free text instead of a date (`"sera disponible le début septembre"`, `"fin-septembre"`, `"Sortie le 20/06"` with no year). Treat as optional; fall back to `None` when the date regex misses. |
| `availability`| derived — see Availability mapping below | `PREORDER` | Use `body_html` (pre-order sentence) + `variants[0]["available"]`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0831/9654/3311/files/BundleME05.png?v=1778592058"` | Already an absolute `https://cdn.shopify.com/...` URL — no `self.absolute()` needed (harmless if applied). |
| `category`    | `"Pokémon"` / `"One Piece"` if sourced from the matching collection; otherwise the classifier result (`"Pokémon"` / `"One Piece"` / `""`) for full-catalogue-only items — see classifier below | `"Pokémon"` | **Do not** use `product_type` for game — it holds the product *shape* (`"Display"`, `"ETB"`, `"Coffret"`, `"Tripack"`, `"Bundle"`, …), not the game. |

### Classifier for full-catalogue-only items (gap-fill; do NOT apply to items already sourced from a collection)

Central engine filtering (`scraper.filters.is_target` / `detect_game`) matches `name + category` against the literal substrings `"pokemon"`/`"pokémon"` and `"one piece"`/`"one-piece"` (accent-insensitive). At recon time, **90 of 145** full-catalogue product titles contained *none* of these literal substrings (nor did their `handle`/`tags`) — mostly Pokémon items named only with French expansion names / internal set codes. Of those, most are already correctly covered via `collections/pokemon`/`collections/one-piece` membership; only the **residual items present solely in the full catalogue** need a best-effort classifier so they aren't silently dropped. Validated against the fixture: 12 such residual items existed, and the rules below correctly resolved 11 of them (Pokémon x8, One Piece x2 — the One Piece ones already had a literal "One Piece" in the title so didn't strictly need it) and safely left 1 (`"Pack Display+"`, genuinely ambiguous — no game signal at all) unclassified (falls to `category=""`, `game=OTHER`, silently dropped by the central filter — the safe default).

```python
import re, unicodedata

def _normalize(s: str) -> str:
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode("ascii").lower()

POKEMON_WORD_RE = re.compile(
    r"pok[ée]mon|\betb\b|dresseur d.?elite|elite trainer|pokebox|\bupc\b",
    re.IGNORECASE,
)
POKEMON_CODE_RE = re.compile(r"\bME\d|\bEV\d", re.IGNORECASE)  # ME01..ME05, EV1..EV10.5 (Mega Evolution / Ecarlate-Violet era set codes)
POKEMON_EXPANSION_STEMS = [
    "nuit noire", "chaos ascendant", "equilibre parfait", "couronne stellaire",
    "etincelles deferlantes", "prismatique", "fable nebuleuse", "flamme blanche",
    "foudre noire", "fantasmagorique", "transcendant", "crepusculaire",
    "mega evolution", "mega-evolution", "destinee", "aventures ensemble",
    "ecarlate et violet",
]  # from collections.json expansion-collection titles; extend as new sets launch

ONEPIECE_WORD_RE = re.compile(r"one[\s-]?piece", re.IGNORECASE)
ONEPIECE_CODE_RE = re.compile(r"\bOP\d{1,2}\b|\bPRB\d{1,2}\b|\bST\d{1,2}\b", re.IGNORECASE)  # OP01-15, PRB01-02, ST-decks
ONEPIECE_EB_FALLBACK_RE = re.compile(r"\bEB\d{1,2}\b", re.IGNORECASE)  # last resort only — see collision warning below

def classify(title: str) -> str:
    norm = _normalize(title)
    if POKEMON_WORD_RE.search(title) or POKEMON_CODE_RE.search(title) or any(s in norm for s in POKEMON_EXPANSION_STEMS):
        return "Pokémon"
    if ONEPIECE_WORD_RE.search(title) or ONEPIECE_CODE_RE.search(title):
        return "One Piece"
    if ONEPIECE_EB_FALLBACK_RE.search(title):
        return "One Piece"
    return ""
```

**Collision warning:** `EB<digits>` is ambiguous on this store — it's used both for One Piece "Extra Booster" set codes (`EB01`-`EB09`, e.g. `"Display OP15-EB04 - EN"`) **and** at least once for a Pokémon item referring to itself with the same internal numbering (`"Coffret Dresseur D'Elite V2 - ETB Evolution Céleste - EB07 - FR"` — this is Pokémon, disambiguated by `"ETB"`/`"Dresseur d'Elite"` which are checked *first*). That's why the Pokémon checks run before the One Piece checks, and `EB<digits>` alone is the last-resort One Piece signal, checked only if nothing else matched. This one confirmed collision case is already correctly handled in the fixture because it's disambiguated by the Pokémon-specific `ETB` signal; it is flagged here so the implementer understands why the check order matters, not because it's currently mis-firing.

## Availability mapping

Two independent signals per product, both read from `/products.json`-shaped data:

1. **Pre-order sentence in `body_html`**: `re.search(r"produit est en pr[ée]commande", body_html, re.IGNORECASE)` — present or absent.
2. **`variants[0]["available"]`** — the "orderable now?" boolean.

| Condition | Availability |
|-----------|-------------|
| Pre-order sentence present **and** `available == True` | `PREORDER` (open — orderable now, has a real price) |
| Pre-order sentence present **and** `available == False` | `COMING_SOON` (announced, not yet orderable — same price already shown) |
| No pre-order sentence **and** `available == True` | `IN_STOCK` |
| No pre-order sentence **and** `available == False` | `OUT_OF_STOCK` |

Observed on `fixtures/derivegeek_products.json` (145 products): `(has_preorder_text, available)` → count: `(False, True)`→17 IN_STOCK, `(True, True)`→9 PREORDER, `(True, False)`→31 COMING_SOON, `(False, False)`→88 OUT_OF_STOCK.

Concrete validated examples:

- **PREORDER (open):** `"Bundle 6 boosters - ME05 Nuit Noire - FR"` (id `16097137492303`) — price `39.90 €`, `available=true`, body contains *"Ce produit est en précommande et sera disponible le 17/07/2026."*
- **COMING_SOON (pending):** `"Coffret Dresseur d'Elite - ME05 Nuit Noire - ETB-FR"` (id `16097071137103`) — price `64.90 €`, `available=false`, **the exact same pre-order sentence and release date** as the PREORDER example above. This is the textbook pending-vs-open pair the engine's `PREORDER_OPEN` event depends on: same product family, same announced release date, only `available` differs.
- **IN_STOCK:** `"One Piece Display - OP13 Carrying on his will - US"` (id `16196640244047`) — price `360.00 €`, `available=true`, no pre-order sentence in `body_html`.
- **OUT_OF_STOCK:** `"Display OP15-EB04 - EN"` (id `16094294540623`) — price `144.90 €`, `available=false`, no pre-order sentence in `body_html`.

```python
@staticmethod
def _availability(has_preorder_text: bool, available: bool) -> Availability:
    if has_preorder_text:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

**Orderability signal:** `variants[0]["available"]` (a plain Shopify inventory boolean here — there is no separate pre-order app tag on this store; the pre-order *status* comes entirely from the `body_html` sentence, and the pre-order *orderability* comes entirely from `available`).

> ⚠️ Reserve `PREORDER` for the `available=true` case only. The `COMING_SOON`/`PREORDER` pair above (same product family, same release date, differing only by `available`) is exactly the transition the engine's `PREORDER_OPEN` event fires on — collapsing both into `PREORDER` would mean the event never fires when a pending pre-order opens.

## Implementation notes / gotchas

1. **Non-JSON `200` responses observed intermittently.** During recon, `/products.json` and `/collections/<handle>/products.json` occasionally returned a generic Shopify "Something went wrong" HTML page — usually as `HTTP 503` (retried automatically by `HttpClient`'s `Retry(status_forcelist=(429,500,502,503,504))`), but **at least once as `HTTP 200`** with the same HTML body instead of JSON (this bypasses `resp.raise_for_status()` and status-code retries entirely, since 200 doesn't raise). Spacing requests ~4s apart eliminated the problem in testing (project's default `RATE_LIMIT_DELAY=1.0` may not always be enough for this store specifically). **Implementation requirement:** wrap `json.loads(...)` in a `try/except json.JSONDecodeError`, log a warning, and return no products from that call rather than crashing — the per-site exception handling in `runner.py` will then just skip this run for `derivegeek` and retry cleanly 5 minutes later. Do not let a transient HTML error page propagate as an unhandled exception with a confusing traceback.

2. **`product_type` is the product *shape*, not the game.** Values seen: `Display`, `Coffret`, `Tournoi`, `ETB`, `Tripack`, `Bundle`, `Duopack`, `Blister`, `Deck`, `Double pack`, `Pokebox`, `Mini tin`, `Trove pack`, `Top loader`, `Playmat`, and `""`. Useful as-is for `CARD_KEYWORDS`/deal-detection matching (it already contains words like "Display"/"ETB"/"Bundle"), but never use it to decide Pokémon vs. One Piece — use collection origin or the classifier instead (see Field mapping).

3. **Tags are sparse and unreliable for classification.** Only 6 distinct tags exist across the whole catalogue (`Collection`, `Carte`, `Pokemon`, `Game`, `one Piece`, `TCG`), and only 20/145 products carry the `Pokemon` tag, 1/145 carries `one Piece`. No pre-order/precommande tag exists at all — pre-order status must come from `body_html` text (see Availability mapping), not tags.

4. **Tournament/event listings pass the central keyword filter when their name says "Pokemon"/"One Piece" literally.** E.g. `"Pokemon TCG CUP 23-05-2026"` and `"Tournoi Pokémon 27/02/2025"` are store events (avant-première nights, leagues), not sealed products, sitting in the same `/products.json` catalogue. Most are caught by the central `EXCLUDE_KEYWORDS=["tournoi", ...]` (e.g. anything titled `"Tournois ..."`), but a few (`"Pokemon TCG CUP ..."`, `"Defi de Ligue ..."`) don't contain "tournoi" and would slip through as tracked "new Pokémon products" today — this is a pre-existing gap in the project's central `config.EXCLUDE_KEYWORDS`, not something this scraper can or should fix (it's not site-specific). Flagging for awareness; consider adding `"cup"`/`"defi de ligue"` to the global `EXCLUDE_KEYWORDS` if these events start generating noisy alerts (a `config.py` change, out of scope for this spec/scraper).

5. **One product has multiple variants** (`"Deck débutant One Piece ST23 - ST28"`, 6 colour variants, all identical price/availability) — safe to just use `variants[0]`, as done throughout. No other product in the catalogue has more than one variant.

6. **`image_url` is already absolute** (`https://cdn.shopify.com/...`) for every product observed — `self.absolute()` is a no-op here but harmless to apply for consistency with other sites.

7. **Currency:** French store, prices in EUR; append `" €"` to the raw decimal string as done on `ludisphere`/`outpost`.

8. **Encoding:** responses are UTF-8 JSON (`content-type: application/json; charset=utf-8`); no ISO-8859-1 concerns like UltraJeux.

9. **No anti-bot challenge/CAPTCHA observed** beyond the intermittent error page in gotcha #1 — `server: cloudflare` is present at the edge but does not block a standard `requests`/Firefox UA.

## Suggested skeleton

```python
from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(r"disponible le\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
PREORDER_TEXT_RE = re.compile(r"produit est en pr[ée]commande", re.IGNORECASE)

POKEMON_WORD_RE = re.compile(
    r"pok[ée]mon|\betb\b|dresseur d.?elite|elite trainer|pokebox|\bupc\b", re.IGNORECASE
)
POKEMON_CODE_RE = re.compile(r"\bME\d|\bEV\d", re.IGNORECASE)
POKEMON_EXPANSION_STEMS = [
    "nuit noire", "chaos ascendant", "equilibre parfait", "couronne stellaire",
    "etincelles deferlantes", "prismatique", "fable nebuleuse", "flamme blanche",
    "foudre noire", "fantasmagorique", "transcendant", "crepusculaire",
    "mega evolution", "mega-evolution", "destinee", "aventures ensemble",
    "ecarlate et violet",
]
ONEPIECE_WORD_RE = re.compile(r"one[\s-]?piece", re.IGNORECASE)
ONEPIECE_CODE_RE = re.compile(r"\bOP\d{1,2}\b|\bPRB\d{1,2}\b|\bST\d{1,2}\b", re.IGNORECASE)
ONEPIECE_EB_FALLBACK_RE = re.compile(r"\bEB\d{1,2}\b", re.IGNORECASE)

logger = logging.getLogger(__name__)


def _normalize(s: str) -> str:
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode("ascii").lower()


def _classify(title: str) -> str:
    norm = _normalize(title)
    if POKEMON_WORD_RE.search(title) or POKEMON_CODE_RE.search(title) or any(
        s in norm for s in POKEMON_EXPANSION_STEMS
    ):
        return "Pokémon"
    if ONEPIECE_WORD_RE.search(title) or ONEPIECE_CODE_RE.search(title):
        return "One Piece"
    if ONEPIECE_EB_FALLBACK_RE.search(title):
        return "One Piece"
    return ""


@register
class DeriveGeek(BaseScraper):
    name = "derivegeek"
    base_url = "https://derivegeek.fr"

    # (collection_handle, forced_category) — fetched first, authoritative category.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}

        for handle, category in self._collections:
            for p in self._scrape_listing(f"{self.base_url}/collections/{handle}/products.json"):
                product = self._parse_product(p, forced_category=category)
                if product is not None:
                    by_id[product.id] = product

        # Full catalogue: gap-fill only — never overwrite a collection-sourced product.
        for p in self._scrape_listing(f"{self.base_url}/products.json"):
            pid = str(p.get("id", ""))
            if not pid or pid in by_id:
                continue
            product = self._parse_product(p, forced_category=_classify(p.get("title", "")))
            if product is not None:
                by_id[pid] = product

        yield from by_id.values()

    def _scrape_listing(self, base_url: str) -> Iterable[dict]:
        page = 1
        while True:
            url = f"{base_url}?limit=250&page={page}"
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                # Store intermittently returns an HTML error page with HTTP 200.
                logger.warning("Non-JSON response from %s", url)
                break
            products = data.get("products", [])
            if not products:
                break
            yield from products
            page += 1

    def _parse_product(self, p: dict, forced_category: str) -> Product | None:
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

        body = p.get("body_html", "")
        has_preorder_text = bool(PREORDER_TEXT_RE.search(body))
        m = RELEASE_RE.search(body)
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=p.get("title", "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(has_preorder_text, available),
            image_url=image_url,
            category=forced_category,
        )

    @staticmethod
    def _availability(has_preorder_text: bool, available: bool) -> Availability:
        if has_preorder_text:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"derivegeek"` to `SITES` in `config.py`
- [ ] Write `sites/derivegeek.py` per the field mapping, classifier, and skeleton above — remember the by-id merge order (collections first/authoritative, full catalogue gap-fills only via `setdefault`-style logic)
- [ ] Handle `json.JSONDecodeError` defensively per gotcha #1 (non-JSON `200` response) — log and yield nothing from that call rather than raising
- [ ] Add `tests/test_derivegeek.py` asserting parse of `fixtures/derivegeek_pokemon.json`, `fixtures/derivegeek_one_piece.json`, and `fixtures/derivegeek_products.json` (load with `json.loads(Path(...).read_text())`, call `_parse_product()`/`_classify()` directly — no HTML/BeautifulSoup involved). Include a test for the PREORDER vs COMING_SOON pair (ids `16097137492303` vs `16097071137103`) to lock in the pending/open distinction.
- [ ] Verify: `.venv/bin/python run.py --site derivegeek --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable (`available=false` + pre-order sentence) -> `COMING_SOON`, open/orderable (`available=true` + pre-order sentence) -> `PREORDER`
- [ ] Confirm the per-run request count matches the Request budget: **3 requests** (`collections/pokemon` + `collections/one-piece` + full `products.json`, each `limit=250`, each 1 page), no per-expansion-collection fetches, no `collections/nouveautes` fetch (redundant + unreliable, dropped)

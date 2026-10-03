# Site spec: onepiece-cards

> **Update 2026-10-03 (coverage audit):** the 8 collections below miss the shop's French
> products. `cartes-francaises` (11 products: ST-23→28 FR starter decks, OP09/OP10/OP11/
> PRB01 FR blisters, DP07) is listed in none of them, so it is now read as a 9th
> "released" collection (**9 requests/run**, tracked 137 → 148). It holds sealed product
> only, no singles. Its items are tagged `FR`, now read into `language = "fr"` alongside
> the existing `jap`/`eng` tags.

- **Base URL:** https://onepiece-cards.com (Shopify store; `www.` subdomain does not
  resolve — `curl` to `https://www.onepiece-cards.com/` returned `000`/connect failure,
  use the bare domain). Canonical shop domain per `/meta.json` is `carteonepiece.fr`
  ("Boutique Carte One Piece", Lyon, FR) — `onepiece-cards.com` is a secondary domain on
  the same Shopify shop (`cartes-one-piece.myshopify.com`) and serves identical data, so
  either works; the recon used `onepiece-cards.com` as given.
- **Listing URL(s):** Shopify `products.json` endpoint on four sealed-goods collections
  plus two pre-order collections (see Request budget):
  - `https://onepiece-cards.com/collections/bientot-en-precommande/products.json?limit=250`
  - `https://onepiece-cards.com/collections/precommandes-en-cours/products.json?limit=250`
  - `https://onepiece-cards.com/collections/displays-et-boosters-eng/products.json?limit=250`
  - `https://onepiece-cards.com/collections/displays-et-boosters-jap/products.json?limit=250`
  - `https://onepiece-cards.com/collections/starter-decks-eng/products.json?limit=250`
  - `https://onepiece-cards.com/collections/starter-decks-jap/products.json?limit=250`
  - `https://onepiece-cards.com/collections/card-collection/products.json?limit=250`
  - `https://onepiece-cards.com/collections/premium-card-collection-et-cartes-promotionnelles/products.json?limit=250`
- **Rendering:** JSON API — standard Shopify `/collections/<handle>/products.json`.
  Homepage HTML (`fixtures/onepiece-cards.html`) is server-rendered Liquid but carries no
  useful product grid (it's mostly menu/theme chrome); the JSON endpoint is strictly
  better and is what this spec uses. `fixtures/onepiece-cards.json` is the saved response
  for `displays-et-boosters-eng` (47 products), used to validate selectors below.
- **robots.txt / rate limits:** Standard Shopify robots.txt (`/robots.txt`), no crawl-delay
  directive. Blocks admin/cart/checkout/`recommendations` paths — none of which this spec
  touches. `products.json` is explicitly allowed (Shopify's own agents.md at
  `https://carteonepiece.fr/agents.md` even recommends structured catalog access over
  HTML scraping). No special rate-limit hints; treat like any other Shopify site (~1
  req/s is safe, and this plan makes far fewer requests than that per run).
- **Games covered & how distinguished:** **One Piece only.** Every product's tags include
  `"One Piece"` and the shop is a dedicated One Piece TCG retailer (confirmed: no
  `pokemon`/`pokémon` string anywhere in the homepage HTML or in the sampled product
  `product_type`s). One other TCG brand (Dragon Ball Super Fusion World) has its own
  collection but is out of scope (not Pokémon/One Piece) and is not fetched here. Do
  **not** set `game_hint` on the scraper — the store's collection list shows it isn't a
  single-game-only catalogue at the platform level (has the DBS collection too), so let
  the central `GAME_KEYWORDS` detection (which will reliably read "One Piece" from every
  product's name/tags) do the work rather than forcing a hint.

## Pagination
None needed for the chosen listings — each of the 8 collections has well under 250
products (largest sampled is 47), so a single `?limit=250` request per collection
returns everything. If a collection ever exceeds 250, Shopify's `products.json` supports
`&page=N` (1-indexed); stop when a page returns an empty `products` array. Do **not**
paginate `/collections/all/products.json` — see Request budget below (it was checked and
has 2000+ products, almost entirely toploader/graded singles, not sealed goods).

## Request budget
- **Listings to fetch per run:** the 8 collections listed above — 2 pre-order-tracking
  collections (the site's own curated "coming soon" / "open" pre-order feeds) + 6
  "released sealed goods" collections that a pre-order item graduates into once it ships
  (boosters/displays ENG+JAP, starter decks ENG+JAP, premium card collection ENG+JAP).
- **Max page size used:** `limit=250` (Shopify's documented per-page cap for
  `products.json`). Every chosen collection fits in one page at this cap (largest
  observed: 47 products in `displays-et-boosters-eng`).
- **Estimated requests per run:** **8** — one request per collection, one page each
  (8 listings × 1 page, no discovery request needed since collection handles are static
  and hand-picked from recon, not crawled at runtime).
- **Redundant listings dropped:**
  - `/collections/all/products.json` — checked directly: `/meta.json` reports
    `published_products_count: 2348`, and paging through `all/products.json` confirmed
    8+ full pages of 250. The overwhelming majority are single cards (raw/graded), which
    this project doesn't target and which would balloon the request count from 8 to 10+
    just for one listing, for zero coverage gain on the pre-order/sealed-goods target.
  - Per-set collections (e.g. `romance-dawn-op01-eng`, `two-legends-op08-jap`, one per
    set × ENG/JAP) — dropped because every item in them is already reachable through the
    broader type collections above (`displays-et-boosters-*`, `starter-decks-*`); scraping
    both would just double-fetch the same products under a different collection handle.
  - `sortie-12-juin-2026` (and similarly-named date/set "release day" collections) —
    these are one-off curated bundles for a specific release date; every product in the
    sample (`fixtures` check) was already present in `displays-et-boosters-eng` / JAP or
    `starter-decks-eng`. Dropped as redundant; also fragile to hardcode since the handle
    changes with each new set's release date.
  - `accessoires-*`, `sleeves-*`, `figurines-one-piece`, `tapis-de-jeu-one-piece`,
    `card-cases-boites-de-rangement`, `portfolio-classeur` — non-card accessories, not
    "new releases/pre-orders" of the TCG product itself; out of scope for this tracker.
- **Dedup note:** not applicable here — collection handles are hardcoded from recon
  (a small fixed list), not discovered from a nav page at runtime, so there is no
  duplicate-href risk to dedupe.

## Product container
No HTML container — each request returns `{"products": [...]}`; iterate the list
directly. `products.json` on `displays-et-boosters-eng` returned **47 products** in the
fixture (`fixtures/onepiece-cards.json`).

## Field mapping
(All fields read from the Shopify product JSON object `p`; price/availability come from
`p["variants"][0]` — every sampled product has exactly one variant, "Default Title".)

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(p["id"])`  | `"15383690051849"` | Shopify's numeric product id — stable & unique. |
| name          | `p["title"]`    | `"Devil Fruits Collection Vol.3 [DF-03] – Ope Ope no Mi – One Piece TCG (ENG)"` | |
| url           | `f"{base_url}/products/{p['handle']}"` | `"https://onepiece-cards.com/products/df-03-devil-fruits-collection-vol-3-flame-flame-fruit-op08"` | already absolute; `self.absolute()` is a no-op but fine to wrap. |
| price         | `variant["price"]` formatted as `f"{price} €"` | `"39.00 €"` | Shop currency is EUR (`/meta.json`: `"currency":"EUR"`, `"money_format":"€{{amount_with_comma_separator}}"`). No "coming soon" wording — items always carry a numeric price even pre-release; use **collection membership**, not price, to detect COMING_SOON (see below). |
| release       | none reliably present | — | No structured release-date field in `products.json`; leave `None`. (`created_at`/`published_at` exist but reflect when the *listing* was created, not the card set's street date — don't misuse as `release`.) |
| availability  | derived from **which collection the product came from** + `variant["available"]` | `PREORDER` | mapping rules below |
| image_url     | `p["images"][0]["src"]` if `p["images"]` else `None` | `"https://cdn.shopify.com/s/files/1/0689/5475/1241/files/146515-Photoroom.png?v=1760705710"` | |
| category      | `p["product_type"] or None`, else fall back to a type-ish tag (`Display`/`Booster`/`Starter deck`/`Card sleeves`/`Boîte de rangement`) if present in `p["tags"]` | `"Carte"` | `product_type` is often generic (`"Carte"`) or empty; tags are more descriptive (`"Display"`, `"Booster"`, `"Starter deck"`) — prefer a matched type tag when `product_type` is empty/unhelpful. Either way "One Piece" is always in `p["tags"]`, so game detection (`GAME_KEYWORDS`) still works even off `category` alone. |

## Availability mapping
Because the site itself curates two dedicated pre-order collections, use **collection
provenance** as the primary signal — it is stronger and more explicit than any wording
heuristic, and it directly matches the framework's COMING_SOON/PREORDER split:

- Product fetched from `bientot-en-precommande` -> `Availability.COMING_SOON`
  (pre-order **announced but not yet orderable** — the site's own "upcoming pre-order" bucket).
- Product fetched from `precommandes-en-cours` -> `Availability.PREORDER`
  (pre-order **open, orderable now** — the site's own "pre-order in progress" bucket).
  As a safety net, if `variant["available"]` is `False` for an item found here, treat it
  as `COMING_SOON` instead (defensive: don't claim PREORDER if Shopify itself reports the
  variant unpurchasable).
- Product fetched from any of the six "released sealed goods" collections
  (`displays-et-boosters-*`, `starter-decks-*`, `card-collection`,
  `premium-card-collection-et-cartes-promotionnelles`) with `variant["available"] is True`
  -> `Availability.IN_STOCK`.
- Same collections with `variant["available"] is False` -> `Availability.OUT_OF_STOCK`.
  (Verified real signal, not a guess: in the fixture only **1 of 47** products in
  `displays-et-boosters-eng` has `available: true` — most older sets are genuinely sold
  out at retail, e.g. `OP01 Display box … Romance Dawn` is `available: false`.)
- A product appearing in **more than one** fetched collection (possible if the site
  double-lists something) — prefer the pre-order collections' signal over the
  released-collections' signal, since PREORDER/COMING_SOON is the more specific state; in
  practice this shouldn't happen since the site removes items from the pre-order feeds
  once released.

**Orderability signal (state which field decides it):** `variant["available"]`
(a Shopify boolean) decides IN_STOCK vs OUT_OF_STOCK on the released collections, and
double-checks (but does not solely decide) PREORDER on `precommandes-en-cours`. The
COMING_SOON vs PREORDER split itself is decided by **which collection the product was
fetched from**, since the store already separates "pre-order pending" from "pre-order
open" into two distinct collections — a cleaner signal than any price/text heuristic.

> ⚠️ Both pre-order collections were **empty** at recon time (no set is currently mid
> pre-order window) — this mapping is inferred from the collections' names/purpose and
> from the `available` boolean's confirmed real-world behavior on the released
> collections, not from a live example of a pre-order product. **The implementer should
> re-check `precommandes-en-cours`/`bientot-en-precommande` for live data right before
> shipping** (or the first time either becomes non-empty) to confirm no surprises in the
> JSON shape for a still-pending item — the field names should be identical since it's
> the same `products.json` endpoint, only the collection differs.

## Implementation notes / gotchas
- **8 hardcoded collection handles, not a discovered list.** Do not crawl
  `/collections.json` at runtime to "auto-discover" One Piece collections — that risks
  silently picking up huge collections like `carte-a-lunite` (singles) or `all`. Keep the
  8 handles as a module-level constant list in the scraper, matching this spec.
  `/collections.json` was fetched purely for recon (`collections.json?limit=250` — 61
  collections total) to hand-pick this list; it is not part of the runtime request plan.
- **Every product currently has exactly one variant** ("Default Title") in the sample —
  no size/language variant fan-out to worry about (contrast with sites that have a
  "variants[0] isn't always the cheapest/right one" gotcha — not observed here, but if a
  future product has multiple variants, prefer `min(variants, key=price)` unless one is
  a specific pack size like `sites/vcollect.py`'s handling).
  See `Shopify variants[0] not always safe` note in project memory — not currently
  triggered here, but worth a defensive glance if this changes.
- **No French/English/JAP language tag confusion**: collections are already split by
  language in their handle (`-eng` / `-jap` suffix, or `card-collection` = JAP premium
  vs `premium-card-collection-et-cartes-promotionnelles` = ENG promos). `p["tags"]` also
  carries an explicit `"Eng"` or `"JAP"` tag — use it to set `Product.language` ("fr" is
  the framework default via name heuristic, but these aren't French releases, so set
  `language="en"` or `language="jp"` explicitly from the tag to avoid the
  language-heuristic defaulting them to French; see `Import regex missing Korean` /
  language-hint precedent in project memory, though a per-tag override here is simpler
  than a whole-site `language_hint` since ENG and JAP are mixed across these 8 listings).
- **Price has no "coming soon" placeholder wording** — unlike UltraJeux's "Prix Bientôt
  Disponible", every product here always has a numeric `variant["price"]`, even ones
  that are `COMING_SOON`/`OUT_OF_STOCK`. Don't use price presence/absence as an
  availability signal on this site — use collection provenance + `available` per the
  mapping above.
- **Domain choice**: use `https://onepiece-cards.com` as `base_url` (per the task); do
  not use `www.onepiece-cards.com` (DNS/connect failure) or switch to `carteonepiece.fr`
  unless `onepiece-cards.com` later breaks — they're the same Shopify shop today.
- Standard Shopify JSON — no auth, no anti-bot friction observed (plain `curl` with a
  desktop UA succeeded on every request during recon).

## Suggested skeleton
```python
from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

# (collection_handle, availability_kind) — availability_kind is "coming_soon",
# "preorder", or "released" (released collections use variant["available"] to
# split IN_STOCK / OUT_OF_STOCK).
_COLLECTIONS = [
    ("bientot-en-precommande", "coming_soon"),
    ("precommandes-en-cours", "preorder"),
    ("displays-et-boosters-eng", "released"),
    ("displays-et-boosters-jap", "released"),
    ("starter-decks-eng", "released"),
    ("starter-decks-jap", "released"),
    ("card-collection", "released"),
    ("premium-card-collection-et-cartes-promotionnelles", "released"),
]


@register
class OnePieceCards(BaseScraper):
    name = "onepiece-cards"
    base_url = "https://onepiece-cards.com"

    def fetch(self) -> Iterable[Product]:
        for handle, kind in _COLLECTIONS:
            url = f"{self.base_url}/collections/{handle}/products.json?limit=250"
            data = self.http.get_json(url)  # scraper/http.py:HttpClient.get_json
            for p in data.get("products", []):
                product = self._parse_product(p, kind)
                if product is not None:
                    yield product

    def _parse_product(self, p: dict, kind: str) -> Product | None:
        variants = p.get("variants") or []
        if not variants:
            return None
        variant = variants[0]
        available = bool(variant.get("available"))

        if kind == "coming_soon":
            availability = Availability.COMING_SOON
        elif kind == "preorder":
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:  # released
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

        tags = p.get("tags", [])
        language = "jp" if "JAP" in tags else "en" if "Eng" in tags else None
        image_url = p["images"][0]["src"] if p.get("images") else None

        return Product(
            id=str(p["id"]),
            name=p["title"],
            url=self.absolute(f"/products/{p['handle']}"),
            price=f"{variant['price']} €" if variant.get("price") else None,
            release=None,
            availability=availability,
            image_url=image_url,
            category=p.get("product_type") or "",
            language=language,
        )
```
`self.http.get_json(url)` is the shared JSON-fetch helper (`scraper/http.py`); `sites/parkage.py` uses `json.loads(self.get(url))` instead — either works, prefer `self.http.get_json` if available on the `HttpClient` used elsewhere in `sites/`.

## Ready-to-go checklist for the implementation agent
- [ ] Add "onepiece-cards" to SITES in config.py
- [ ] Write sites/onepiece-cards.py per field mapping above
- [ ] Add tests/test_onepiece-cards.py asserting parse of fixtures/onepiece-cards.json
- [ ] Verify: `.venv/bin/python run.py --site onepiece-cards --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Before shipping, re-fetch `bientot-en-precommande`/`precommandes-en-cours` to
      confirm a live pre-order item's JSON shape matches this spec (both were empty at
      recon time — see the availability-mapping warning above)
- [ ] Confirm the per-run request count matches the Request budget (8 requests, one
      page each at `limit=250`, no duplicate/redundant fetches — no `/collections/all`,
      no per-set collections)

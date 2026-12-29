# Site spec: boostrclub

- **Base URL:** https://boostrclub.com (**not** `www.`: since the shop's DNS move of
  2026-12-28 its zone has no `www` record, NXDOMAIN at the authoritative servers. The
  same move left a stale DNSSEC `DS` at the registrar, so *validating* resolvers
  (1.1.1.1, 8.8.8.8) answer SERVFAIL for the whole domain; the box's own resolver does
  not validate and is unaffected. If the bare domain stops resolving too, look there.)
- **Listing URL(s):** JSON API — Shopify's built-in `products.json` endpoint per
  collection:
  - `https://boostrclub.com/collections/pokemon/products.json?limit=250`
  - `https://boostrclub.com/collections/one-piece-card-game/products.json?limit=250`
- **Rendering:** JSON API (standard Shopify storefront — every collection exposes a
  public, unauthenticated `products.json`; no headless browser needed).
- **robots.txt / rate limits:** `https://boostrclub.com/robots.txt` is a standard
  Shopify robots file. It disallows `/cart`, `/checkout`, `/account`, `/recommendations/
  products`, `/collections/*sort_by*`, filter/pagination "crawl trap" params, etc. —
  none of that applies to the plain `products.json` request used here. No explicit rate
  limit is stated; be polite (this plan is 2 requests/run). Note: the file also
  advertises an "agents should use UCP/MCP" cart/checkout API for AI shopping assistants
  — irrelevant here since this scraper only reads public catalogue JSON, never carts or
  checks out.
- **Games covered & how distinguished:** the site has one Shopify collection per game —
  `collections/pokemon` (45 products in the fixture) and `collections/one-piece-card-game`
  (12 products in the fixture). Each request is already scoped to one game, so set
  `game_hint`/pass `Game.POKEMON` / `Game.ONE_PIECE` per listing (mirrors `sites/parkage.py`).

## Pagination

Shopify's `products.json?limit=N` accepts `N` up to **250** per page (the documented
Shopify storefront cap); `page=2` would be the next-page param if ever needed. Both
collections here return fewer than 250 products (45 and 12), so **no pagination is
needed** — one request per collection is the whole listing. Stop condition (if a
collection ever grows past 250): loop `page=1,2,...` until a page returns an empty
`products` array.

## Request budget

- **Listings to fetch per run:** 2 — one `products.json` call for the `pokemon`
  collection, one for the `one-piece-card-game` collection. A third collection,
  `precommandes` (18 products site-wide, across many non-TCG games), was tested and
  **dropped** — see "Redundant listings dropped" below.
- **Max page size used:** `limit=250` (the real Shopify storefront cap for
  `products.json`); both collections fit in a single page (45 and 12 products), so no
  extra pages are ever fetched in the common case.
- **Estimated requests per run:** **2** (1 listing × 2 games, no pagination — both
  collections are far under the 250 cap).
- **Redundant listings dropped:** the `precommandes` collection (handle
  `precommandes`, id `674470854995`) was fetched and compared against `pokemon` /
  `one-piece-card-game` by product id. Only **4 of its 18 products** overlap with
  `pokemon`, and **0** overlap with `one-piece-card-game` — meaning `precommandes` is a
  small curated cross-game subset, not a comprehensive pre-order feed, and most
  Pokémon/One Piece pre-orders in the fixtures are *not* in it at all. Since the
  `pokemon` and `one-piece-card-game` collections already contain every relevant product
  regardless of its pre-order/in-stock state (see Availability mapping — availability is
  derived per-product from the variant, not from collection membership), scraping
  `precommandes` in addition would add a third request per run for strictly less
  coverage than what's already fetched. Safe to drop.
- **Dedup note:** not applicable — both listing URLs are static and hardcoded
  (collection handles `pokemon` / `one-piece-card-game`), nothing is dynamically
  discovered from a nav/category page, so there is no duplicate-URL risk to guard
  against.

## Product container

Not HTML — the "container" is one element of the JSON array at `products[]` in each
`products.json` response. 45 products in `fixtures/boostrclub_pokemon.json`, 12 products
in `fixtures/boostrclub_one_piece.json` (both saved with `?limit=250`, i.e. the exact
request the scraper should make).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(product["id"])` | `"10493911335251"` | Shopify's numeric product id — stable & unique site-wide. |
| name          | `product["title"]` | `"Pokémon - Bundle ME2.5 - Héros Transcendants [FR]"` | Already includes the language tag `[FR]`/`[EN]`/`[CN]` etc. in-title. |
| url           | `f"{base_url}/products/{product['handle']}"` | `https://boostrclub.com/products/pokemon-bundle-me2-5-heros-transcendants` | Use `self.absolute("/products/" + handle)`. |
| price         | `variants[0]["price"]` (string) formatted as `f"{price} €"` | `"49.90 €"` | Every product in both fixtures has a non-null variant price (no "coming soon, no price" placeholder was observed on this site — even not-yet-orderable items show a real price; see Availability mapping, orderability is **not** derived from price). |
| release       | regex `Sortie\s*:\s*([^<]+)` against `product["body_html"]` | `"24 avril 2026"` | AI-generated marketing description; the "Sortie : …" line is present on most sealed-product listings but **absent** on accessories (Ultra Pro binders, protectors, etc.) — treat missing as `None`. Format varies: `"DD mois YYYY"`, bare `"YYYY"` (year only, no day/month), or `"–"` (dash, meaning no release date at all / accessory). |
| availability  | derived from `variants[0]["available"]` (bool) + parsed release date vs. today | `Availability.OUT_OF_STOCK` | See mapping below — this is the whole point of the site (see warning below). |
| image_url     | `product["images"][0]["src"]` | `https://cdn.shopify.com/s/files/1/1034/9376/3411/files/Pok_mon_-_Bundle_ME2.5_-_H_ros_Transcendants.webp?v=1773872333` | Guard for an empty `images` list. |
| category      | `product["product_type"]` | `"Bundle"` | Clean, single-word type per product (`Display`, `Coffret`, `Booster`, `Deck`, `Bundle`, `Mini-Tin`, `Pokébox`, `ETB Coffret Dresseur D'Elite`, `Accessoires` seen in the fixtures) — prefer this over parsing `tags` (which mixes type + language, e.g. `["Coffret", "Français"]`). |

## Availability mapping

The site has **no "Précommande"/pre-order tag** and **no price gating** — every listed
product (pre-order or not) shows a real price. The only orderability signal is the
Shopify variant's `available` boolean; whether an orderable/non-orderable item is a
**pre-order** vs. **released** is refined by comparing the parsed "Sortie : …" release
date (from `body_html`) against today:

- `variants[0]["available"] == False` **and** parsed release date is in the future (or
  unparseable/missing — treat as not-yet-released by default when the item is not
  orderable) → `Availability.COMING_SOON`
  (e.g. *"Pokémon - Bundle ME2.5 - Héros Transcendants [FR]"*, `available: False`,
  `price: 49.90`, `Sortie : 24 avril 2026` at the time of a run before that date.)
- `variants[0]["available"] == False` **and** parsed release date is in the past →
  `Availability.OUT_OF_STOCK`
  (e.g. *"One Piece - Booster Blister OP10 - Sang Royal [FR]"*, `available: False`,
  `price: 7.90`, `Sortie : 25 avril 2025` — already released, sold out.)
- `variants[0]["available"] == True` **and** parsed release date is in the future →
  `Availability.PREORDER`
  (e.g. *"Pokémon - Coffret Badges Evolitions CSV9.5C"*, `available: True`,
  `price: 39.90`, `Sortie : 31 juillet 2026`.)
- `variants[0]["available"] == True` **and** parsed release date is in the past, or
  missing/unparseable (accessories, already-released items) → `Availability.IN_STOCK`
  (e.g. *"Ultra Pro Binder Méga Dracaufeu X & Méga Dracaufeu Y"*, `available: True`,
  `Sortie : –`.)

**Orderability signal (state which field decides it):** `variants[0]["available"]`
(boolean) — this is the exact Shopify inventory flag that drives the storefront's own
"add to cart" vs. "sold out" state. It is `False` on both not-yet-open pre-orders and
released-but-sold-out items alike, which is why the release-date comparison is needed on
top of it to tell those two `False` cases apart (and likewise to tell an open pre-order
from a normal in-stock item among the `True` cases).

**Release date parsing.** French month names, case-insensitive, with accented/unaccented
variants (`février`/`fevrier`, `août`/`aout`, `décembre`/`decembre`): match
`(\d{1,2})\s+(\w+)\s+(\d{4})` first (day + month-name + year); if that fails, fall back
to a bare 4-digit year (`^\d{4}$`) and treat it as December 31 of that year (a
conservative "could still be in the future" reading for a same-year-not-yet-passed
value, and safely "in the past" for prior years); anything else (`"–"`, empty string,
`"27 Novembre 2026 (Non définitive)"` — note: this last one *does* still match the primary
regex since the extra "(Non définitive)" suffix trails the matched date) → `None`
(missing/unparseable).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Two live
> fixture examples prove this matters here: *"Pokémon - Bundle ME2.5 - Héros
> Transcendants [FR]"* has a real price (`49.90`) and a future "Sortie" date but
> `available: False` — it must map to `COMING_SOON`, not `PREORDER`, precisely because a
> real price does **not** imply orderability on this site (unlike UltraJeux, where "no
> price yet" is itself the COMING_SOON signal). Only when `available` flips to `True`
> does the same kind of listing become `PREORDER` — e.g. *"Pokémon - Coffret Badges
> Evolitions CSV9.5C"* (`available: True`, future Sortie date). That
> `COMING_SOON → PREORDER` transition (driven purely by the `available` flag flipping,
> price unchanged) is what fires `PREORDER_OPEN`.

## Implementation notes / gotchas

- **Not HTML** — `self.get(url)` returns the raw JSON text; parse with
  `json.loads(self.get(url))`, no `self.soup()` call needed (mirrors `sites/parkage.py`).
- **Price is present on everything, so it cannot be used as the orderability signal** —
  unlike UltraJeux/many other sites in this codebase, a `COMING_SOON` boostrclub listing
  still shows a real, final-looking price. Always gate on `variants[0]["available"]`,
  never on whether `price` is null (it never is, in this fixture).
- **`body_html` is AI-generated marketing copy**, not structured data — the "Sortie :"
  line is a plain-text convention the site's own product-description generator follows
  consistently across sealed products, but it is absent on accessory-type listings
  (binders, deckboxes, acrylic protectors) which have no release date at all. Guard for
  `None`.
- **Language** is embedded in the title (`[FR]`/`[EN]`/`[CN]`) and echoed in `tags`
  (`Français`/`Anglais`/`Japonais`/`Chinois`) — the existing name-based `is_french_product`
  heuristic in `scraper/filters.py` should work unmodified since titles are consistently
  bracket-tagged; no `language_hint` override is needed (this is not a whole-catalogue
  import store — French products are the default and imports are explicitly tagged, same
  pattern as UltraJeux).
- **`precommandes` collection is a curated subset, not a full pre-order feed** — see
  "Redundant listings dropped" above; do not scrape it, it would cost a request for less
  coverage than the two game collections already provide.
- One Piece and Pokémon each have their own single, unpaginated collection — no
  dynamically-discovered URLs, so the dedup warning in the general recon methodology
  does not apply here.

## Suggested skeleton

```python
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

_RELEASE_RE = re.compile(r"Sortie\s*:\s*([^<]+)")
_DATE_RE = re.compile(r"(\d{1,2})\s+(\w+)\s+(\d{4})")
_YEAR_RE = re.compile(r"^(\d{4})$")
_MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
}


def _parse_release(text: str | None) -> date | None:
    if not text:
        return None
    text = text.strip()
    m = _DATE_RE.search(text)
    if m:
        d, mon, y = m.groups()
        month = _MONTHS.get(mon.lower())
        if month:
            try:
                return date(int(y), month, int(d))
            except ValueError:
                return None
    m = _YEAR_RE.match(text)
    if m:
        return date(int(m.group(1)), 12, 31)
    return None


@register
class BoostrClub(BaseScraper):
    name = "boostrclub"
    base_url = "https://boostrclub.com"

    # (collection handle, Game) — one request per game per run.
    _LISTINGS = [
        ("pokemon", Game.POKEMON),
        ("one-piece-card-game", Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for handle, game in self._LISTINGS:
            url = f"{self.base_url}/collections/{handle}/products.json?limit=250"
            data = json.loads(self.get(url))
            for item in data.get("products", []):
                product = self._parse_item(item, game)
                if product is not None:
                    yield product

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        item_id = item.get("id")
        title = item.get("title")
        handle = item.get("handle")
        variants = item.get("variants") or []
        if not item_id or not title or not handle or not variants:
            return None

        variant = variants[0]
        price_val = variant.get("price")
        price = f"{price_val} €" if price_val else None

        m = _RELEASE_RE.search(item.get("body_html") or "")
        release_text = m.group(1).strip() if m else None
        release_date = _parse_release(release_text)

        available = bool(variant.get("available"))
        today = date.today()
        if available:
            availability = (
                Availability.PREORDER
                if release_date and release_date > today
                else Availability.IN_STOCK
            )
        else:
            availability = (
                Availability.OUT_OF_STOCK
                if release_date and release_date < today
                else Availability.COMING_SOON
            )

        images = item.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=str(item_id),
            name=title,
            url=self.absolute(f"/products/{handle}"),
            game=game,
            category=item.get("product_type") or "",
            price=price,
            release=release_text,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "boostrclub" to SITES in config.py
- [ ] Write sites/boostrclub.py per field mapping above
- [ ] Add tests/test_boostrclub.py asserting parse of `fixtures/boostrclub_pokemon.json`
      and `fixtures/boostrclub_one_piece.json` (both are `products.json` JSON responses,
      not HTML — load with `json.loads(FIXTURE.read_text())`)
- [ ] Verify: `.venv/bin/python run.py --site boostrclub --dry-run`
- [ ] Confirm pre-order states are split: `available=False` + future/unknown release ->
      COMING_SOON, `available=True` + future release -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN) — verified against the "Bundle
      ME2.5" (COMING_SOON) vs "Coffret Badges Evolitions CSV9.5C" (PREORDER) examples in
      `fixtures/boostrclub_pokemon.json`.
- [ ] Confirm the per-run request count matches the Request budget: exactly 2 requests
      (`collections/pokemon/products.json?limit=250` and
      `collections/one-piece-card-game/products.json?limit=250`), no `precommandes`
      request, no pagination (both collections fit in one page today).

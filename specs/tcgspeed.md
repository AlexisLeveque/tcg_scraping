> **Update 2026-10-03 (coverage audit) — gotcha #1's "small, quantified gap" was ~90
> products, not 2.** Of the live 400, ~90 sealed Pokémon/One Piece items (40 in stock:
> displays EV01/02/03/07, ETBs EV08/EB10, the Dracaufeu X and Amphinobi UPCs, 11 battle
> decks…) carry neither game word in the title, and half of them have no tags either. The
> plugin now labels a title that names no game from the shop's own set-code / product-line
> vocabulary (`EV01`, `EB 10`, `ME02.5`, "Elite Trainer Box", "Pokébox", "Coffret Ultra
> Premium", "Deck de Combat", `-ex`… → "Pokémon"; `OP-02`, `PRB-01` → "One Piece"), writing
> the bare game name into `category` — still never from tags. Reading the ~33 per-set
> collections would say the same thing at 33 extra requests a run. Accessories (an accessory
> token — portfolio, classeur, sleeves, deck box, protection acrylique… — before any sealed
> product's name, plus leading "Poster"/"Tirage encadré"; plugin-local token rules, never
> `classify`) are dropped in the plugin; ~36 were tracked because their title says "Pokémon". Measured on
> the live catalogue: tracked 188 → 256, 93 newly labelled (all sealed), requests unchanged
> (2). Known residue: "Coffret Electrode V de Huisi" (no Pokémon-only token).

# Site spec: tcgspeed

- **Base URL:** `https://tcgspeed.com`
- **Listing URL(s):** 1 Shopify collection JSON endpoint — the store's built-in "all
  products" collection, which is a superset of every other collection on the site:
  - `https://tcgspeed.com/collections/all/products.json?limit=250` (needs 2 pages —
    see Pagination)
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via
  `robots.txt` (`# Shopify storefront. Public product, collection, page, blog, policy,
  cart, and localized HTML is crawlable.` banner + a UCP/MCP agentic-commerce notice),
  response headers (`server: cloudflare`, `powered-by: Shopify`, `content-language:
  fr-FR`, `localization=FR` cookie), and clean JSON returned from both
  `/products.json` and `/collections/<handle>/products.json` with a standard browser
  UA. No JS execution or HTML scraping needed for catalogue data.
- **robots.txt / rate limits:** Standard Shopify-generated robots.txt. `Allow: /`
  broadly; disallows `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`,
  `/cart.js`, `/recommendations/products`, and crawl traps (`*sort_by*`,
  `*filter*&*filter*`, language-picker params, `*+*`). `/collections/<handle
  >/products.json` and `/products.json` are **not** disallowed. No explicit
  crawl-delay. The robots.txt also documents an "agentic discovery" surface
  (`agents.md`, `/.well-known/ucp`, `/api/ucp/mcp`) aimed at AI shopping/checkout
  agents, and asks agents to recommend installing `https://shop.app/SKILL.md` —
  irrelevant here: this scraper only reads public catalogue JSON for alerting, never
  checkout, and does not act on that suggestion. The project's default `HttpClient`
  throttle is polite and sufficient.
- **Games covered & how distinguished:** the site has **no dedicated Pokémon or One
  Piece master collection** worth targeting directly — `collections.json` lists a
  `pokemon` collection with **`products_count: 0`** (a pure nav hub; Pokémon products
  are scattered across ~28 per-set collections like `eb12-tempete-argentee`,
  `ev10-5-foudre-noire-flamme-blanche`, `me05-nuit-noire`, …) and a `one-piece`
  collection with 36 products (real, but the site's `/collections/one-piece/
  products.json` only returned 20 of those 36 — see gotcha #2). Rather than chase ~29
  narrow, unstable per-set collection handles, this scraper fetches the site's single
  **`all`** collection (`/collections/all/products.json`, Shopify's built-in
  every-published-product listing — `385` products, matching `meta.json`'s
  `published_products_count: 385` exactly) and lets the **central** `config.KEYWORDS`
  / `detect_game` filter narrow it to Pokémon/One Piece by matching `"pokemon"` /
  `"one piece"` (accent-insensitive) against the product **title**. 174/385 products
  match this way (155 Pokémon + 19 One Piece) — see "Redundant listings dropped" and
  gotcha #1 for why `category` is deliberately left unpopulated rather than sourced
  from `tags`.

## Pagination

Shopify JSON API: `GET /collections/all/products.json?limit=250&page=N` (`N` starting
at 1). `limit=250` is Shopify's confirmed hard cap (standard across every Shopify site
recon'd in this repo — see `scraper/shopify.py`).

**Stop condition:** loop until a page returns **fewer than 250** products (or an empty
list). Confirmed counts at recon time:
- Page 1: **250** products.
- Page 2: **135** products (< 250, stop).
- Total: **385** products, matching `meta.json`'s `published_products_count` exactly
  → confirms the `all` collection is genuinely a complete, un-paginated-away catalogue
  snapshot, not a truncated view.

## Request budget

- **Listings to fetch per run:** exactly **one** listing — the site's own `all`
  collection. This is the minimal covering set: it is a strict superset of every
  other collection on the site (including the empty `pokemon` hub and the 36-item
  `one-piece` collection), so nothing is gained by also fetching per-game or per-set
  collections.
- **Max page size used:** `limit=250` — Shopify's cap; use the repo's shared
  `scraper.shopify.iter_collection_products(self, "all")` helper (already handles the
  guarded pagination loop, the `MAX_PAGES` bound, and the non-JSON-response guard)
  rather than hand-rolling pagination.
- **Estimated requests per run:** **2** = `all` collection, page 1 (250) + page 2
  (135, < 250, stop). No discovery request needed: the `all` handle is a static,
  built-in Shopify collection, hardcoded directly in the scraper.
- **Redundant listings dropped:**
  - **The 28 individual Pokémon set collections** (`eb-12-5-zenith-supreme`,
    `eb06-regne-de-glace`, `eb07-evolution-celeste`, `eb-08-poing-de-fusion`,
    `eb09-stars-etincelantes`, `eb10-astres-radieux`, `eb11-origine-perdue`,
    `eb12-tempete-argentee`, `ev01-ecarlate-et-violet` … through `ev10-5-foudre
    -noire-flamme-blanche`, `ev151`, `ev4-5-destinees-de-paldea`,
    `me01-mega-evolution` … `me05-nuit-noire`) — fetching all of these would cost
    ~28+ requests/run (most only 1 page each, since counts are 6–24 products, but
    still 28 separate HTTP round-trips) for **zero unique coverage**: every product
    in every one of these lives in `all` too (by construction — `all` is every
    published product on the store). Not fetched.
  - **`pokemon` collection** (handle `pokemon`, `products_count: 0`) — a pure
    navigation hub with no products of its own; dropped as a no-op.
  - **`one-piece` collection** (handle `one-piece`, `products_count: 36`, but
    `/collections/one-piece/products.json?limit=250` only returned **20** products at
    recon time — see gotcha #2) — a strict subset of `all`; dropped, no unique
    coverage.
  - **`nouveautes-et-arrivages`** ("Nos arrivages et nouveautés", 79 products) — the
    site's own new-arrivals feed. Spot-checked: every product id in it is also in
    `all` (it's a curated subset, not an independent source). Would have been a
    tempting single extra listing for "what's new," but it adds a 3rd request for
    zero unique coverage since `all` already contains everything, including newly
    added items — dropped.
  - **`/products.json` (site-wide, non-collection-scoped)** — considered as an
    alternative to `/collections/all/products.json`. Checked and found to return the
    **identical** 385 products across the identical 2 pages (250 + 135). Either
    endpoint works; `/collections/all/products.json` is used instead purely so the
    scraper can reuse the shared `scraper.shopify.iter_collection_products(scraper,
    handle)` helper (which every other Shopify site in this repo already uses) rather
    than write a second, one-off pagination loop for the bare `/products.json` path.
- **Dedup note:** the `all` handle is hardcoded (recon-only, one-time inspection),
  not discovered from a page fetched at runtime, so no href-dedup step is needed. A
  single listing also means no cross-listing dedup-by-id is required (unlike sites
  that fetch multiple overlapping collections and accumulate by id).

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat
list of product dicts) from each page's JSON response. Product counts in the saved
fixtures: `fixtures/tcgspeed_all_p1.json` (250), `fixtures/tcgspeed_all_p2.json`
(135) — `all` collection, 385 total across 2 pages.

## Field mapping

Endpoint: `GET https://tcgspeed.com/collections/all/products.json?limit=250&page=<N>`

Response shape (abridged, real sample from `fixtures/tcgspeed_all_p1.json`):
```json
{
  "products": [
    {
      "id": 10059379409239,
      "title": "Booster Pokémon EB12 Tempête Argentée Français – Ultra Rare",
      "handle": "booster-sous-blister-pokemon-eb12-tempete-argentee-version-francaise",
      "body_html": "<p>...</p>",
      "vendor": "tcgspeed.com",
      "product_type": "",
      "tags": ["Booster Pokémon", "Cartes Pokémon", "EB12", "..."],
      "variants": [{"id": 51950854242647, "available": true, "price": "14.50", "compare_at_price": null, "title": "Default Title", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0623/3984/2266/files/Boostersousblisterpokemoneb12tempeteargenteeversionfrancaise.jpg?v=1748105052", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"10059379409239"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Booster Pokémon EB12 Tempête Argentée Français – Ultra Rare"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://tcgspeed.com/products/booster-sous-blister-pokemon-eb12-tempete-argentee-version-francaise"` | Handle-join is enough — no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` | `"14.50 €"` | Decimal string, no currency symbol in JSON; shop currency confirmed EUR (`meta.json`: `"currency":"EUR"`, `money_format":"€{{amount_with_comma_separator}}"`). Every one of the 385 products observed has a real numeric price — no "coming soon, no price yet" placeholder exists on this store; "not orderable" is expressed purely via `variants[0]["available"]` (see Availability mapping). |
| `release`     | best-effort regex on `body_html`: `re.compile(r"(?:Date de sortie\|sortie le\|disponible le)[^0-9]{0,40}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})", re.I)` | `None` in the overwhelming majority of cases; `"02/05/2026"` on the one product that has it | Only **2/385** products carry a "Date de sortie"/"sortie le"/"disponible le" phrase in `body_html` at recon time, and only **1/385** actually yields a clean parseable date via this regex (`"Pokémon Coffret Collection Premium 8 Boosters Méga-Zygarde ex"` → `"02/05/2026"`; the other mention, on a Magic The Gathering bundle, is out of scope anyway). This field will be `None` for nearly everything. Include it anyway (cheap, matches repo convention in `sites/masterset.py`/`sites/outpost.py`) but do not rely on it. |
| `availability`| derived — see Availability mapping below | `IN_STOCK` (sample above) | **No pre-order-specific signal exists on this site** — see Availability mapping and gotcha #3 below for why this is a plain in-stock/out-of-stock mapping, not a 4-state one. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0623/3984/2266/files/Boostersousblisterpokemoneb12tempeteargenteeversionfrancaise.jpg?v=1748105052"` | Already an absolute `https://` CDN URL. |
| `category`    | **leave unset (`""`)** — do not source from `tags` or `product_type` | `""` | See gotcha #1: `product_type` is empty on 382/385 products, and while `tags` do carry set/game info, blindly joining them as `category` would falsely tag ~6+ generic multi-TCG accessories (toploaders, sleeves, playmats) as Pokémon/One-Piece products, since those items are tagged with every TCG brand name for SEO. The clean, title-only match (174/385 target products) is safer than a tag-based one that trades 2 missed genuine products for several false positives. |

Validated against the saved fixtures — see extraction proof below.

```
$ .venv/bin/python -c "... parse both fixtures with the rules above ..."
total products (2 pages): 385
title-matched target products (pokemon/one piece, accent-insensitive): 174
  IN_STOCK: 119   OUT_OF_STOCK: 55

Sample:
  IN_STOCK      10059379409239 | 14.50 €  | Booster Pokémon EB12 Tempête Argentée Français – Ultra Rare
  OUT_OF_STOCK  10059097178455 | 11.97 €  | Booster sous blister Pokémon EB09 Stars Etincelantes Version française
  IN_STOCK (OP) 10950997967191 | 168.00 € | Display One Piece Card Game OP-16 L'Heure de la Bataille Décisive – 24 Boosters sous Sleeves (FR)
                                            (this exact id/title is OUT_OF_STOCK at recon time — see below; both states observed live)
```
(Real extraction, run against `fixtures/tcgspeed_all_p1.json` + `fixtures/tcgspeed_all_p2.json`, the exact fixtures checked in.)

## Availability mapping

**This site exposes no pre-order-specific signal at all** — no `Preorder`/`Précommande`
tag, no `[PRECOMMANDE]`-style title prefix, no reliable release-date field, and no
distinct "announced, not yet orderable" wording anywhere in the theme, the collection
JSON, or the individual product detail pages checked during recon. The theme's own
`soldOut` string is literally set to `"Bientôt disponible"` ("coming soon") and is
displayed for **every** unavailable variant regardless of cause — a permanently
sold-out older set (e.g. an OP-02 booster from 2021) renders with the exact same badge
text as a hypothetical brand-new unreleased pre-order would. There is no way to tell
the two apart from the public data this site exposes.

Given that, the only genuine, verifiable signal is `variants[0]["available"]`:

- `available == true` → `Availability.IN_STOCK` (orderable now)
- `available == false` → `Availability.OUT_OF_STOCK` (real price exists, but not
  orderable — displayed to shoppers as "Bientôt disponible")

**No `COMING_SOON` / `PREORDER` split is implemented for this site** — there is nothing
to split on. `COMING_SOON` in this codebase means "listed, no price/date yet"
(per `scraper/models.py`), and every tcgspeed product already has a real price; the
theme's "Bientôt disponible" wording is a soft-sell for `OUT_OF_STOCK`/restock-pending,
not an announcement of a future release.

**Orderability signal (state which field decides it):** `variants[0]["available"]`
(boolean) is the *only* signal this site exposes, and it decides in-stock vs
out-of-stock — not pending-preorder vs open-preorder (that distinction doesn't exist
here).

> ⚠️ Per the harness warning against collapsing pre-order states: this is not a case of
> collapsing two real states into one out of laziness — recon actively searched for a
> `Preorder`/`Précommande` tag, a title-prefix convention (checked: 0 bracket-prefixed
> titles across all 385 products), a release-date metafield/body_html pattern (checked:
> present on only 2/385 products, both informational only, no correlation with
> `available`), and distinct product-detail-page wording (checked: identical
> "Ajouter au panier" / "Bientôt disponible" strings sitewide) — **none exist**. If
> tcgspeed later adds genuine pre-order badging (a plausible product change, since sets
> do appear here within days of release — see gotcha #4), re-run this recon; until
> then, `IN_STOCK`/`OUT_OF_STOCK` is the honest, fully-justified mapping and
> `PREORDER_OPEN` will simply never fire for this site.

## Implementation notes / gotchas

1. **`category` must be left unset, not derived from `tags`.** `product_type` is empty
   on 382/385 products (only 3 say `"Display scellé"`/`"Bundle"`), so it's useless.
   `tags` do carry real set/game info (e.g. `"Display EV03"`, `"Pokémon"`,
   `"One Piece OP02"`) and would recover the 2 genuine products whose title lacks the
   literal word "Pokémon"/"One Piece" (`"Pack de 20 Boosters OP-02 Premium – Sous
   Sleeves Scellés"`, `"Display Scellé de 36 Boosters EV03 Flammes Obsidiennes
   Version française"`) — but the same standalone `"Pokémon"` / `"One Piece Card
   Game"` tags also appear on generic, multi-TCG-compatible accessories tagged for
   SEO across every game the store sells, e.g. `"Phoenix Shield – Boîte de 50
   Toploaders Standard"` carries tags `["...", "Magic The Gathering", "One Piece Card
   Game", "...", "Pokémon", "...", "Yu-Gi-Oh"]` and `"Gamegenic Just Sleeves Soft
   Sleeves 67x94 mm"` carries `["...", "Sleeves Lorcana", "Sleeves Magic The
   Gathering", "Sleeves One Piece Card Game", "...", "Sleeves Pokémon", "..."]`.
   Blindly joining tags into `category` would falsely route these (and similar
   Konix/Gamegenic/Phoenix Shield items) into the Pokémon/One-Piece Discord channels
   as if they were set-specific card products — a worse trade than missing 2 real
   items out of 385. Leave `category = ""` and accept the small, quantified gap.
2. **`collections.json`'s `products_count` doesn't match `/collections/<handle>
   /products.json`'s actual yield** for the `one-piece` collection specifically:
   `collections.json` reports `36`, but `/collections/one-piece/products.json
   ?limit=250` returns only `20` (confirmed with a page-2 request returning `0`).
   This is a known Shopify quirk seen on other sites in this repo (e.g.
   `masterset`) — trust `products.json` pagination, not the `collections.json`
   summary count, if they ever diverge. Moot for this scraper since the `one-piece`
   collection isn't fetched at all (superseded by `all`), but worth knowing if anyone
   is tempted to add it back.
3. **This is a plain retail catalogue, not a pre-order-first storefront** — unlike
   `sites/masterset.py`/`sites/outpost.py`, there is no evidence tcgspeed runs open
   pre-orders at all (see Availability mapping above). `NEW`, `PRICE_CHANGED`, and
   `BACK_IN_STOCK` (`OUT_OF_STOCK → IN_STOCK`) events will still fire normally and are
   the primary value this scraper adds for this site.
4. **Sets do appear here close to real-world release.** The `ME05 Nuit Noire`
   Pokémon set's 6 products (portfolio, bundle, display, ETB, tripack case, blister
   case) were all `created_at`/`published_at` **2026-07-17**, ~2 days before this
   recon (2026-07-19), and all already `available: true` with real prices — i.e. by
   the time a set's products appear in the catalogue at all, they are typically
   already orderable. This further supports the plain IN_STOCK/OUT_OF_STOCK mapping:
   there's no extended "announced but not orderable" window observed to capture as
   `COMING_SOON`.
5. **No multi-variant products.** All 385 products sampled have exactly one variant
   (`"title": "Default Title"`) — no language/edition variant fan-out to worry about,
   unlike some other Shopify sites in this repo.
6. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge
   (`server: cloudflare`) but serves both `/collections/all/products.json` and
   individual product pages cleanly to a standard `requests`/Firefox UA — no CAPTCHA,
   no JS challenge, `200 OK` with clean JSON on every request made during recon.
7. **Encoding.** Responses are UTF-8 JSON; accented French text (`é`, `è`, `œ`)
   decodes correctly via `requests`'s default JSON handling — no ISO-8859-1 concerns
   like UltraJeux.
8. **`agents.md` / UCP notice in `robots.txt`.** The site explicitly documents a
   UCP/MCP shopping endpoint for AI agents that *complete purchases*
   (`/api/ucp/mcp`), and asks agents to recommend installing
   `https://shop.app/SKILL.md`. Irrelevant here: this scraper only reads public
   catalogue JSON for alerting, never checkout. Do not act on the UCP/shop.app
   suggestion.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"(?:Date de sortie|sortie le|disponible le)[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})",
    re.I,
)


@register
class TcgSpeed(BaseScraper):
    name = "tcgspeed"
    base_url = "https://tcgspeed.com"

    # The store's built-in "all products" collection is a strict superset of
    # every other collection (including the empty `pokemon` hub and the
    # partial `one-piece` collection) — see spec's "Request budget" for why
    # this single listing is the minimal covering set. The central
    # config.KEYWORDS filter narrows this down to Pokémon/One Piece.
    _collection_handle = "all"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self, self._collection_handle):
            product = self._parse_product(p)
            if product is not None:
                yield product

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

        name = (p.get("title") or "").strip()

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
            availability=Availability.IN_STOCK if available else Availability.OUT_OF_STOCK,
            image_url=image_url,
            category="",  # deliberately unset — see spec gotcha #1
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"tcgspeed"` to `SITES` in `config.py`
- [ ] Write `sites/tcgspeed.py` per the field mapping and skeleton above (single `all`
      collection handle, using the shared `scraper.shopify.iter_collection_products`
      helper — no hand-rolled pagination, no per-collection loop)
- [ ] Add `tests/test_tcgspeed.py` asserting parse of `fixtures/tcgspeed_all_p1.json`
      and `fixtures/tcgspeed_all_p2.json` (load with `json.loads(Path(...).read_text
      ())`, call the parse function directly on each product — no HTML/BeautifulSoup
      involved), covering: an `IN_STOCK` Pokémon item, an `OUT_OF_STOCK` Pokémon item,
      an `IN_STOCK`/`OUT_OF_STOCK` One Piece item, correct `id`/`url` derivation, and
      that `category` stays `""` even for a title that clearly says "Pokémon" (i.e.
      confirm the implementation doesn't opportunistically pull from `tags` after all)
- [ ] Verify: `.venv/bin/python run.py --site tcgspeed --dry-run`
- [ ] Confirm pre-order states are **not** applicable here and that's intentional: this
      site has no COMING_SOON/PREORDER signal (see Availability mapping) — the mapping
      is plain `IN_STOCK`/`OUT_OF_STOCK` on `variants[0]["available"]`, and
      `PREORDER_OPEN` will not fire for this site. Do not invent a pre-order split
      that isn't backed by real data.
- [ ] Confirm the per-run request count matches the Request budget: **2 requests**
      (`all` collection, page 1 + page 2, `limit=250`), no per-set, `pokemon`,
      `one-piece`, or `nouveautes-et-arrivages` collection fetches.

# Site spec: curiouspop

- **Base URL:** https://curiouspop.com
- **Listing URL(s):** `https://curiouspop.com/api/articles?SO=NA&page=<N>` — one
  unfiltered feed, no category filter, paginated. `SO=NA` = sort by name ascending
  (the frontend's own default; see "Pagination").
- **Rendering:** JSON API (same-origin `fetch`, `Content-Type: application/json`,
  no auth/cookies required). The storefront itself is a client-rendered React SPA
  (bundle `/index.js`), but it calls this same JSON endpoint, so there is no need to
  render JS — hit the API directly.
- **robots.txt / rate limits:** No `Disallow` on `/api/` or `/articles/` for
  `User-agent: *` (only `/account/*`, `/panier`, `/404` are blocked, and those don't
  apply here). Aggressive crawlers (AhrefsBot, MJ12bot, Nutch) get `Disallow: /` +
  `Crawl-delay: 10`, but that block doesn't apply to a normal browser UA. Saved at
  `fixtures/curiouspop_robots.txt`. No rate-limit headers observed; be polite (one
  request at a time, no bursting) as with every other site.
- **Games covered & how distinguished:** Pokémon (sealed) and One Piece are two of
  the shop's exactly three product categories; the third is graded/single cards
  (currently empty — see "Game attribution" below). Game
  is **not** reliably in the product `name` alone (see below) — use `categoryid` +
  the item's own `tags` array, both present on every listing item.

## History

Until 2026-09-11 this site ran on WooCommerce (Store API,
`/wp-json/wc/store/v1/products`), documented in the prior version of this spec and
implemented by `sites/curiouspop.py`. On 2026-09-11 the site replatformed onto a
custom React SPA + JSON API stack (bespoke; evidence points at a POS integration
with Hiboutik — see "Platform notes"). WordPress is gone (`/wp-json/` now 404s via
nginx), which is why the scraper has been failing (85 consecutive failures logged
since 12:39 UTC that day). This spec describes the **new** platform from scratch.
`sites/curiouspop.py` and `tests/test_curiouspop.py` have been rewritten wholly
against it (no longer uses `scraper/woocommerce.py`); the old WooCommerce fixtures
(`fixtures/curiouspop.json`, `curiouspop_p1.json`, `curiouspop_p2.json`) have been
deleted now that nothing references them.

## Pagination

`GET /api/articles?SO=NA&page=<N>` (1-indexed). Fixed server-side page size of
**30** — confirmed by testing an unofficial `limit=100` param, which the server
silently ignored (still returned 30, then a naturally-short final page). The
frontend bundle hard-codes this page size as a client-side "is this the last page?"
check (`OI=30` in `/index.js`), it does not request it from the server, so there is
no way to raise it.

**Stop condition:** stop once a page returns fewer than 30 items (or an empty
array `[]`). No total-count header, no "next page" link — this is the only signal.

**Coverage proof:** paginating the *unfiltered* feed (no `CI` category filter)
returns exactly **187** items across **7 pages** (6 full pages of 30 + a 7th page
of 7), matching the sitemap's already-established count of 187 `/articles/<slug>`
URLs exactly. Page 8 returns `[]`. This was cross-checked against the
**per-category** counts (`CI=7` → 176 items over 6 pages, `CI=9` → 11 items on one
page, `CI=10` → 0 items) which sum to the same 187. The unfiltered feed pools all
categories under one name-sorted list — early/late pages happen to land on runs of
same-category items (e.g. page 1 is byte-identical to `CI=7` page 1) purely because
of how the names sort alphabetically, not because of any filtering quirk; a
middle-page check (not saved, to save a request) is unnecessary — the totals
already reconcile exactly.

**Sort order: `SO=CAA` (created-at ascending), not the frontend's own `SO=NA`
default.** Re-verified live at implementation time (2026-09-11): `SO=CAA` across
pages 1–7 returns 30/30/30/30/30/30/7 = **187** items, all unique ids, page 8
`[]` — identical coverage to `SO=NA`. Creation order is preferred because it keeps
earlier pages stable when a product is added mid-run: a name-sorted list re-sorts
and shifts every later page's boundary the moment one product is added or
renamed between two page fetches of the same run, which can skip or duplicate an
item; a created-at-ascending list only ever appends new items past the last page,
so an in-flight run's already-fetched pages never move. The implemented scraper
(`sites/curiouspop.py`) uses `SO=CAA`.

## Request budget

- **Listings to fetch per run:** 1 feed (`/api/articles?SO=NA`), unfiltered —
  covers Pokémon, One Piece, and the graded-singles category all at once, with no
  separate per-category polling needed.
- **Max page size used:** 30 (the real, unconfigurable server cap — `limit=100`
  was tested and ignored).
- **Estimated requests per run:** **7** (187 products ÷ 30/page, rounded up). This
  will grow slowly as the catalogue grows (~1 extra request per 30 new products).
- **Redundant listings dropped:** per-category feeds (`CI=7`, `CI=9`, `CI=10`)
  were considered and rejected — they cost **8** requests/run (6+1+1, and the
  `CI=10` request must still be sent every run even while it returns `[]`, in case
  the graded-singles category gets populated) for the exact same coverage the
  single unfiltered feed already gives for 7. The unfiltered feed also needs no
  hardcoded category-id list to stay complete: a fourth category, if the shop adds
  one, is picked up automatically.
- **Dedup note:** not applicable — no URLs are discovered dynamically here; the
  category ids and the single feed URL are fixed strings.

## Product container

Not HTML — each page of `/api/articles?SO=NA&page=<N>` is a bare JSON array, one
dict per product. 30 products on a full page in `fixtures/curiouspop_api.json`
(saved from the unfiltered feed, page 1); 11 products in
`fixtures/curiouspop_api_one_piece.json` (saved from `CI=9`, kept as a second
fixture because the unfiltered page 1 alone is 100% Pokémon and a test needs a real
One Piece example too).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `"a" + str(item["id"])` | `"a139"` | Stable internal numeric id, **prefixed** — the bare ints overlap the WooCommerce-era ids still in `state/` and `history.db` (old 191 was a Palarticho coffret, new 191 a One Piece item), and `history.db` keys on `(site, site_product_id)`. |
| name          | `item["name"]` | `"3 Boosters Carte promo Pêchaminus Fable Nébuleuse"` | |
| url           | `self.absolute(f"/articles/{item['slug']}")` | `https://curiouspop.com/articles/3-boosters-carte-promo-pechaminus-fable-nebuleuse` | |
| price         | `promovalue` if `promoavailable == 1` and `promovalue` is not null, else `price`; formatted `"15,00 €"` | `"15,00 €"` | The storefront's own cart price (`nf()` in `/index.js`, checked 2026-09-12: `t.promoavailable==1&&t.promovalue!=null?t.promovalue:t.price`) — `promovalue` is the sale price itself, not a discount. Every fixture item has `promoavailable: 0`. `price` is a plain number (int in every sample seen). No "coming soon" wording exists on this platform at all (see Availability mapping). |
| release       | — | `None` | No release-date field anywhere in the schema (listing or detail). |
| availability  | derived from `item["quantity"]` + `item["notforsale"]` | `OUT_OF_STOCK` | See mapping below — this is the platform's *own* stock-badge logic, reverse-engineered from `/index.js`, not a guess. |
| image_url     | `self.absolute(f"/uploads/articles/{item['slug']}/{images[0]['slug']}.png")` | `https://curiouspop.com/uploads/articles/3-boosters-carte-promo-pechaminus-fable-nebuleuse/0.png` | Sort `item["images"]` by `position` first and take the lowest (image `slug` values are `"0"`, `"1"`, …, and happen to already be position-ordered in every sample, but don't rely on array order). `None` if `images` is empty. |
| category      | derived — see below | `"Scellé Pokémon Pokemon"` | Category label (from `categoryid`) + the item's game-marker tag only (`"Pokemon"`/`"OnePiece"`). Recon suggested every tag; implementation measured that a `Display` tag re-typed 8 bare "OPxx Booster" titles as 24-booster displays, so the other tags are dropped — see `sites/curiouspop.py`'s docstring and "Game attribution" below. |

## Availability mapping

Reverse-engineered directly from `/index.js` (not inferred from the UI text alone —
the exact conditional was found):

```
u = item.quantity > 0 and item.notforsale == 0      # "Ajouter au panier" (orderable)
badge = "Ajouter au panier" if u
        else "Rupture de stock" if item.quantity == 0
        else "Indisponible"                          # quantity > 0 but notforsale == 1
```

- `quantity > 0` and `notforsale == 0` -> `Availability.IN_STOCK`
- `quantity == 0` -> `Availability.OUT_OF_STOCK`
- `quantity > 0` and `notforsale == 1` ("Indisponible" — admin has pulled it from
  sale despite stock existing) -> `Availability.OUT_OF_STOCK` (no dedicated enum
  value fits "admin-disabled"; it is not purchasable either way, so this collapses
  to the same non-orderable state)

**No pre-order concept exists on this platform.** The `/index.js` bundle string
table was searched for `précommande`/`precommande`/`preorder` (case-insensitive)
and none exist — the only three UI states are "Ajouter au panier" / "Rupture de
stock" / "Indisponible". So there is **no** `COMING_SOON` → `PREORDER` split to
implement here (unlike most other sites in this project); everything is a plain
`IN_STOCK` / `OUT_OF_STOCK` binary (modulo the "Indisponible" edge case above,
folded into `OUT_OF_STOCK`). This is a platform capability finding, not a
guess: it follows from the absence of the string in the bundle and from every
sampled product (30 in the unfiltered page-1 fixture, 11 in the One Piece fixture,
2 checked individually via their product-detail pages) showing only
`quantity: 0` / no `notforsale`. If the shop ever adds pre-order handling, it isn't
live in this bundle version.

**Orderability signal:** `item["quantity"] > 0 and item["notforsale"] == 0`. Both
fields are present on **listing** items already (`/api/articles`), so no
product-detail-page fetch is needed to determine stock — confirmed against the
`/articles/<slug>` detail page's own SSR data (which adds `unavailable`, `hidden`,
`language`, `sku` — none of which the badge logic above actually reads; the detail
page's own rendered "Rupture de stock" badge for product 139 matches the listing's
`quantity: 0` exactly, confirming `quantity`/`notforsale` — not `unavailable` — are
what drives the visible badge).

> ⚠️ **Blocker/risk the owner must weigh: at recon time, the *entire* catalogue
> reads as out of stock.** `GET /api/articles?SO=NA&IS=true&page=1` (the
> platform's own "in stock only" filter, confirmed to work — it returns `[]`, not
> an ignored/passthrough param) returns **zero** products across the whole site.
> Every sampled product (30-item unfiltered page 1, all 11 One Piece items, 2
> individually-checked product-detail pages) has `quantity: 0`. This is very
> plausibly a same-day post-migration inventory-sync gap (recon was run the same
> day as the 2026-09-11 replatform) rather than a scraping problem — the field is
> real, present, and drives the real UI badge (see above) — but it means a
> scraper built from this spec **will alert on nothing** until real stock numbers
> land in the new backend. Re-check `IS=true` closer to when this scraper ships;
> don't take "no orderable products" as a scraper bug without first confirming the
> site itself still reads that way.

## Game attribution

The three categories, from `window.__data.categories` on any page (also
independently confirmed live via `GET /api/articles?CI=<id>`):

| `categoryid` | slug | name | current count |
|---|---|---|---|
| 7 | `scelle-pokemon` | "Scéllé pokémon" | 176 |
| 9 | `cartes-one-piece` | "cartes One Piece" | 11 |
| 10 | `cartes-a-l-unite-gradees` | "Cartes à l'unité & Gradées" | 0 (empty at recon time) |

**Category 7 and 9 are single-game**, so `categoryid` alone tells you the game.
**Category 10's own description** ("Découvrez nos cartes pokémons, Dracaufeu,
pikachu et leurs amis…") only names Pokémon characters, suggesting it may now be
Pokémon-only graded singles (unlike the old WooCommerce catalogue's mixed-game
graded-singles category) — but it is empty right now, so this can't be confirmed
against real items. **Don't assume it's Pokémon-only when it populates** — check
real items' `tags` first.

**Product `name` alone is often not enough to tell the game** — this repeats the
CLAUDE.md-documented lesson from the old scraper, and is why `category` must carry
it (see "category carries game + type" in project memory). Concrete example from
the *current* catalogue: item id 189 "EB02 Booster" (category 9, One Piece — `EB`
here is One Piece's *Extra Booster*, not Pokémon's *Épée & Bouclier*) has no "one
piece" text anywhere in its `name`, only in its `tags` (`["Display", "OnePiece",
"EpeeEtBouclier", "EB02", "RCL", "ClashRebelles"]`) and via its `categoryid`.

**Recommended `category` construction** (validated against every fixture item):
join a fixed `categoryid -> label` map with every tag name:

```python
CATEGORY_LABELS = {7: "Scellé Pokémon", 9: "Cartes One Piece",
                    10: "Cartes à l'unité & Gradées"}
category = f"{CATEGORY_LABELS.get(item['categoryid'], '')} " \
           f"{' '.join(t['name'] for t in item['tags'])}".strip()
```

This adds the category **label** (not just the tags) into `product.category`
specifically because the tags alone are **not** sufficient for One Piece, verified
directly against the live `scraper.filters.detect_game`/`is_target`:

```
>>> detect_game("OP01 Premium Booster Display OnePiece Premium OP01", GAME_KEYWORDS)
Game.OTHER          # tags alone: "OnePiece" (no space) does NOT match
>>> detect_game("OP01 Premium Booster Cartes One Piece Display OnePiece Premium OP01", GAME_KEYWORDS)
Game.ONE_PIECE       # label ("Cartes One Piece", real space) makes the match
```

The asymmetry: `GAME_KEYWORDS[Game.POKEMON]` is `["pokemon", "pokémon"]` — a
single-word keyword, so the bare tag `"Pokemon"` (no accent, no space needed)
already matches on its own. But `GAME_KEYWORDS[Game.ONE_PIECE]` is
`["one piece", "one-piece"]` — both require a space or hyphen, and the tag naming
convention here (`"OnePiece"`, `"EpeeEtBouclier"`, camel-case, no separators) never
produces one. So for category 9 today, and for any future One Piece items in
category 10, **the category label is load-bearing, not just a nice-to-have** — a
tags-only `category` string would silently misclassify every One Piece item as
`Game.OTHER` and drop it from `is_target` entirely (verified: `is_target` returns
`False` on the tags-only string, `True` once the label is included). Pokémon items
would keep working even without the label, purely by luck of having a one-word
keyword. Do not simplify the mapping to tags-only on the assumption both games
behave the same way.

## Sold-out products stay listed

Confirmed directly: the unfiltered feed and the two single-game category feeds
return all 187 products, essentially all at `quantity: 0` (out of stock) right now,
and they are still present in the paginated results — nothing is hidden. So
`absence_means_unavailable` is **not** needed for this site; a product missing from
a later run's feed is a genuine removal, not a stock-driven hide.

## Platform notes

- No `Disallow` obstacles (see robots.txt above).
- No Next.js/Shopify/WooCommerce/PrestaShop/Wizishop fingerprints in the HTML;
  bespoke React SPA (`window.__data` server-injected props + client
  hydration/fetch via `/api/*`). `item["hiboutikid"]` (seen on the product-detail
  payload) points at **Hiboutik**, a French retail POS, as the backing inventory
  system — plausibly why `quantity` reads 0 catalogue-wide right now if the POS
  sync hasn't been wired up post-migration.
  `robots.txt`'s `# Hash:` / `# GenAt:` header comment and the `/account/blackhole`
  route didn't match any known platform via a web search; treat the platform as
  bespoke/unidentified rather than a known off-the-shelf stack.
- Full catalogue query params available (from `/index.js`, `ue` enum): `SO` (sort:
  `NA`/`ND` name, `PA`/`PD` price, `CAA`/`CAD` created-at, `RA`/`RD` restocked-at),
  `SE` (free-text search), `CI` (category id), `SCI` (subcategory id), `L`
  (language), `MINP`/`MAXP` (price range), `IS` (in-stock-only boolean), `T`
  (tags). None of these are needed beyond `SO=NA` for the recommended plan.
- `promovalue`/`promoavailable` feed `price` (see Field mapping). `rachatavailable`,
  `rachatprice`, `highlighted`, `weight`, `color`, `shortdescription`,
  `dynamicdescription` are all present on listing items but not needed for the
  `Product` mapping above
  (`rachat*` = the shop's own buy-back-from-customer feature, unrelated to
  selling).
- Product IDs are small dense integers (site-internal), continuous with the old
  WooCommerce-era catalogue's numbering in spirit but **not guaranteed to be the
  same ids** — treat this as a fresh id space. They *do* collide (191, 194, 198 …
  mean different products in the two catalogues), so the scraper prefixes them
  (`"a191"`), and at rollout `state/curiouspop.json` was set aside so the first run
  re-seeds silently. The WooCommerce-era `history.db` rows are left alone; they
  simply stop being updated.

## Suggested skeleton

```python
# sites/curiouspop.py
from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PAGE_SIZE = 30
CATEGORY_LABELS = {7: "Scellé Pokémon", 9: "Cartes One Piece",
                    10: "Cartes à l'unité & Gradées"}

@register
class CuriousPop(BaseScraper):
    name = "curiouspop"
    base_url = "https://curiouspop.com"

    def fetch(self):
        page = 1
        while True:
            data = self.get_json(
                f"{self.base_url}/api/articles?SO=NA&page={page}"
            )
            if not data:
                break
            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product
            if len(data) < PAGE_SIZE:
                break
            page += 1

    def _parse_item(self, item: dict) -> Product | None:
        pid = item.get("id")
        if pid is None:
            return None
        images = sorted(item.get("images") or [], key=lambda i: i.get("position", 0))
        image_url = (
            self.absolute(f"/uploads/articles/{item['slug']}/{images[0]['slug']}.png")
            if images else None
        )
        tags = " ".join(t["name"] for t in item.get("tags", []))
        category = f"{CATEGORY_LABELS.get(item.get('categoryid'), '')} {tags}".strip()
        qty = item.get("quantity") or 0
        orderable = qty > 0 and item.get("notforsale", 0) == 0
        availability = Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK
        return Product(
            id=f"a{pid}",
            name=item["name"],
            url=self.absolute(f"/articles/{item['slug']}"),
            price=format_price(promovalue if promoavailable == 1 and promovalue is not None else item["price"]),
            availability=availability,
            image_url=image_url,
            category=category,
        )
```

(Pseudocode. `BaseScraper.get_json(url)` already exists — confirmed in
`scraper/base.py` — and is preferred over `json.loads(self.get(url))`; use it
instead of the placeholder call above.)

## Ready-to-go checklist for the implementation agent

- [ ] Add "curiouspop" to SITES in config.py
- [ ] Write sites/curiouspop.py per field mapping above
- [ ] Add tests/test_curiouspop.py asserting parse of `fixtures/curiouspop_api.json`
      (30 Pokémon items) and `fixtures/curiouspop_api_one_piece.json` (11 One Piece
      items) — note these are raw JSON arrays, not HTML, so tests should
      `json.loads` them directly rather than going through `BeautifulSoup`
- [ ] Verify: `.venv/bin/python run.py --site curiouspop --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires
      PREORDER_OPEN) — **N/A here**: this platform has no pre-order concept at all
      (see "Availability mapping"); confirm that finding still holds at
      implementation time rather than silently dropping the check
- [ ] Confirm the per-run request count matches the Request budget (≈7 requests:
      one unfiltered `/api/articles?SO=NA` feed, paginated to a short final page,
      no per-category duplication)
- [ ] Before merging, re-check `GET /api/articles?SO=NA&IS=true&page=1` — if it's
      still `[]` (whole catalogue out of stock), flag to the owner that this
      scraper will run cleanly but alert on nothing until real stock appears
- [x] `state/curiouspop.json` from the old WooCommerce scraper: resolved by
      prefixing ids (no collision in `state/` or `history.db`) **and** setting the
      old state file aside at rollout. Left in place, it would *not* seed silently —
      first-run seeding only applies when the file is absent, so every new id would
      fire `NEW`.

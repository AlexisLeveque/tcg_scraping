# Site spec: pokemoms

- **Base URL:** `https://pokemoms.fr`
- **Listing URL(s):** WooCommerce Store API, filtered by category id — **3 requests total**,
  no HTML pages involved:
  - Pokémon sealed TCG: `https://pokemoms.fr/wp-json/wc/store/v1/products?category=410&per_page=100&page=N`
    ("Coffrets & Boosters")
  - Pokémon sealed TCG, extra: `https://pokemoms.fr/wp-json/wc/store/v1/products?category=419&per_page=100&page=N`
    ("Duo / Tripack" — catches one item category 410 misses, see Request budget)
  - One Piece sealed TCG: `https://pokemoms.fr/wp-json/wc/store/v1/products?category=525&per_page=100&page=N`
    ("One Piece TCG")
- **Rendering:** JSON API — the public, unauthenticated **WooCommerce Store API**
  (`/wp-json/wc/store/v1/products`), same family as `sites/figuyatta.py` / `konobacards.py`
  / `curiouspop.py` / `shop_tcg.py`. Confirmed via plain `curl` returning `200` + valid JSON,
  no auth header needed. This is WordPress + WooCommerce, **not** Shopify.
- **robots.txt / rate limits:** Standard WordPress/WooCommerce robots.txt — disallows
  `/wp-admin/`, `wc-logs`/`woocommerce_uploads` dirs, and various query-string params
  (`?filtering=`, `?stock_status=`, `?add-to-cart=`, etc. — none of which we use). No
  crawl-delay, no disallow on `/wp-json/`. Sitemap: `https://pokemoms.fr/wp-sitemap.xml`.
  No Cloudflare/WAF challenge encountered on any request made during recon (plain `curl`
  with a standard browser UA, no `impersonate` needed). The project's default per-host
  throttle is sufficient.
- **Games covered & how distinguished:** Pokémon and One Piece TCG **sealed product only**
  (boosters, displays, ETB, coffrets, decks, tripacks, pokébox) — explicitly **not** the
  large non-TCG merch catalogue (Funko Pop, Loungefly bags, mugs, plushes, puzzles,
  figurines — 70 products under category `423` "Produits dérivés Pokémon" alone), **not**
  card sleeves/binders/toploaders (category `452` "Rangements & Protections Pokémon", 21
  products), and **not** code cards (category `403`/`404` "Cartes Pokémon"/"Cartes à code
  Pokémon" — confirmed **identical** 16-item set under both ids, all "Code Live ‹extension›
  x10" products, i.e. online-code cards, not physical sealed product). Distinguished by the
  site's own category ids — see Pagination/Request budget below for exactly which ones and
  why.

## Pagination

`GET /wp-json/wc/store/v1/products?category=<id>&per_page=100&page=N`, `N` starting at 1.
`per_page=100` is the **confirmed hard cap** — `per_page=150` returns HTTP 400
(`rest_invalid_param` / `rest_out_of_bounds`, message: "per_page doit être compris entre 1
(inclus) et 100 (inclus)") — identical behaviour to figuyatta/konobacards. Loop until a page
returns fewer than 100 items (or empty). All three target categories fit in a single page
today (15, 2, 12 items respectively — all ≪ 100), so each costs exactly 1 request/run in
practice; keep the loop anyway so it self-scales.

Confirmed live counts (`X-WP-Total` header) at recon time:
- `category=410` ("Coffrets & Boosters", Pokémon): **15** → 1 page.
- `category=419` ("Duo / Tripack", Pokémon): **2** → 1 page.
- `category=525` ("One Piece TCG"): **12** → 1 page.

## Request budget

- **Listings to fetch per run:** 3 category-filtered queries — `category=410`,
  `category=419`, `category=525` — each paginated (1 page each today). This is the minimal
  covering set found for full Pokémon/One Piece **sealed TCG** coverage; see "how the
  category tree was resolved" below.
- **Max page size used:** `per_page=100` — the confirmed real cap (150 → HTTP 400).
- **Estimated requests per run:** **3** = one page each for `category=410` (15 items),
  `category=419` (2 items), `category=525` (12 items). No discovery request needed — all
  three ids are static and hardcoded directly in the scraper, determined once during recon
  via `/wp-json/wc/store/v1/products/categories?per_page=100` (79 categories total), not
  needed at runtime.
- **How the category tree was resolved (why 410 + 419 + 525, and nothing else):**
  The site's `categories` endpoint lists **79** terms. Pokémon alone has a messy,
  **non-hierarchical-in-practice** set of ~25 sub-categories under the top `Pokémon` (id
  387, 123 products, dominated by merch) — candidates named in the brief (`394`, `396`,
  `403`, `404`, `407`, `408`, `410`, `411`, `412`, `413`, `414`, `416`, `417`, `418`, `419`,
  `420`, `421`, `422`) were fetched **directly** (not inferred from the category tree's
  `parent` field, which is unreliable here — see below) and diffed by product id:
  - **`category=410` ("Coffrets & Boosters") already returns, in one request, the exact
    union of every leaf sub-category under it** (`411` Boosters, `412` Coffrets, `413`
    Deck, `414` Display, `416` ETB, `417` Pokébox, `418` Tripack, `469` Mini Tins) — verified
    by computing the union of all 8 leaves' product ids (15 unique ids) and confirming it
    exactly equals `category=410`'s own direct listing (also 15). Fetching `410` alone is
    therefore strictly cheaper than fetching all 8 leaves (1 request vs. 8) for identical
    coverage.
  - **`category=394`/`396` ("Booster / Display" / "Display Pokémon"), `407`/`408`
    ("Coffret / Pokebox" / "Coffret Pokémon"), `420`/`421`/`422` ("ETB / Deck" / "Deck
    Pokémon" / "ETB Pokémon"), and `623`/`625`/`626` ("ME03"/"ME04"/"ME05" — per-expansion
    tags)** were all checked and every single product id in each is **already** present in
    `category=410`'s listing — confirmed zero new coverage from any of them. Dropped as
    pure redundancy.
  - **`category=419` ("Duo / Tripack") is the one exception**: 2 products, one of which
    (`57553`, already in `410` via its `418` Tripack leaf) is a dup, but the other
    (`40867`, "[FR] Tripack EV06.5 Fable Nébuleuse", a genuine 3-booster sealed tripack,
    price 17,00 €) is categorized **only** under `419` + the generic `Pokémon` — it does
    **not** appear anywhere in the `410` tree. Confirmed by fetching the product directly
    (`/products/40867`) and checking its `categories` array. This is a real, if small,
    coverage gap that `410` alone misses — worth its own request.
  - **`category=403`/`404` ("Cartes Pokémon" / "Cartes à code Pokémon")** — both return the
    **identical 16-item set** (verified: same 16 ids in the same order), every one an
    online-code card ("Code Live 'Destinées de Paldea' x10", etc.) — not physical sealed
    product. Excluded per the brief.
  - **`category=423` ("Produits dérivés Pokémon", 70 products) and `452` ("Rangements &
    Protections Pokémon", 21 products)** — fetched and inspected in full: 100% merch
    (Loungefly bags, Funko Pop, mugs, peluches, puzzles, figurines, Mega Construx) and
    accessories (binders, sleeves, toploaders, magnetic holders) respectively. Zero sealed
    TCG product in either. Excluded.
  - **Exhaustive cross-check**: fetched the full top-level `category=387` ("Pokémon", 123
    products, 2 pages) and diffed every id against the known-good 14-item set (`410` ∪
    `419`, minus the 2 accessory items below) — the other 109 products are **all**
    merch/accessories/code-cards already excluded above, confirming nothing sealed is
    missed. See `fixtures/pokemoms_pokemon.json` / `fixtures/pokemoms_pokemon_tripack.json`
    for the exact set.
  - **One Piece**: two candidate categories exist — `346` ("One Piece", parent `338`
    "Animés" — an **anime-merch** category: 13 products, 12 of which are mugs/plushes/
    figurines/puzzles/tote bags, plus **1** sealed item, `44171` "Display OP09") and `525`
    ("One Piece TCG", top-level, 12 products, **all** sealed displays + 1 starter deck).
    Confirmed **`525`'s 12 products are an exact superset of `346`'s 1 TCG item** (`44171`
    is in both) — also cross-checked against `category=366` ("Autres TCG", parent of Naruto
    TCG/Weiss Schwarz TCG/Yu-Gi-Oh TCG, 16 products site-wide) which contains the **same
    12** One Piece items (plus Naruto/Weiss Schwarz items we don't want) — `525` alone is
    therefore the complete, clean, minimal One Piece TCG listing. **`346` is dropped**: it
    would cost an extra request for merch contamination and zero unique TCG coverage.
- **Redundant listings dropped:** every category enumerated above that was checked and
  found to be either (a) a strict subset of `410`'s direct listing, (b) 100% merch/code
  cards/accessories, or (c) a subset of `525` — see the bullet list above for the specific
  ids and the verification method (product-id diffing against live fetches, not guessed
  from category names).
- **Dedup note:** The 3 listing URLs are hardcoded category ids (no dynamically-discovered
  category/series links to dedupe at runtime). `category=410` and `category=419` **do**
  overlap by one product id (`57553`, "Tripack ME03 Equilibre Parfait") — this is expected
  and harmless: `Product.id` is the WooCommerce post id, so the engine's own dedup
  (`scraper/state.py`, keyed by id) naturally collapses it to one `Product`, it is **not** a
  bug to fix in `fetch()`. Confirmed 14 unique Pokémon ids across 410+419 (15+2 raw, one
  dup) and 12 unique One Piece ids from 525, zero overlap between the two games.

## Product container

Not HTML — each response is a **JSON array**; one array element = one product. No CSS
selector; parse with `json.loads(self.get(url))`.

Verified against the 3 saved fixtures:
- `fixtures/pokemoms_pokemon.json` — `category=410`, **15** products.
- `fixtures/pokemoms_pokemon_tripack.json` — `category=419`, **2** products (1 new: `40867`).
- `fixtures/pokemoms_one_piece.json` — `category=525`, **12** products.

After excluding the 2 "Protection Acrylique" accessory items (see Field mapping / Gotchas)
and deduping the 1 shared id, this is **14 Pokémon + 12 One Piece = 26 sealed TCG products**
at recon time.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringify) | `"59911"` | WooCommerce post id — stable & globally unique on the site. |
| name          | `html.unescape(product["name"])` | `"[FR] Elite Trainer Box Pokemon ME05 Nuit Noire"` | HTML entities present on several products (`&#8217;` apostrophe: id `59787` "Mini tins d'Illumis"). Always `html.unescape()`. |
| url           | `product["permalink"]` | `"https://pokemoms.fr/boutique/fr-elite-trainer-box-pokemon-me05-nuit-noire/"` | Already absolute; `self.absolute()` is a no-op safety net, not required. |
| price         | derived from `product["prices"]["price"]` (minor units, cents) | `"65,00 €"` | Format: `f"{int(minor)/100:.2f}".replace(".", ",") + " €"`, identical to figuyatta. `currency_code` is `"EUR"` on every sampled product. Every target-category product has a non-empty price even out of stock. Do **not** use `price_html` (WooCommerce `&nbsp;`-in-markup gotcha, same as figuyatta/konobacards). |
| release       | derived from `product["short_description"]` via regex `DATE DE SORTIE OFFICIELLE\s*:\s*([^<\n]+)` (case-insensitive) | `"17 JUILLET 2026"` | Raw matched date text, for display only — **not itself reliable as a "still upcoming" signal**, see Availability mapping. `None` when the regex doesn't match (several products, e.g. `60344`, `59213`, have no release-date line at all). |
| availability  | derived (see mapping below) | `IN_STOCK` | See Availability mapping — **no clean "open pre-order" signal was found on this site** (details below); this is the one real risk/decision point in this spec. |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://pokemoms.fr/wp-content/uploads/2026/06/etb_me05_pokemoms.png"` | Plain `wp-content/uploads` URLs, already absolute. |
| category      | `product["categories"]`, first entry whose name is **not** in a generic/umbrella set (see below), else the first raw entry | `"ETB"` | **Categories are alphabetically sorted by the API, not hierarchy-ordered** — unlike figuyatta, you cannot assume "last = most specific" or "first = most specific". See Gotchas. |
| language      | not set — leave `None`, let the central name heuristic decide | — | Every product's `tags` array is **empty** (`[]`) on all 29 sampled target-category products; confirmed via `/wp-json/wc/store/v1/products/tags` too (only 3 tags exist site-wide, all set-name tags like "Bloc écarlate et violet" — no language tags at all). Names default to French correctly under `scraper.filters.is_french` (no `(EN)`/`(JP)` markers observed; `[FR]` prefixes are harmless — `is_french`'s regex only matches bare `EN`/`JP`/`VO`/etc. word-boundaries, not inside `[FR]`). |

**Category field — the exact rule, since ordering is alphabetical, not hierarchical:**
```python
_GENERIC_CATEGORY_NAMES = {
    "Pokémon", "One Piece", "Coffrets & Boosters", "Autres TCG", "Animés",
    "Rangements & Protections Pokémon", "Protection Acrylique",
}
def _pick_category(categories: list[dict]) -> str:
    names = [c["name"] for c in categories]
    specific = [n for n in names if n not in _GENERIC_CATEGORY_NAMES]
    return (specific or names)[0] if names else ""
```
Verified against all 27 raw target-category items (14 unique Pokémon + 12 One Piece + 1
tripack dup): produces sensible labels (`"ETB"`, `"Display"`, `"Coffrets"`, `"Deck"`,
`"Coffret / Pokebox"`, `"Duo / Tripack"`, `"One Piece TCG"`) in every case — never falls
back to a raw HTML-entity name (`&amp;`) since those only occur inside excluded generic
names.

**Excluding the 2 non-sealed accessory items in `category=410`:** two of the 15 raw items
are card-protector accessories, not sealed TCG product — `57629` "Protection Acrylique pour
ETB Pokemon" and `57620` "Protection Acrylique pour Display Pokemon". Both are
mis-categorized into the `410` tree (via `416`/`414` "ETB"/"Display") **but also** carry
category id `614` ("Protection Acrylique", a child of `452` "Rangements & Protections
Pokémon") — this is the exact, reliable signal to drop them: **skip any product whose
`categories` includes the name `"Protection Acrylique"`** (or id `614`). Confirmed these are
the only 2 such items across the 3 target listings.

## Availability mapping

⚠️ **This is the one real risk/decision point in this spec — read fully before
implementing.** Unlike figuyatta/konobacards, **pokemoms.fr has no clean, consistent
structural signal that flips a pending pre-order to "open, orderable now."** What was
checked and ruled out:

- **No `"Précommander"`-style button label is used on any target-category product.**
  Across all 29 sampled sealed-TCG items (410+419+525) `add_to_cart.text` is only ever
  `"Ajouter au panier"` (in stock) or `"Lire la suite"` (out of stock). A **third** label,
  `"Pré-commande !"`, does exist site-wide but was found on exactly **one** product in the
  entire catalogue (`52085`, a Loungefly bag — non-TCG merch) which is **fully in stock**
  (`is_in_stock: true`, "Seulement 1 en stock") — i.e. it's cosmetic/marketing copy on that
  one listing, not a structural pre-order state, and it doesn't occur on any Pokémon/One
  Piece sealed product. **Do not treat this label as a signal.**
- **`is_purchasable` is `true` on every single sampled product, in stock or not** — same
  dead end documented for figuyatta/konobacards. Not useful here either.
- **`is_on_backorder` was `False` on every one of the 218+ products sampled** (all target
  categories plus the full `387`/`423`/`452`/`366` cross-checks) — **zero live examples**
  of an active backorder/pre-order-via-backorder product exist on the site at recon time.
  However: the site **does** run the `yith-pre-order-for-woocommerce` plugin (confirmed via
  `<script>` tag on live product pages, e.g. `.../plugins/yith-pre-order-for-woocommerce/
  assets/js/frontend-single-product.min.js`), which works by setting a product's
  `stock_status` to `"onbackorder"` while it's open for pre-order — and per WooCommerce
  core semantics, `is_in_stock()` returns `True` for `onbackorder` (only `outofstock`
  makes it `False`). So **if** this plugin is ever actively driving a product,
  the Store API would show it as `is_in_stock: true` **and** `is_on_backorder: true`
  simultaneously — structurally correct, but **unverified against any live fixture
  example**, since none exists right now.
- **The `short_description` free text ("DATE DE SORTIE OFFICIELLE : <date>",
  "précommande" T&C boilerplate) is present on both genuinely-upcoming items and
  long-released, permanently-depleted items** (e.g. One Piece OP09–OP13 displays, released
  Feb–Oct 2025, over a year before recon date, still carry the identical "précommande"
  boilerplate paragraph). **The mere presence of this text is not a usable signal** — it
  never gets removed after release. The date itself must be **parsed and compared to
  "today"**; a past date means "just out of stock" (`OUT_OF_STOCK`), a future date means
  "genuinely not yet released" (`COMING_SOON`). At recon time (see below), **zero** target
  products had a future-parsed date — every out-of-stock item's stated release date had
  already passed, so no live `COMING_SOON` example exists either.

**Recommended mapping** (in order):

1. `is_in_stock: true` **and** `is_on_backorder: true` → `Availability.PREORDER` (open,
   orderable now via the YITH backorder mechanism — **structurally derived, not verified
   live**; see caveat above and the "Ready-to-go checklist" below).
2. `is_in_stock: true` (and not case 1) → `Availability.IN_STOCK`.
3. `is_in_stock: false` **and** a `DATE DE SORTIE OFFICIELLE` date parses **and is in the
   future** relative to the current date → `Availability.COMING_SOON`.
4. `is_in_stock: false` (anything else — no parseable date, or a past date) →
   `Availability.OUT_OF_STOCK`.

French-month date parsing (needed for rule 3):
```python
import re
from datetime import date

_RELEASE_RE = re.compile(r"DATE DE SORTIE OFFICIELLE\s*:\s*([^<\n]+)", re.I)
_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

def _parse_release_date(text: str) -> date | None:
    m = re.search(r"(\d{1,2})(?:er)?\s+([a-zéû]+)\s+(\d{4})", text.lower())
    if not m:
        return None
    day, month_name, year = m.groups()
    month = _MONTHS.get(month_name)
    if not month:
        return None
    try:
        return date(int(year), month, int(day))
    except ValueError:
        return None
```
Make the "now" comparison **injectable** (e.g. `_availability(..., today: date | None =
None)`, defaulting to `date.today()`) purely so the implementation's test can exercise the
`COMING_SOON` branch deterministically against a real fixture item by passing an earlier
`today` — since, again, **no item is naturally `COMING_SOON` at recon time**. Example: with
`today=date(2026, 6, 1)`, fixture item `59911` ("DATE DE SORTIE OFFICIELLE : 17 JUILLET
2026") correctly evaluates to `COMING_SOON`; with the real `date.today()` (2026-07-30, past
that date) it evaluates to `OUT_OF_STOCK`.

**Orderability signal (state which field decides it):** `product["is_in_stock"]` combined
with `product["is_on_backorder"]` — `is_in_stock: true` is the field that must be true for
any orderable state (`IN_STOCK` or `PREORDER`); `is_on_backorder` is what would distinguish
an *open* pre-order from a plain in-stock item, if one is ever live. **This combination is
unverified against a real example** — flag it as a risk for the owner: either (a) accept the
structural rule above as correct-by-WooCommerce-semantics and revisit if it misfires once a
real pre-order-via-backorder product appears, or (b) the simpler, more conservative
fallback: **drop rule 1 entirely and never emit `PREORDER`** on this site — map
`is_in_stock: false` to `COMING_SOON`/`OUT_OF_STOCK` per rules 3–4 only. Under the fallback,
a genuine future release still alerts correctly (the `COMING_SOON → IN_STOCK` transition
fires `RELEASED`, per `scraper/diff.py` — just not the `PREORDER_OPEN` wording specifically),
so **no coverage is silently lost either way** — the only difference is Discord wording on
a site event that hasn't been observed yet. Recommend shipping with rule 1 in place (it's
cheap, correct per WooCommerce's own docs, and self-corrects the day a real example
appears) but call this out explicitly during implementation review.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `Preorder`
> tag. The engine fires the "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the
> `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); if you classify a pending
> pre-order as `PREORDER` up front, its value never changes when it opens, no event fires,
> and the user is never told it became orderable. A real price alone does **not** mean a
> pre-order is open — verify orderability from the stock signal, not the price. On this
> site specifically: since no live open-pre-order example exists, **do not** guess
> `PREORDER` from price/description text alone — only ever set it from
> `is_in_stock and is_on_backorder` (rule 1 above), which is `False` on every product today,
> meaning this scraper will not emit `PREORDER` at all until the site actually uses it.

## Implementation notes / gotchas

- **Not Shopify.** WooCommerce Store API, same shape as `sites/figuyatta.py` /
  `sites/konobacards.py` — no `throttle_group`/`impersonate` needed; plain `requests` via
  `self.get_json()`/`self.get()` worked cleanly on every recon request (no 403s, no
  Cloudflare challenge).
- **Category ids, not text search.** Pokémon's top category (`387`, 123 products) is
  dominated by non-TCG merch — same conclusion as figuyatta, see Request budget for the
  exact category-tree resolution.
- **Categories are alphabetically ordered**, not parent→child ordered — do not assume
  "first"/"last" entry is the most specific one; use the explicit exclusion-list rule in
  Field mapping.
- **`category=410` and `category=419` overlap by one id (`57553`)** — expected and
  harmless, the engine's own id-based dedup collapses it; don't add extra de-dup logic in
  `fetch()` beyond what the framework already does.
- **Skip products tagged `"Protection Acrylique"`** (2 of them in `category=410`) — card
  protectors, not sealed TCG product.
- **Skip `category=403`/`404`** entirely — confirmed to be online-code cards ("Code Live
  ‹extension› x10"), not physical sealed product, and the two ids return an **identical**
  16-item set (not two different things).
- **HTML entities in `name`** (`&#8217;` apostrophe, etc.) — always `html.unescape()`.
- **No language tags at all** (`tags: []` on every sampled product) — leave
  `Product.language` unset; the central name heuristic is safe here (no `[FR]`-only
  catalogue-wide import situation like Jap'On Demande — this store's untagged default really
  is French).
- **No structured release-date field** — only free text in `short_description`, and that
  text is **not removed after release** (see Availability mapping) — don't treat its mere
  presence as "upcoming."
- **No live `PREORDER`/`COMING_SOON` example exists in the 3 target-category fixtures at
  recon time** — every out-of-stock target-category item's stated release date has already
  passed (it's a delayed restock, not an unreleased item). Test the `COMING_SOON` branch by
  injecting an earlier `today` into the availability function against a real fixture item
  (`59911`/`59913`, both dated "17 JUILLET 2026"), rather than needing a synthetic/fabricated
  fixture.
- The `yith-pre-order-for-woocommerce` plugin **is installed and loaded site-wide** (its JS
  bundle is enqueued on every product page) but was not observed actively driving any
  product into an open-pre-order state during recon — see Availability mapping for the
  structural rule to use if/when it is.

## Suggested skeleton

```python
from __future__ import annotations

import html
import json
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PAGE_SIZE = 100
MAX_PAGES = 10

_EXCLUDED_CATEGORY_NAMES = {"Protection Acrylique"}
_GENERIC_CATEGORY_NAMES = {
    "Pokémon", "One Piece", "Coffrets & Boosters", "Autres TCG", "Animés",
    "Rangements & Protections Pokémon", "Protection Acrylique",
}

_RELEASE_RE = re.compile(r"DATE DE SORTIE OFFICIELLE\s*:\s*([^<\n]+)", re.I)
_DATE_RE = re.compile(r"(\d{1,2})(?:er)?\s+([a-zéû]+)\s+(\d{4})")
_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}


@register
class Pokemoms(BaseScraper):
    name = "pokemoms"
    base_url = "https://pokemoms.fr"

    # WooCommerce Store API, filtered by the site's own dedicated leaf
    # categories per game — see specs/pokemoms.md "Request budget" for how
    # this minimal set was derived (410 ∪ 419 for Pokémon, 525 for One Piece).
    _category_ids = [410, 419, 525]

    def fetch(self) -> Iterable[Product]:
        for category_id in self._category_ids:
            yield from self._scrape_category(category_id)

    def _scrape_category(self, category_id: int) -> Iterable[Product]:
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page={PAGE_SIZE}&page={page}"
            )
            data = json.loads(self.get(url))
            if not data:
                return
            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product
            if len(data) < PAGE_SIZE:
                return

    def _parse_item(self, item: dict) -> Product | None:
        product_id = item.get("id")
        if not product_id:
            return None

        categories = item.get("categories") or []
        cat_names = {c.get("name") for c in categories}
        if cat_names & _EXCLUDED_CATEGORY_NAMES:
            return None  # card-protector accessory, not sealed TCG product

        name = html.unescape(item.get("name", ""))

        price = None
        minor = (item.get("prices") or {}).get("price")
        if minor not in (None, ""):
            price = f"{int(minor) / 100:.2f}".replace(".", ",") + " €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_on_backorder = bool(item.get("is_on_backorder"))
        release_text, release_date = self._release(item.get("short_description", ""))
        availability = self._availability(
            is_in_stock, is_on_backorder, release_date
        )

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        specific = [n for n in cat_names if n not in _GENERIC_CATEGORY_NAMES]
        names_list = [c.get("name", "") for c in categories]
        category = (specific or names_list or [""])[0]

        return Product(
            id=str(product_id),
            name=name,
            url=item.get("permalink", ""),
            category=category,
            price=price,
            release=release_text,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _release(short_description: str) -> tuple[str | None, "date | None"]:
        m = _RELEASE_RE.search(short_description)
        if not m:
            return None, None
        text = m.group(1).strip()
        dm = _DATE_RE.search(text.lower())
        if not dm:
            return text, None
        day, month_name, year = dm.groups()
        month = _MONTHS.get(month_name)
        if not month:
            return text, None
        try:
            return text, date(int(year), month, int(day))
        except ValueError:
            return text, None

    @staticmethod
    def _availability(
        is_in_stock: bool,
        is_on_backorder: bool,
        release_date,  # date | None
        today: "date | None" = None,
    ) -> Availability:
        if is_in_stock and is_on_backorder:
            # Structural per WooCommerce semantics (YITH pre-order plugin sets
            # stock_status="onbackorder"); unverified live at recon time — see
            # specs/pokemoms.md Availability mapping.
            return Availability.PREORDER
        if is_in_stock:
            return Availability.IN_STOCK
        if release_date is not None and release_date > (today or date.today()):
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "pokemoms" to SITES in config.py
- [ ] Write sites/pokemoms.py per field mapping above
- [ ] Add tests/test_pokemoms.py asserting parse of `fixtures/pokemoms_pokemon.json` (15
      raw, 2 excluded as accessories = 13 kept) + `fixtures/pokemoms_pokemon_tripack.json`
      (2 raw, 1 dup of `57553` + 1 new `40867`) + `fixtures/pokemoms_one_piece.json` (12) —
      **14 unique Pokémon + 12 One Piece = 26 total** after dedup/exclusion
- [ ] Add a test for the `COMING_SOON` branch by injecting an earlier `today` (e.g.
      `date(2026, 6, 1)`) against fixture item `59911` or `59913` (both dated "17 JUILLET
      2026") — no live `COMING_SOON` example exists to fixture directly, see gotchas
- [ ] Verify: `.venv/bin/python run.py --site pokemoms --dry-run`
- [ ] Confirm the 2 "Protection Acrylique" items (`57629`, `57620`) are excluded, not
      yielded as sealed TCG product
- [ ] Confirm pre-order states are split per the mapping above: **flag to the owner** that
      no live `PREORDER`/open-pre-order example exists at recon time, so the
      `is_on_backorder` rule is structurally derived but unverified — decide whether to
      ship it as-is (recommended, self-corrects) or drop `PREORDER` entirely for this site
      (see Availability mapping's "Recommended mapping" trade-off note)
- [ ] Confirm the per-run request count matches the Request budget (3 requests:
      `category=410` + `category=419` + `category=525`, `per_page=100` used, no
      `category=387`/`403`/`404`/`423`/`452`/`346`/`366` fetch, no duplicate/redundant
      fetches)

# Site spec: bullesdepions

- **Base URL:** https://www.bullesdepions.fr
- **Listing URL(s):**
  - Pokémon: `https://www.bullesdepions.fr/menu/tcg-pokemon/67`
  - One Piece: `https://www.bullesdepions.fr/menu/tcg-one-piece/146`
- **Rendering:** server-rendered HTML (plain Symfony/Twig-style bookstore template — no
  Shopify/WooCommerce, no JS-rendered data, no discoverable JSON/XHR API). `curl` and the
  UI agree; no anti-bot friction observed.
- **robots.txt / rate limits:** `https://www.bullesdepions.fr/robots.txt` disallows
  `User-agent: *` (`Disallow: /`) but explicitly **allows** `Googlebot`, `Applebot`,
  `Bingbot`, `Slurp`, `Googlebot-Image`. There is no generic "scrapers welcome" allowance —
  a scraper identifying as a generic UA is technically outside what robots.txt permits.
  **Flagging this as a decision point for the owner**, per the framework's convention of
  respecting documented crawl restrictions (see `les7royaumes` / `philibert` precedents in
  CLAUDE.md): the site is a small independent bookstore ("Bulles de Pions", Saint-Julien-en-
  Genevois, France) running its book-distributor catalogue feed, not a dedicated TCG
  retailer — no Cloudflare/Akamai, no IP block observed, but the robots.txt is an explicit
  policy statement. No rate-limit headers or `Retry-After` observed. No separate crawl-delay
  directive. Recon used ~20 single, spaced-out requests total; no bursting.
- **Games covered & how distinguished:** Two dedicated category pages under "Cartes à
  collectionner (TCG)": `tcg-pokemon` (catId 67) and `tcg-one-piece` (catId 146). Each
  listing URL is already scoped to one game — set `category` per listing (e.g.
  `"TCG - Pokémon"` / `"TCG - One Piece"`) so the core's game detection has an unambiguous
  signal even for titles that don't repeat the game name (rare here — nearly every title is
  prefixed `POKEMON` / `ONE PIECE`).

## Pagination
URL pattern: `https://www.bullesdepions.fr/menu/<slug>/<catId>/<page>` (page is 1-based;
omitting it defaults to page 1). A sort-order segment can also be appended
(`.../<catId>/<page>/<sortId>`, sort 1–7: price asc/desc, title A–Z/Z–A, release date
asc/desc, stock-first) but is **not needed** — default order already returns the whole
category.

**Stop condition:** page N returns zero `div.sub-container-list-products` blocks. Measured
on the live site: Pokémon has exactly 20 products (page 2 = 0 blocks, confirmed both with
and without an explicit sort segment); One Piece has exactly 24 products (page 2 = 0
blocks). No pagination widget is rendered at all when everything fits on one page — do not
rely on a "next page" link existing; always paginate by incrementing `<page>` and stopping
on an empty page, mirroring `sites/ultrajeux.py`.

No page-size cap was found below 24 (both categories returned their full, uncapped count on
a single page), so there is no `?limit=`/`?n=` equivalent to request — the site simply pages
by product count with the whole catalogue apparently fitting page 1 for both games today.

## Request budget
- **Listings to fetch per run:** 2 — the Pokémon category and the One Piece category. Each
  listing URL is already the minimal covering set for its game (no separate
  "pre-order"/"new releases" listing exists on this platform — see Availability mapping
  below for why a second listing wouldn't help anyway).
- **Max page size used:** N/A — no page-size parameter exists; each category currently fits
  entirely on page 1 (20 and 24 items respectively). The pagination loop is still
  implemented (stop-on-empty) as a safety net for catalogue growth, not because it is
  needed today.
- **Measured requests per run:** **4** (verified live, 2026-09-04). Two per category:
  page 1 returns the whole catalogue, and page 2 is fetched anyway because the markup
  carries **no last-page signal** to break on — no pagination widget, no "suivant" link,
  no total-count header (the only page reference anywhere in the fixture is
  `/menu/tcg-pokemon/67/1`). The empty page 2 *is* the end-of-listing signal, so the
  extra request per category is the price of a loop that cannot silently truncate a
  catalogue that grows. Still far under the ~10–15 guideline and an order of magnitude
  under a typical paginated HTML site (25–35).
  A short-page break (`len(blocks) < PAGE_SIZE`) would cut this to 2–3 but needs an
  observed page size: the evidence only pins it at **≥ 24** (One Piece returns 24 on page
  one), and a PAGE_SIZE guessed too high breaks out of a genuinely paginated listing and
  drops products silently. Not worth it for one request per category.
- **Redundant listings dropped:** There is a generic
  `/productcluster/precommandes-et-nouveautes-semaine-jeux-et-livres/8/1/6` ("pre-orders and
  new releases of the week — games and books") cluster linked from the homepage. Checked
  live: it mixes the *entire* store's weekly new arrivals (books, board games, comics, not
  just TCG) and contained only one incidental "pokemon"/"one piece" text match each (nav
  chrome, not products) in the sample fetched — it is not scoped to TCG and would cost a
  request for essentially no coverage gain over the two category pages. Dropped.
- **Dedup note:** Not applicable — the two listing URLs are static, hand-picked, not
  discovered from a nav sweep, so there is nothing to dedupe.

## Product container
Selector: `div.sub-container-list-products`
- Pokémon fixture (`fixtures/bullesdepions.html`): **20 products** on the page.
- One Piece fixture (`fixtures/bullesdepions_one_piece.html`): **24 products** on the page.

Every block seen in both fixtures wraps a real product (no nav-tile/empty blocks
encountered) — but guard defensively anyway: skip (return `None`) if the block has no
`a[href^="/product/show/"]` or no `p.title-caption b`.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | regex on the product link's `href` | `"0196214107984"` | `re.compile(r"/product/show/([^/]+)/")` on `a[href^="/product/show/"]` — this is the item's EAN/GTIN, stable and unique. Keep as string (some ids have a leading zero, e.g. `"0196214107984"` vs `"196214141674"` — do not cast to int). |
| name          | `p.title-caption b` | `"POKEMON ME03 : BOOSTER"` | `.get_text(strip=True)` |
| url           | `a[href^="/product/show/"]` attr=`href` | `"/product/show/0196214137134/pokemon-me03-booster"` | use `self.absolute(href)` |
| price         | `button.add-to-cart` (orderable) **or** `div.btn.disabled` (not orderable) | `"6,99\xa0€"` | Whichever of the two is present holds the raw price text (icon `<i>` inside has no text, so `.get_text(strip=True)` on the button/div itself is clean). A non-breaking space (`\xa0`) precedes `€` — leave it raw, don't reformat. Price is populated in **every** sample seen, including sold-out/not-orderable items — there is no "price coming soon" placeholder on this site (unlike UltraJeux's "Prix Bientôt Disponible"). |
| release       | not present on the listing page | `None` | See "Availability mapping" — the release date (`Date de parution`, e.g. `"17/07/2026"`) exists only on the **product detail page**, not the listing. Leave `release=None` from the listing scrape; do not add a per-product detail fetch for this (see request-budget rationale below). |
| availability  | derived from `span[class^="availability"]` **and** whether an active `button.add-to-cart` (vs. a disabled `div.btn.disabled`) is present | `Availability.IN_STOCK` | See mapping below. |
| image_url     | `.product-img-container img` attr=`src` | `"https://www.bullesdepions.fr/media/cache/no_wrapper_small_thumb/uploads/images/products/0196214107984_1.jpg"` | Already an absolute URL on this site; `self.absolute()` is still safe to call (no-op on an absolute URL). Some items instead use `.../media/cache/distrimage_wrapper/<ean>` (a generic distributor-cover proxy) — still a valid absolute `src`, just a different cache path; no special-casing needed. |
| category      | not per-item on the listing — set statically per listing URL | `"TCG - Pokémon"` / `"TCG - One Piece"` | The listing page shows an item's author/publisher in two `<p>` tags after the title (e.g. `"Inconnu"`, `"POKEMON"`), not a clean category string. Simplest and most reliable: hardcode the category string per listing loop (you already know which game/category you're scraping), matching the ultrajeux-style two-listing-URL pattern. |

## Availability mapping

The listing page exposes exactly **three** distinct status strings, each paired 1:1 with
whether the add-to-cart form is present (orderable) or replaced by a disabled `<div>`
(not orderable):

- `"Non commandable"` (red, icon `fa-circle availabilityRed`) + **disabled** div (no
  `<form name="add_to_cart">`) → not orderable right now.
- `"Commandable sous 4 à 10 jours"` (orange, `availabilityOrange`) + **active**
  `<form name="add_to_cart">` → orderable now, ships with a short distributor delay.
- `"Disponible"` (green, `availabilityGreen`) + **active** `<form name="add_to_cart">` →
  orderable now, in local stock.

Mapping used:
- `"Disponible"` → `Availability.IN_STOCK`
- `"Commandable sous 4 à 10 jours"` → `Availability.IN_STOCK` (orderable now — see note
  below on why this is not treated as `PREORDER`)
- `"Non commandable"` → `Availability.OUT_OF_STOCK` (see the important caveat below)

**Orderability signal (state which field decides it):** the presence of an active
`<form name="add_to_cart">...<button class="add-to-cart">` versus a disabled
`<div class="btn btn-default disabled">`. This is a cleaner and more literal signal than
the coloured text and is what the mapping above is actually keyed on — the colour/text is
redundant confirmation.

### Important caveat: this platform has no distinct "announced, not yet orderable"
### pre-order signal on the listing page — evidence and the resulting decision

This shop is a general independent bookstore selling TCG products through its book
distributor's catalogue feed (ISBN/GTIN-keyed, "Éditeur"/"Support"/"Genre" fields typical of
a book platform), not a dedicated TCG retailer with its own pre-order program. Verified by
fetching 6 product **detail** pages (which additionally expose `Date de parution` — the
release date — and an authoritative `schema.org` `Offer.availability`):

| Product | Date de parution | Listing status | schema.org availability |
|---|---|---|---|
| POKEMON EV09 BOOSTER | 28/03/2025 (past) | Non commandable | OutOfStock |
| ONE PIECE OP14 BOOSTER (EN) | 30/01/2026 (past) | Non commandable | OutOfStock |
| POKEMON ME03 BOOSTER | 23/03/2026 (past) | Non commandable | OutOfStock |
| POKEMON ME04 BOOSTER | 22/05/2026 (past) | Disponible | InStock |
| POKEMON ME05 BOOSTER (Nuit Noire) | 17/07/2026 (past) | Disponible | InStock |
| POKEBOX Q3 2026 | 28/08/2026 (past, ~1 week) | Disponible / (seen once as "Commandable sous...") | InStock |

Every product sampled — including the most recently-released ones — already has a
**past** release date; none of the current Pokémon/One Piece catalogue entries carry a
future `Date de parution`. No dedicated "précommande"/"à paraître"/"réservation" wording
exists anywhere on a product page (`grep` across all 6 detail-page fixtures found none).
The `"Non commandable"` / `OutOfStock` state is used uniformly for **already-released,
sold-out** items in every sample gathered — a real `COMING_SOON` (announced, future
release, not yet orderable) example could not be produced from the live catalogue at
recon time.

**Decision:** map `"Non commandable"` to `Availability.OUT_OF_STOCK`, not
`COMING_SOON`, given the evidence above. This is deliberately the **safe** choice, not a
shortcut:
- Both `OUT_OF_STOCK` and `COMING_SOON` are in `UNORDERABLE` — the choice between them
  has **zero** effect on whether an alert fires today, and zero effect on the
  `NOTIFY_ONLY_ORDERABLE` gate.
- The only place the choice matters is the **label** on the transition-to-orderable
  event: `OUT_OF_STOCK → IN_STOCK` fires `BACK_IN_STOCK` ("Retour en stock");
  `COMING_SOON → PREORDER` fires `PREORDER_OPEN` ("Précommande ouverte"). Given every
  observed `"Non commandable"` item was a **released-and-sold-out** product, not an
  unreleased one, `OUT_OF_STOCK`/`BACK_IN_STOCK` is the factually correct label for the
  cases actually seen — mapping to `COMING_SOON` here would be the guess, not the safe
  default.
- If a genuinely future-dated, not-yet-released item ever does appear in one of these two
  categories and later opens for order, it would surface as a (mislabeled)
  `BACK_IN_STOCK` alert rather than a `PREORDER_OPEN` one — the user is still notified
  the moment it becomes orderable (the actual goal), just under the "wrong" of two labels
  that both mean "it wasn't buyable, now it is." This is explicitly **not** the mistake
  CLAUDE.md warns against (collapsing a pending pre-order *forward* into `PREORDER` so no
  event ever fires) — it goes the other, safe direction: the transition still fires, and
  the failure mode is cosmetic, not silent.
- **Do not** "fix" this by fetching every product's detail page for the true release
  date — that would cost up to 44 extra requests/run (20 Pokémon + 24 One Piece), moving
  this site from ~2 requests/run to ~46, hundreds of times what the framework's own
  guidance calls for on a catalogue this small. If accurate `COMING_SOON` classification
  is later judged worth the cost, the cheapest version is: fetch the detail page only for
  a product's **first** appearance in `"Non commandable"` state (a handful of new SKUs
  per run, not the whole catalogue) and cache the derived state via `Product.release`
  (which *is* persisted in `snapshot()`) — left as a possible enhancement, not required.

## Implementation notes / gotchas
- **Two listings, two categories, one loop shape.** Structure `fetch()` exactly like
  `sites/ultrajeux.py`'s `_list_urls` pattern: a list of `(listing_url, category_label)`
  pairs, each paginated independently with the stop-on-empty-page rule.
- **IDs sometimes carry a leading zero** (`"0196214107984"` vs `"196214141674"`) — treat
  as an opaque string, never `int()`.
- **Price text has a non-breaking space** before `€` (`"6,99\xa0€"`) — leave as-is; this
  is the raw string contract (`Product.price` is meant to be raw).
- **The `"Commandable sous 4 à 10 jours"` (orange) state is volatile** — one product
  (`POKEBOX Q3 2026`) was observed as orange on one fetch and green on a second fetch
  minutes later, both times with an active add-to-cart form. Since both states are
  orderable-now, this doesn't affect the mapping, but don't be surprised to see a product
  flip between `"Disponible"` and `"Commandable sous..."` run to run — that's expected,
  not a scraper bug, and both map to `IN_STOCK`.
- **The `/productcluster/.../8/1/6` "pre-orders and new releases" page is not
  TCG-specific** — do not use it; see "Redundant listings dropped" above.
- **No image on some entries.** All sampled products had an `<img src>` (either a direct
  product photo or a generic `distrimage_wrapper/<ean>` distributor-cover-lookup URL);
  guard with `if img and img.get("src")` anyway per the reference scraper's pattern.
- **robots.txt disallows generic crawlers** (see above) — this is a policy flag for the
  owner to weigh, not a technical blocker; nothing in the HTTP responses (headers, status
  codes) suggested active bot-blocking during recon.
- **Encoding is plain UTF-8** (`Content-Type: text/html; charset=UTF-8`) — no
  ISO-8859-1 gotcha like UltraJeux; read fixtures with `read_text()` or `read_bytes()`
  either is fine, but stay consistent with the rest of the test suite (`read_bytes()` +
  let BeautifulSoup sniff, per CLAUDE.md convention).

## Suggested skeleton
```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/product/show/([^/]+)/")


@register
class BullesDePions(BaseScraper):
    name = "bullesdepions"
    base_url = "https://www.bullesdepions.fr"

    # (listing path, category label) — each listing is already scoped to one game.
    _listings = [
        ("/menu/tcg-pokemon/67", "TCG - Pokémon"),
        ("/menu/tcg-one-piece/146", "TCG - One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, category in self._listings:
            yield from self._scrape_listing(path, category)

    def _scrape_listing(self, path: str, category: str) -> Iterable[Product]:
        page = 1
        while True:
            url = f"{self.base_url}{path}/{page}"
            html = self.get(url)
            soup = self.soup(html)
            blocks = soup.select("div.sub-container-list-products")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, category)
                if product is not None:
                    yield product
            page += 1

    def _parse_block(self, block, category: str) -> Product | None:
        link = block.select_one('a[href^="/product/show/"]')
        title = block.select_one("p.title-caption b")
        if not link or not title:
            return None
        href = link["href"]
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)

        active_btn = block.select_one("button.add-to-cart")
        disabled_btn = block.select_one("div.btn.disabled")
        price_el = active_btn or disabled_btn
        price = price_el.get_text(strip=True) if price_el else None
        orderable = active_btn is not None

        img = block.select_one(".product-img-container img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=product_id,
            name=title.get_text(strip=True),
            url=self.absolute(href),
            category=category,
            price=price,
            release=None,
            availability=Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "bullesdepions" to SITES in config.py
- [ ] Write sites/bullesdepions.py per field mapping above
- [ ] Add tests/test_bullesdepions.py asserting parse of both
      fixtures/bullesdepions.html (Pokémon, 20 products) and
      fixtures/bullesdepions_one_piece.html (One Piece, 24 products)
- [ ] Verify: `.venv/bin/python run.py --site bullesdepions --dry-run`
- [ ] Confirm pre-order states are split: this site's platform does **not** expose a
      distinct "announced/not-yet-orderable" signal on the listing page (see the
      Availability-mapping caveat) — the documented, deliberate default is
      `"Non commandable"` → `OUT_OF_STOCK`, not `COMING_SOON`/`PREORDER`. Do not invent a
      `COMING_SOON` mapping without the evidence (a future `Date de parution` on the
      product detail page) this spec found none of.
- [x] Confirm the per-run request count matches the Request budget — **measured 4**
      (page 1 + the empty page 2 that signals the end, per category). No duplicate or
      redundant fetches; the `/productcluster/...` weekly-new-releases page deliberately
      not fetched. The budget above was corrected from its 2-request estimate to match.
- [x] **Raise the robots.txt `Disallow: /` finding with the owner before enabling** —
      raised 2026-09-03; the owner reviewed it and chose to proceed. —
      it is a policy signal this recon cannot resolve on its own; note the site shows no
      technical anti-scraping (no CAPTCHA/Cloudflare/IP block observed).

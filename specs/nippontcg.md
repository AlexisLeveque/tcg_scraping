# Site spec: nippontcg

- **Base URL:** https://www.nippontcg.fr
- **Listing URL(s):**
  1. `https://www.nippontcg.fr/coffrets-editions-speciales?q=1&resultsPerPage=300`
  2. `https://www.nippontcg.fr/displays-japonais?q=1&resultsPerPage=300`
- **Rendering:** server-rendered HTML (PrestaShop 1.7, "child_warehouse"/IQIT theme).
- **robots.txt / rate limits:** Standard PrestaShop `robots.txt`, no `Crawl-delay`. It
  disallows crawling of `/*?order=`, `/*?tag=`, `/*?id_currency=`, `/*?search_query=`,
  `/*?back=`, `/*?n=` (and `&`-prefixed equivalents) plus admin/account/checkout paths and
  `/webservice/` (PrestaShop's native REST API — unreachable without an API key, so it is
  not an option here). None of the query params this scraper uses (`q`, `resultsPerPage`)
  are in the disallow list.
- **Games covered & how distinguished:** Both listing URLs are **mixed-game** category
  pages (Pokémon, One Piece, Yu-Gi-Oh!, Dragon Ball, Lorcana, Palworld all appear
  side-by-side). There is no `game_hint` — every product title spells out its game
  ("... Pokémon Chinois Scellé", "... One Piece Japonais Scellé", etc.), so the core's
  keyword/game detection on `name` does the filtering; do not try to filter by category
  text (see Gotchas below — `category` is *not* the game).

## Pagination

**Not needed in practice.** Both listing URLs return their **entire** catalogue in a
single request when called with `?q=1&resultsPerPage=300`:
`coffrets-editions-speciales` currently holds 115 products, `displays-japonais` 91 — both
comfortably under the 300 cap, confirmed by the page's own "Affichage X-Y de Z article(s)"
counter reading `1-115 de 115` / `1-91 de 91` (no truncation).

As a defensive measure for catalogue growth, the implementer should check that counter
(`span.showing` text, format `Affichage 1-N de N article(s)`) and, only if `N` exceeds the
number of `article.js-product-miniature` blocks actually returned, fall back to real
pagination: `…?q=1&page=2`, `…?q=1&page=3`, … (see the WAF quirk below — the `q=` param is
**mandatory** on every paginated request, not optional). Stop when a page returns zero
`article.js-product-miniature` blocks or a 404.

## Request budget

- **Listings to fetch per run:** 2 — the two top-level category roots
  (`coffrets-editions-speciales`, `displays-japonais`). Confirmed to be the **minimal
  covering set**: see "Redundant listings dropped" below for the elimination trail.
- **Max page size used:** `resultsPerPage=300`. Verified against `resultsPerPage=36/100/200/300`
  — all accepted with a normal 200 response and the full catalogue returned (23/23,
  85/85, 115/115). Deliberately **not** using the theme's own "Show all" value
  (`resultsPerPage=99999`) — a sibling PrestaShop site in this project
  (`gentlemen_du_jeu`) was blocked by exactly that value (see `CLAUDE.md` /
  `docs/*gentlemen*`), and 300 already gives ~2.6× headroom over the current catalogue
  size (115) without touching whatever threshold trips the WAF.
- **Estimated requests per run:** **2** (one request per listing URL, no pagination
  needed at current catalogue sizes). This is at the lean end of the project's own
  yardstick (a lean JSON-API site costs ~4 req/run; this HTML site beats that by fetching
  the whole 206-product combined catalogue in 2 requests).
- **Redundant listings dropped:**
  - `/pokemon` (23 products) and `/one-piece` (85 products) — the per-game "Coffrets &
    Éditions Spéciales" children. **Dropped in favour of their parent**
    `/coffrets-editions-speciales` (115 products): verified the parent is a strict
    superset — `/pokemon` ∪ `/one-piece` (108 products) is missing **2 real Pokémon
    products** that only the parent lists (`Terastal Gathering Binder Set Évoli`, id
    283; `Mega Start Deck 100 Battle Collection`, id 179) — evidently mis-tagged at the
    child-category level. Scraping the parent instead is both cheaper (1 request instead
    of 2) and more correct.
  - `/displays-pokemon` (45) and `/displays-one-piece` (23) — same reasoning, dropped in
    favour of their parent `/displays-japonais` (91). No gap was found here (parent ⊇
    children exactly, modulo other-game products), but using the parent still halves the
    request count for free.
  - `/precommandes` (11 products, cross-game pre-order feed) — **fully redundant**.
    Verified every id on `/precommandes` appears in `coffrets-editions-speciales` ∪
    `displays-japonais` except one (id 300, a **Palworld** display — out of scope for
    this project's Pokémon/One Piece tracking). Dropping it costs nothing.
- **Dedup note:** Both listing URLs are fixed, hand-picked constants (not discovered from
  a nav crawl), so there is no dynamic-URL dedup concern. There is a **different**
  dedup trap worth flagging: a naive `grep`/count of `data-id-product="…"` occurrences in
  the raw HTML overcounts by ~2-3× (the wishlist button, quick-view link and add-to-cart
  form inside a single product block all repeat the same `data-id-product` attribute).
  Always select the **container** first (`article.js-product-miniature`) and read
  `data-id-product` off *that* element — confirmed to give exactly one match per real
  product (115 blocks / 115 unique ids on the coffrets fixture, 91/91 on displays).

## Product container

Selector: `article.js-product-miniature` (115 products on `fixtures/nippontcg.html`, 91
on `fixtures/nippontcg_displays.html`).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `article.js-product-miniature['data-id-product']` | `"298"` | Internal PrestaShop product id; stable, unique per listing row (no duplicates observed: 115/115, 91/91). No regex/URL parsing needed. |
| name          | `h2.product-title a` text | `"Gem Pack 6 (CBB6C) – Display Pokémon Chinois Scellé (Booster Box Officielle)"` | |
| url           | `h2.product-title a['href']` | `"https://www.nippontcg.fr/coffrets-editions-speciales/gem-pack-6-cbb6c-display-pokemon-chinois-scelle-booster-box-officielle"` | Already absolute; `self.absolute()` is a safe no-op. |
| price         | `span.product-price` text | `"34,95 €"` | Every product in both fixtures has a price (no observed no-price state — see Availability mapping note). A `content="34.95"` attribute also carries the raw float if ever needed. |
| release       | `.badge-warning.mb-3` text | `"Disponible le 09/09/2026"` | Present **only** on open pre-orders; `None`/absent otherwise (regular in-stock and out-of-stock items carry no date badge). Format: `Disponible le DD/MM/YYYY`. |
| availability  | derived — see mapping below | `Availability.PREORDER` | Derived from the add-to-cart button, **not** from the stock badge text alone. |
| image_url     | `.thumbnail-container img.product-thumbnail-first['data-src']` | `"https://www.nippontcg.fr/1680-home_default/gem-pack-6-cbb6c-display-pokemon-chinois-scelle-booster-box-officielle.jpg"` | The `src` attribute is a lazy-load SVG placeholder — read `data-src`. A second `img.product-thumbnail-second` exists (hover image); ignore it. |
| category      | `.product-category-name` text | `"Coffrets & Éditions Spéciales"` | This is the product's **breadcrumb/type category** ("Coffrets & Éditions Spéciales", "Displays Japonais", "Précommandes"), **not** the game — see Gotchas. Still worth passing through; it does not hurt and other sites' `category` values are similarly type-only. |

## Availability mapping

The orderability signal lives on the add-to-cart control inside
`div.product-add-cart button` — check its `disabled` attribute **first**, then its text:

- `button` has the `disabled` attribute (any text: `"Bientôt de retour"`,
  `"Précommandes épuisées"`, or even `"Pré commander"` in one observed edge case) ->
  `Availability.OUT_OF_STOCK`
- `button` has **no** `disabled` attribute and text is `"Pré commander"` (badge
  `.badge-warning.mb-3` present, e.g. `"Disponible le 17/09/2026"`) ->
  `Availability.PREORDER` (pre-order **open**, orderable now)
- `button` has **no** `disabled` attribute and text is `"Ajouter au panier"` ->
  `Availability.IN_STOCK`
- No `span.product-price` at all (not observed on this site to date, but the framework's
  general convention) -> `Availability.COMING_SOON`

**Orderability signal (state which field decides it):** the **`disabled` attribute on
`div.product-add-cart button`** — never the button text, and never the
`.product-availability .badge` text alone. Measured across both fixtures (206 products):

| button text | disabled? | has date badge? | count | -> availability |
|---|---|---|---|---|
| `Ajouter au panier` | no | no | 83 | `IN_STOCK` |
| `Bientôt de retour` | yes | no | 111 | `OUT_OF_STOCK` |
| `Pré commander` | no | yes | 8 | `PREORDER` |
| `Précommandes épuisées` | yes | no | 3 | `OUT_OF_STOCK` |
| `Pré commander` | **yes** | yes | 1 | `OUT_OF_STOCK` (id 283 — see Gotchas) |

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** This site
> does not currently show a distinct "announced, price known, but not yet openable"
> state — a pre-order is either open (`Pré commander`, enabled, dated) or it is
> `OUT_OF_STOCK` (`Précommandes épuisées`, disabled — the allocation sold out; or a
> disabled `Pré commander` button on a withdrawn listing, id 283). Both `OUT_OF_STOCK`
> cases are correctly excluded from alerting by `NOTIFY_ONLY_ORDERABLE`, and the
> `COMING_SOON → PREORDER` transition (`PREORDER_OPEN` event) will fire correctly the
> first time a brand-new product appears already in the open `Pré commander` state on a
> later run relative to a prior `OUT_OF_STOCK`/`COMING_SOON` snapshot. **Do not** treat a
> disabled `Pré commander` button as `PREORDER` just because the button text says so —
> id 283 proves the text alone is not a reliable signal (it is disabled, out of stock,
> the badge literally reads "Ce produit n'est plus disponible à la vente" / "This product
> is no longer for sale", and it still says "Pré commander").

## Implementation notes / gotchas

- **The site 404s a bare `?page=N` or `?resultsPerPage=N` request — always add a
  throwaway `q=` companion param.** This is the single most important, non-obvious
  finding of this recon. `https://www.nippontcg.fr/pokemon?page=2` and
  `…?resultsPerPage=36` (and `?order=…`, `?foo=bar` — any single recognised
  pagination/sort/filter param on its own) return **HTTP 404** with a genuine PrestaShop
  "page not found" body (`<section class="page-content page-not-found">`, "Aucun produit
  disponible pour le moment"). Adding **any** value for the `q` param alongside it (e.g.
  `?q=1&page=2`, `?q=1&resultsPerPage=300`) makes the exact same request return a normal
  `200` with the real listing. Confirmed this is not a caching fluke: retried 3× (still
  404 without `q`), confirmed the `q=1&page=N` variant returns genuinely different
  products per page (verified against `one-piece` pages 1/2/3/8 — 12/12/12/1 distinct
  product ids, matching `12+12+…+1 = 85`). Root cause is presumably the theme's
  JS-driven faceted search always sending a `q=` (base64 filter blob) parameter and a WAF
  or routing rule flagging the "raw" pagination links (`rel="nofollow"`,
  `id="infinity-url-next"`, clearly meant to be intercepted by JS) as malformed when hit
  directly. Whatever the cause, the fix is simple and reliable: **always append
  `q=1` (or any non-empty string) to every request that also carries `page=` or
  `resultsPerPage=`.**
- **`category` is the product's shelf/type, not its game.** Values seen:
  "Coffrets & Éditions Spéciales", "Displays Japonais", "Précommandes". A Yu-Gi-Oh!
  display and a Pokémon display share the same `category` value on `displays-japonais`.
  Game detection must come from `name`, which reliably spells out the game (e.g.
  "Storm Emeralda (m6) - Display **Pokémon** Japonais Scellé", "One Piece Day 2026
  Premium Card Collection..."). Do **not** attempt to derive game from `category` — see
  the project's "Category carries game + type" memory for why a half-right mapping is
  worse than none.
- **No throttle_group needed.** This is a standalone PrestaShop shop on its own
  o2switch-hosted infrastructure (`server: o2switch-PowerBoost-v3`), not Shopify or
  WooCommerce. No shared-host rate limit applies.
- **No `impersonate`/TLS-fingerprint block observed.** Plain `curl` with a standard
  Firefox `User-Agent` got clean `200`s throughout recon (aside from the `q=`-param 404
  quirk above, which is unrelated to the client — headers, cookies, and
  `X-Requested-With: XMLHttpRequest` made no difference to it, ruling out a bot-detection
  read on the client side). Standard `requests` should work fine; no evidence to justify
  `impersonate = "chrome"`.
- **Encoding is plain UTF-8** (`content-type: text/html; charset=utf-8` on every
  response) — no ISO-8859-1 gotcha like UltraJeux.
- **`absence_means_unavailable` should NOT be set.** Out-of-stock products stay listed
  (with a disabled button and a "Bientôt de retour"/"Précommandes épuisées" badge) rather
  than being hidden from the catalogue — confirmed by the 111 `OUT_OF_STOCK` rows present
  in the fixtures. Standard "carry forward" dedup semantics apply.
- **Sessions/cookies are not required to persist across requests.** Each request was
  tested fresh (new `PHPSESSID` every time via `curl -sL`, no cookie jar) and returned
  correct, complete data — no login wall, no session-gated content for these listing
  pages.
- **A handful of products (e.g. id 283) belong only to the parent category**, not to
  their expected per-game child category — this is exactly why the parent
  (`coffrets-editions-speciales` / `displays-japonais`) is the listing to scrape, not the
  child (`/pokemon`, `/one-piece`, `/displays-pokemon`, `/displays-one-piece`).

## Suggested skeleton

```python
from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class NipponTCG(BaseScraper):
    name = "nippontcg"
    base_url = "https://www.nippontcg.fr"

    # Both are top-level category *parents* (not the per-game children) — see the spec's
    # "Redundant listings dropped" section for why the parent is the correct, leaner and
    # more complete choice. `q=1` is required alongside `resultsPerPage` or the request
    # 404s (site-specific quirk, see Gotchas).
    _list_urls = [
        "https://www.nippontcg.fr/coffrets-editions-speciales?q=1&resultsPerPage=300",
        "https://www.nippontcg.fr/displays-japonais?q=1&resultsPerPage=300",
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            html = self.get(list_url)
            soup = self.soup(html)
            for block in soup.select("article.js-product-miniature"):
                product = self._parse_block(block)
                if product is not None:
                    yield product

    def _parse_block(self, block) -> Product | None:
        product_id = block.get("data-id-product")
        title_tag = block.select_one("h2.product-title a")
        if not product_id or not title_tag:
            return None

        name = title_tag.get_text(strip=True)
        href = title_tag.get("href", "")

        price_tag = block.select_one("span.product-price")
        price = price_tag.get_text(strip=True) if price_tag else None

        date_tag = block.select_one(".badge-warning.mb-3")
        release = date_tag.get_text(strip=True) if date_tag else None

        cat_tag = block.select_one(".product-category-name")
        category = cat_tag.get_text(strip=True) if cat_tag else ""

        img_tag = block.select_one("img.product-thumbnail-first")
        image_url = (
            self.absolute(img_tag["data-src"])
            if img_tag and img_tag.get("data-src")
            else None
        )

        availability = self._availability(block, price)

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(block, price: str | None) -> Availability:
        if not price:
            return Availability.COMING_SOON
        btn = block.select_one("div.product-add-cart button")
        if btn is not None and btn.has_attr("disabled"):
            return Availability.OUT_OF_STOCK
        text = btn.get_text(strip=True) if btn else ""
        if "Pré commander" in text:
            return Availability.PREORDER
        if "Ajouter au panier" in text:
            return Availability.IN_STOCK
        return Availability.UNKNOWN
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"nippontcg"` to `SITES` in `config.py`
- [ ] Write `sites/nippontcg.py` per field mapping above
- [ ] Add `tests/test_nippontcg.py` asserting parse of `fixtures/nippontcg.html` (and
      ideally `fixtures/nippontcg_displays.html` too, to cover the second listing/second
      breadcrumb-category text)
- [ ] Verify: `.venv/bin/python run.py --site nippontcg --dry-run`
- [ ] Confirm pre-order states are split: `disabled` button (any text, any badge) ->
      `COMING_SOON`/`OUT_OF_STOCK` as appropriate, enabled `Pré commander` with a date ->
      `PREORDER` (so the transition fires `PREORDER_OPEN`)
- [ ] Confirm the per-run request count is exactly 2 (`coffrets-editions-speciales` +
      `displays-japonais`, each `?q=1&resultsPerPage=300`, no pagination triggered) — and
      confirm every request that carries `page=` or `resultsPerPage=` also carries `q=`,
      or the site 404s it

## Update 2026-10-03 — Chinese displays, game attribution, excluded classes

Three statements above no longer hold (coverage audit of 2026-10-03):

- **"2 listings are the minimal covering set."** A *Displays Chinois* category
  (`/displays-chinois`, 10 Pokémon CN displays, two of them pre-orders) appeared after
  recon and is not a child of `/displays-japonais`. Both are children of
  **`/nos-displays`**, which now replaces `/displays-japonais` — verified live: 112
  products, a strict superset of every id the old fixture listed. Still one request.
  Language comes from the titles ("Chinois/Chinoise" → `cn` in `classify`).
- **"Every title spells out its own game."** Eleven One Piece titles do not ("Premium
  Card Collection …", "Shanks Starter Deck ST-23", "Starter Deck EX Luffy & Ace ST-30",
  "Bandai Card Games Fest 23-24 Edition") and were dropped by `is_target`. The
  per-game child `/one-piece` (93 products) is now read **for annotation only**: an id
  it lists gets `" (One Piece)"` appended to its `category`, keeping the type half for
  pack-count typing. Coverage still comes from the parents. **3 requests/run** (was 2).
- **Excess.** Single promo cards ("– 1 Carte", "Carte Promo", "Promo Card"), complete
  card sets ("Lot/Set complet"), magazines, guides, blind boxes, playmats and loose
  figurines are dropped by `sites/nippontcg.py:is_excluded` on whole title tokens
  (a figurine inside a coffret stays). Multi-card promo packs stay — they are sealed.
  42 of the 186 then-tracked products dropped.

Dry-run 2026-10-03: `fetched 202, 166 tracked` (was 236 / 186).

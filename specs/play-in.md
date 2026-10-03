# Site spec: play-in

> ## ✅ IMPLEMENTED (headless browser) — 2026-07-11
>
> Implemented as the project's **first JS-rendered scraper**, driving a headless
> Chromium via Playwright (`scraper/render.py` + `sites/play_in.py`). The earlier
> "blocked" analysis below is kept as investigation history; this box is the
> current truth.
>
> **How it works.** The catalogue grid is a client-side React Query infinite
> scroll that calls a Next.js **Server Action** — a `POST` to the catalogue URL
> whose body is `multipart/form-data` with two fields: `name="1"` = an *encrypted*
> bound-arg blob (the family context, regenerated on every render, **not** in the
> static HTML) and `name="0"` = **plaintext** `["$@1",{"page":N,"filters":{},"orderBy":[]}]`.
> The response is a `text/x-component` flight stream whose payload line is
> `N:{"totalCount":…,"itemsPerPage":50,"page":N,"catalog":{"items":[{"__typename":"CatalogResult","sealedProduct":{…}}]}}`.
>
> Per game, the scraper: (1) navigates the game's `/catalogue` page in a **fresh
> browser context** (images/css/fonts blocked for speed), waiting until the
> page-1 action response actually arrives — this captures the action id
> (`Next-Action` header), the encrypted blob, cookies, and page 1 of products;
> (2) replays pages 2..N cheaply by re-POSTing the **same** captured blob with
> only the plaintext `page` number changed (no extra navigation). Verified
> end-to-end: **Pokémon 179 products (4 pages), One Piece 34 (1 page)**.
>
> **Catalogue URLs** (the game's whole sealed-product section, incl. accessories):
> - Pokémon: `https://www.play-in.com/fr/gamme/3/pokemon/catalogue`
> - One Piece: `https://www.play-in.com/fr/gamme/24/one-piece/catalogue`
>   (gamme id **24**, not 2 — from the site nav.)
>
> **Field mapping** (`sealedProduct` object): `_id`→id · `transName`→name ·
> URL = `/fr/produit/{_id}/{slug(name)}` (any slug resolves — the id is what
> matters) · `sellPrice` (fallback `priceWithoutDiscount`) → `"6,90 €"` ·
> `releasedAt`→`DD/MM/YYYY` (fallback `approximateReleaseDate`) · `imageUrl` ·
> `category.transName`→category · `family.transName`→game (Pokémon/One Piece,
> else OTHER). **Availability** from `schemaAvailability`: `PreOrder`+`sellable`→
> PREORDER, `PreOrder`+not sellable→COMING_SOON, `InStock`→IN_STOCK,
> `OutOfStock`→OUT_OF_STOCK.
>
> **Encoding gotcha.** The flight text is **double-encoded UTF-8** (the site's
> UTF-8 was decoded as cp1252 then re-encoded), so `"PokÃ©mon"` etc. Repair each
> string with `s.encode("cp1252").decode("utf-8")` (`_fix` in the scraper). Not
> the usual latin-1 fix — latin-1 drops `€`/`–`.
>
> **Request/run cost.** Heavier than a requests-only site: one headless Chromium
> per run doing 1 navigation + a few POSTs per game (≈2 navigations + 3–4 POSTs
> total, assets blocked). This is the deliberate exception to the requests-lean
> rule — there is no leaner path (the data only exists after JS runs). If
> Playwright/Chromium is absent the scraper logs a warning and yields nothing;
> the run still succeeds. **Cron box setup:**
> `.venv/bin/pip install -r requirements-headless.txt && .venv/bin/python -m playwright install --with-deps chromium`.
>
> **Reliability (root cause found & fixed).** Early on, the Pokémon catalogue
> action fired on only ~40% of loads. A captured failure ruled out Cloudflare
> (the real page loads, no challenge), and an A/B sweep pinned the cause:
> **blocking `stylesheet`/`font` requests broke the client-side React-Query
> fetch**. Blocking only `image`/`media` (see `_BLOCKED_RESOURCE_TYPES` in
> `scraper/render.py`) restored **~95%/load** — measured 15/16 Pokémon, 8/8 One
> Piece — and when it fires it does so within ~5s. Each game then gets up to
> `_MAX_ATTEMPTS` (3) fresh-context attempts with a `_CAPTURE_TIMEOUT_MS` (15s)
> cap, so a miss is very unlikely and, if it still happens, the game is just
> skipped that cycle (no error, no false alerts). Typical full run ≈6s.
> On a timed-out capture the final page is dumped to
> `logs/play-in-fail-<game>.html`/`.png` (overwritten each time) for diagnosis.
>
> **Fixtures:** `fixtures/play-in_catalog.txt` (real page-1 Server Action flight
> response, raw bytes — the offline parse test reads this). The bulky recon HTML
> captures (`play-in.html` / `play-in_product.html`) referenced in the history
> below were **not retained** (repo-lightness) — the catalog fixture carries the
> same `sealedProduct` schema.

- **Base URL:** https://www.play-in.com
- **Listing URL(s) tried:**
  - `https://www.play-in.com/fr/gamme/3/pokemon` (family hub)
  - `https://www.play-in.com/fr/gamme/3/pokemon/catalogue` ("Tous les produits et accessoires Pokémon")
  - `https://www.play-in.com/fr/categorie/193/booster-et-display-pokemon` (and sibling category ids
    194 coffret, 195 deck, 316 accessoire, 357 pokebox, 358 lot de cartes, 359 ETB, 360 boosters autres
    langues, 361 booster FR)
  - `https://www.play-in.com/fr/extension/1380/xy-evolutions/produits` (per-expansion products page)
  - `https://www.play-in.com/fr/offre/50/prochaines-sorties`, `.../fr/offre/13/prochaines-sorties`,
    `.../fr/offre/51/nouveautes` (cross-game "upcoming releases" / "new products" pages)
  - One Piece equivalent: `https://www.play-in.com/fr/gamme/<id>/one-piece/catalogue` (same architecture,
    not re-tested individually — see Rendering below, the blocker is architectural, not per-game)
- **Rendering: JS-rendered — headless browser required for every catalogue/listing page tested.**
  Individual product-detail pages (`/fr/produit/<id>/<slug>`) **are** server-rendered with full data.
- **robots.txt / rate limits:** `https://www.play-in.com/robots.txt` disallows crawling of query-string
  filter variants (`?search=`, `?family=`, `?category=`, `?isPreorder=`, `?availability=`, `?sortBy=`,
  `?displayMode=`, etc.) and the cart/account pages. No `Crawl-delay`. `Sitemap:
  https://www.play-in.com/sitemap_index.xml` is published. Server is fronted by Cloudflare, but plain
  `curl` with a browser UA got clean `200`s on every request made during this recon (no 403 / JS
  challenge triggered) — Cloudflare is present as CDN/beacon only, not actively blocking `requests`-style
  fetches at recon volume.
  **No longer true (note 2026-10-03):** since 2026-09-30 ~10:00 UTC Cloudflare serves an interactive
  Turnstile challenge ("Un instant…", `_cf_chl_opt`, `cf-turnstile-response`) to the headless browser on
  every navigation, and a plain `curl` gets `403 cf-mitigated: challenge` (audit 2026-10-03). The scraper
  now detects it (`render.RenderBlocked`) and fails with « challenge Cloudflare »; the site is paused in
  `config.SITES`. Whether the block targets the box's IP or everyone is unverified.
- **Games covered & how distinguished:** each product's GraphQL object carries
  `family.transName` (e.g. `"Pokémon"`, `"One Piece"`) and `category.transName` (e.g. `"Booster Pokémon
  français"`); the `/fr/gamme/<id>/<slug>` URL path also encodes the family. Sitemap slug-matching found
  **314 Pokémon-slugged and 70 One-Piece-slugged** sealed/accessory product URLs out of 6558 total in
  `/sitemaps/produits/sitemap/1.xml` — confirming there is real, worthwhile catalogue depth for both
  games *if* a working fetch mechanism existed.

## Why this is blocked (read before implementing)

This site is a Next.js (App Router) storefront. Every page tested renders its shell, header, footer and
a **shared cross-game "bestseller" widget** (~23-24 products, identical set on nearly every URL —
Magic/Yu-Gi-Oh!/Lorcana/board games mixed in with Pokémon) server-side. But the actual per-family /
per-category **product grid — the thing we need — is not present in the raw HTML at all**. Proof:

1. `curl`-fetching the "gamme" hub, the "catalogue" page, a category page, and an extension's "produits"
   page all return **the exact same ~23 `SealedProduct` objects** embedded in the Next.js RSC flight
   stream (`self.__next_f.push(...)` scripts), regardless of the page's stated topic. Adding
   `?isPreorder=true` to the catalogue URL changes nothing in the static response — the filter is
   applied client-side against an already-hydrated cache, not server-side.
2. Searching the flight stream for the actual grid component turns up
   `"PaginatedCatalogProvider"`, `"CatalogContent"`, `"SealedProductTileCatalogSkeleton"` — these are
   emitted as Next.js **client component references** (`b2:I[554109,[...chunks...],"PaginatedCatalogProvider"]`),
   i.e. code the browser must download and execute; their data is fetched **after hydration**, not
   included in the server response.
3. The bundled JS confirms an **Apollo GraphQL client** is in use (Apollo error-handling strings, e.g.
   `"ApolloErrorMessageHandler_"`, `go.apollo.dev/c/err`, found in `_next/static/chunks/*`), but no
   literal GraphQL endpoint URL was found in any downloaded chunk, and common guesses
   (`/graphql`, `/api/graphql`, `api.play-in.com/graphql`, `gateway.play-in.com/graphql`) all 404 or
   don't resolve. The endpoint is presumably same-origin but resolved dynamically (env-injected at the
   server layer) and wasn't recoverable from static assets within a reasonable recon effort.
4. Individual product pages (`/fr/produit/<id>/<slug>`) **are** SSR'd with the product's own live
   `SealedProduct` object (confirmed on id `650368`, see `fixtures/play-in_product.html`) — but there is
   no way to discover *which* ids are new/relevant Pokémon or One Piece pre-orders without a working
   listing. The product sitemap (`/sitemaps/produits/sitemap/1.xml`, 6558 URLs) has no family/category/
   price field and its `<lastmod>` is simply the crawl timestamp (identical "now" for every entry, not a
   real update time), so it can't be used to detect new products either.

**Net result: there is no `requests`-only, lean, per-run-friendly way to list Pokémon/One Piece
pre-orders on play-in.com today.** This is an architecture problem (client-side-only catalogue), not a
selector problem — no amount of BeautifulSoup tuning fixes it.

### Decision needed from the user
- **Option A (recommended default): skip play-in for now**, same call as Philibert
  (`philibert-akamai-block` memory) — document as blocked, revisit if the site changes its
  rendering strategy (e.g. if they ever SSR the catalogue, or expose the GraphQL endpoint).
- **Option B: add headless-browser support to the framework** (e.g. Playwright) as a one-time
  infrastructure change, then re-run recon to capture the actual XHR/GraphQL response the browser makes
  when the catalogue page hydrates (that response is almost certainly a clean, pageable JSON array of
  `SealedProduct` — far better than HTML scraping once captured). This is a bigger change than a single
  site plugin and should be scoped separately; `BaseScraper`/`self.get()` would need a Playwright-backed
  variant.
- **Option C: reverse-engineer the GraphQL endpoint further** (e.g. capture it once via a real browser's
  devtools Network tab, then replay the exact POST body with `requests` if no auth/session token is
  required). This wasn't achievable from static asset inspection alone within this recon's budget, but
  may be quick with an actual browser in hand.

## Follow-up deep recon (2026-07-11, before implementation)
A second, deeper pass confirmed and extended the blocker above. All of this was reproducible with plain `curl`:

- **The catalogue grid is a client-side React Query infinite scroll** (`usePaginatedList` +
  `fetchNextPage`/`hasNextPage`/`isFetchingNextPage`, TanStack Query), not an RSC server render.
  Its `queryFn` is passed in dynamically; the actual request URL is **not present as a literal in any
  downloaded client chunk** (grepped every `_next/static/chunks/*.js` referenced by the home page and a
  catalogue page — 41 flight-stream chunks + 28 script-tag chunks). So the fetch target is env-injected
  and unrecoverable from static assets.
- **`api.play-in.com` is a live, separate Symfony backend** (returns a Symfony "An Error Occurred: Not
  Found" page with `noindex,nofollow`, distinct from the Next.js frontend's 404). It **exists** but 404s
  at every guessed path (`/`, `/graphql`, `/api/graphql`, GET and POST) — the real route/verb is unknown.
  This is the most likely home of the catalogue API, and the single most useful thing to capture from a
  real browser session (Option C).
- **RSC-header fetch returns only the shared widget.** `curl -H 'RSC: 1'` on the catalogue URL (and with
  `?page=1&itemsPerPage=50`) returns `text/x-component` but still only the **same ~23 mixed-game
  bestseller products** (parsed: 13 Pokémon, 4 board games, 2 Magic, 1 One Piece, 1 Yu-Gi-Oh!, 1 Lorcana,
  1 accessory; 6 flagged `isPreorder:true`). The Pokémon catalogue, the "booster" category, and the One
  Piece catalogue return an **identical** id set — proving it is a shared cross-game widget, not a
  per-family grid. Building against these 23 items would be junk (unfiltered, cross-game, tiny, identical
  everywhere) and would defeat the project's purpose (reliable per-game new/pre-order detection).
- **No product feed exists.** `/feed`, `/feed.xml`, `/flux/google`, `/products.xml`,
  `/google-shopping.xml` (and `/fr/…` variants) all 404. So there is no one-request Google-Shopping-style
  feed to lean on.
- **The product sitemap is unusable for discovery.** `/sitemaps/produits/sitemap/1.xml` lists product
  URLs (slug only) with `<lastmod>` ≈ crawl time and **no family/price/pre-order fields** — you still must
  fetch each of the ~384 Pokémon/One-Piece product pages to learn anything, which is ~100× over budget.
- **No headless-browser tooling is available in the dev/cron environment** (no node/npx/playwright/chromium
  present), so Option B (Playwright) is a real infra addition, not a quick local capture.

**Bottom line unchanged: no `requests`-only, lean path exists today.** The one path that would yield a
clean, lean JSON scraper is **Option C**: capture the real catalogue request from a live browser's
devtools Network tab (URL/host — almost certainly `api.play-in.com` — method, headers, query/variables,
and one page of the JSON response), plus one genuine not-yet-orderable pre-order sample to confirm the
`isPreorder`/`sellable` → `COMING_SOON`/`PREORDER` mapping. With that captured request in hand, an
implementation pass is straightforward.

## Pagination
Not established — no server-rendered listing was found to paginate. If Option B/C above is pursued, the
client fetch is presumably GraphQL with `first`/`after` (cursor) or `page`/`itemsPerPage` args — the
frontend `itemsPerPage` default observed in flight data is **50** (`\"itemsPerPage\":50`), a reasonable
starting guess for a page-size cap.

## Request budget
- **Listings to fetch per run:** none currently viable (see blocker above).
- **Max page size used:** n/a (no working listing endpoint).
- **Estimated requests per run:** n/a — cannot be computed until a rendering/API path is chosen. For
  scale reference: a full one-shot crawl of every Pokémon/One-Piece product **page** (not listing) would
  be ~314 + 70 = **384 individual requests**, which is why per-product polling is explicitly ruled out as
  "lean" — it's 100x+ over the ~1–15 req/run yardstick in `CLAUDE.md`.
- **Redundant listings dropped:** all of gamme/catalogue/category/extension/offre pages were confirmed to
  render *identical* shared-widget content — none of them is a usable "extra" source, they're the same
  dead end wearing different URLs.
- **Dedup note:** n/a until a real listing mechanism exists.

## Product container
No CSS selector applies — the catalogue grid never reaches the HTML `self.get()` would see. The only
successfully parsed container is the **per-product GraphQL object embedded in a single product's own
page**, extracted via regex over the concatenated text of all `<script>` tags containing
`self.__next_f.push`, e.g.:

```python
blob = "".join(s.get_text() for s in soup.find_all("script") if "self.__next_f.push" in s.get_text())
m = re.search(r'\\"__typename\\":\\"SealedProduct\\",\\"_id\\":650368.*?\\"name\\":\\"[^\\\\]*?\\"\}', blob)
obj = json.loads("{" + m.group(0).replace('\\"', '"'))
```
Verified against `fixtures/play-in_product.html` (product id `650368`) — extracts a clean dict (see
Field mapping below for exact values). This only works **one product at a time, by known id** — it is
not a substitute for a listing/catalogue mechanism.

## Field mapping
(Schema of the `SealedProduct` GraphQL type, proven by extracting product id `650368` from
`fixtures/play-in_product.html` — this is what any future headless-render/GraphQL-capture
implementation should map onto `Product`.)

| Product field | Source field (GraphQL) | Sample value | Notes |
|---------------|-------------------------|--------------|-------|
| id            | `_id`                   | `650368`     | numeric, stable |
| name          | `transName` (or `name`) | "Booster Méga-Évolution – Nuit Noire - Pokémon FR" | |
| url           | derived: `/fr/produit/{_id}/{slug(name)}` | `/fr/produit/650368/booster-mega-evolution-nuit-noire-pokemon-fr` | slug must match site's; safer to keep the URL used to fetch the page |
| price         | `sellPrice` (after-discount) / `priceWithoutDiscount` (list) | `6.9` → format as `"6,90 €"` | `isDiscounted` bool flags a promo; `discountPercentage` gives the % |
| release       | `releasedAt`             | `"2026-07-17T00:00:00+02:00"` | ISO datetime; `null`/absent for accessories with no release date |
| availability  | derived (see mapping)    | `PREORDER`   | see below |
| image_url     | `imageUrl`               | `"https://media.play-in.com/img/product/booster-me05.jpg"` | absolute already |
| category      | `category.transName`     | `"Booster Pokémon français"` | |
| game (hint)   | `family.transName`       | `"Pokémon"`  | maps directly to `Game.POKEMON` / `Game.ONE_PIECE` |

Other fields seen in the schema that are useful for availability: `sellable` (bool), `inWarehouse`
(bool), `inRestocking` (bool), `maxQuantityAvailable` (int, `0` when out of stock), `nextRestockAt`
(ISO datetime), and a separate sibling **badge** prop `isPreorder` (bool) rendered alongside the tile
(not inside the `SealedProduct` object itself — it decorates the tile wrapper,
e.g. `["$","$L7f",null,{"isPreorder":true,...}]` immediately before the product's own data block).

## Availability mapping
**Not empirically verified end-to-end** — every sample captured during this recon was a bestseller
widget item, so every observed product had `sellable:true, inWarehouse:true` (i.e. already orderable).
No "announced but not yet orderable" sample was captured. The mapping below is inferred from field
naming/semantics and must be confirmed against a real pending pre-order before shipping:

- `isPreorder:true` **and** `sellable:false` (or `inWarehouse:false`) → `Availability.COMING_SOON`
  (announced, not yet orderable — expected wording/state for a just-revealed set)
- `isPreorder:true` **and** `sellable:true` → `Availability.PREORDER` (pre-order open, can add to cart —
  confirmed shape for product `650368`: `isPreorder:true`, `sellable:true`, `inWarehouse:true`,
  `releasedAt` in the future relative to fetch time)
- `isPreorder:false/absent` **and** `sellable:true` **and** `inWarehouse:true` → `Availability.IN_STOCK`
- `sellable:false` **and** `maxQuantityAvailable:0` (no `isPreorder` badge, `releasedAt` in the past) →
  `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** `sellable` (boolean on the `SealedProduct`
object) is the add-to-cart gate; `isPreorder` (boolean badge prop on the tile wrapper, sibling to the
product object) is what marks it as a pre-order at all. The **combination** of the two is what
distinguishes `COMING_SOON` (`isPreorder && !sellable`) from `PREORDER` (`isPreorder && sellable`) —
exactly the transition the engine's `PREORDER_OPEN` event depends on. **This must be verified against a
live pending pre-order sample (e.g. via a real browser) before implementation**, since this recon could
not capture one.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** See the general warning in
> the agent instructions — the same rule applies here: `isPreorder:true` alone (with a price already
> shown) does **not** mean it's orderable. Check `sellable` before calling it `PREORDER`.

## Implementation notes / gotchas
- **This site cannot currently be scraped by the `requests`-only framework for listing/discovery
  purposes.** See "Why this is blocked" above — this is the headline finding of this recon.
- Cloudflare fronts the site (`server: cloudflare`, `cf-ray` present) but did not challenge/403 plain
  `curl` + browser UA during this recon; `cache-control: private, no-cache, no-store, max-age=0,
  must-revalidate` on the pages fetched (fully dynamic, no edge caching to worry about for freshness).
- Encoding is UTF-8 throughout (`content-type: text/html; charset=utf-8`); no ISO-8859-1 concerns like
  UltraJeux.
- The old legacy storefront (`en.play-in.com/pokemon/precommande/` — surfaced by a stale web search
  result) **404s**; the whole site has migrated to this Next.js app, there is no legacy SSR fallback to
  scrape instead.
- The product-page JSON is embedded **twice** in some responses (once for the page's own product, again
  inside a "recommended products" carousel) — when scraping a single product page, match on the specific
  known `_id` (as done in the proof snippet) rather than taking the first `SealedProduct` match.
- `robots.txt` explicitly disallows crawling the query-string filter params
  (`isPreorder=`, `family=`, `category=`, etc.) — moot here since those filters don't even change the
  server response, but worth remembering if Option B/C surfaces a real filterable endpoint later: respect
  robots for anything crawler-like, though a same-origin API call used by our own scraper (not indexing)
  is a different concern from an SEO crawl directive.

## Suggested skeleton
No skeleton is proposed — there is nothing for `fetch()` to scrape yet. If Option B (headless browser)
or Option C (found GraphQL endpoint) is pursued later, the shape would be:

```python
@register
class PlayIn(BaseScraper):
    name = "play-in"
    base_url = "https://www.play-in.com"

    def fetch(self):
        # EITHER: a headless-render fetch of the catalogue page(s), reading the resolved
        # DOM/XHR response instead of self.get()'s raw HTML — requires framework support
        # not yet present (BaseScraper/self.get is requests-only).
        # OR: once the GraphQL endpoint + query are captured from a real browser session,
        # a plain POST via self.http (or a new self.post helper) with itemsPerPage=50 and
        # family filters for Pokémon / One Piece, paginating via cursor/offset.
        raise NotImplementedError("blocked -- see specs/play-in.md")
```

## Ready-to-go checklist for the implementation agent
- [ ] **Do not implement yet** — this spec documents a blocker, not a ready-to-build plan.
- [ ] Get a decision from the user on Option A (skip) / B (add headless-browser support) /
      C (capture the real GraphQL endpoint via a live browser session) above.
- [ ] If B or C is chosen: re-run recon specifically to capture the live catalogue XHR/GraphQL
      request+response (URL, headers, query, variables, full JSON shape) from a real browser's
      network tab, and to find at least one genuine `COMING_SOON` (pending, not-yet-orderable)
      pre-order sample to confirm the `isPreorder`/`sellable` mapping above.
- [ ] Only then: add `"play-in"` to `SITES` in `config.py`, write `sites/play-in.py`, and
      `tests/test_play-in.py` per the (updated) field mapping.
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN).
- [ ] Confirm the per-run request count matches the Request budget once one exists — no
      duplicate/redundant fetches, discovered URLs deduped.

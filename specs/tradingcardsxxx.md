# Site spec: tradingcardsxxx

- **Base URL:** `https://tradingcardsxxx.fr`
- **Listing URL(s):** 2 Shopify collection JSON endpoints — the store's own master,
  single-game collections:
  - Pokémon: `https://tradingcardsxxx.fr/collections/pokemon/products.json?limit=250`
    (1 page — see Pagination)
  - One Piece: `https://tradingcardsxxx.fr/collections/one-piece/products.json?limit=250`
    (1 page)
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via
  `robots.txt` ("Shopify storefront" banner, `agents.md`/UCP/MCP notice, `Sitemap:
  https://tradingcardsxxx.fr/sitemap.xml`), response headers (`powered-by: Shopify`,
  `content-type: application/json; charset=utf-8`, `content-language: fr-FR`,
  `cart_currency=EUR` cookie), and clean JSON returned from both `/products.json`
  and `/collections/<handle>/products.json` with a standard browser UA. No JS
  execution or HTML scraping needed for catalogue data.
- **robots.txt / rate limits:** Standard Shopify-generated robots.txt (same shape as
  `tcgspeed`/`masterset`). `Allow: /` broadly; disallows `/admin`, `/cart`,
  `/checkout`, `/checkouts`, `/orders`, `/account`, `/services`, `/sf_*`,
  `/cart.js`, `/recommendations/products`, and crawl traps (`*sort_by*`,
  `*+*`/`%2B*` in collections/blogs, `*filter*&*filter*`, language-picker/preview
  params). `/collections/<handle>/products.json` and `/products.json` are **not**
  disallowed. No explicit crawl-delay in the file itself, **but this store's edge
  (Cloudflare) is measurably less tolerant of request bursts than the other Shopify
  sites recon'd in this repo** — seven `/collections/<handle>/products.json`
  requests fired back-to-back with no delay returned a Cloudflare "Verifying your
  connection..." JS-challenge HTML page instead of JSON (confirmed twice during
  recon); the identical requests succeeded every time once spaced ~1.5s apart. The
  project's shared `HttpClient` default (`rate_limit_delay=1.0`, i.e. ~1 req/s) is
  in the same ballpark as what worked in recon and should be kept as-is — do **not**
  lower it for this site, and see gotcha #1. The robots.txt also documents the
  same `agents.md`/UCP/MCP AI-shopping-agent surface as `tcgspeed`/`masterset`
  (`/api/ucp/mcp`, `shop.app/SKILL.md` recommendation) — irrelevant here, this
  scraper only reads public catalogue JSON for alerting, never checkout.
- **Games covered & how distinguished:** the store carries **six** TCGs (Yu-Gi-Oh!,
  Pokémon, One Piece, Disney Lorcana, Dragon Ball Super, plus Kayou/Riftbound) across
  **6,261 published products** (`meta.json`: `published_products_count: 6261`) and
  **300 collections** (`published_collections_count: 300`) — far too broad to scrape
  whole. The store maintains one master collection per game that already isolates the
  target TCGs: `pokemon` (handle `pokemon`, **119** products) and `one-piece` (handle
  `one-piece`, **45** products). Verified as a complete covering set for sealed
  product coverage by cross-checking every other Pokémon/One-Piece-labeled
  sub-collection (49 Pokémon-side handles, 24 One-Piece-side handles: every
  individual-set collection, `booster-pokemon`, `coffret-pokemon`,
  `boite-de-boosters-pokemon`, `deck-pokemon`, `case-pokemon`,
  `nouveautes-pokemon-{mai,juin}-2025`, `boosters-one-piece`, `displays-one-piece`,
  `coffrets-packs-one-piece`, `cases-one-piece`, `decks-one-piece`, every individual
  OP-set collection, etc. — see "Redundant listings dropped") — **zero** product ids
  were found outside the two masters except pure accessories (sleeves, toploaders,
  deck boxes, binders, playmats — out of project scope) and 3 "[SV] Seconde Vie"
  (used/open-box resale) items, which are also correctly out of scope (not new
  pre-orders). **Each listing URL already filters to a single game**, but unlike
  `masterset`/`tcgspeed`, `product_type` is **fully populated** here (0/119 and
  0/45 empty) — see "Field mapping" for why `category` should carry **both** the
  game label and `product_type` (matches `sites/hitndrop.py`'s pattern), not just a
  hardcoded game label.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N`
starting at 1). `limit=250` is Shopify's confirmed hard cap (standard across every
Shopify site recon'd in this repo — see `scraper/shopify.py`).

**Stop condition:** loop until a page returns **fewer than 250** products (or an
empty list). Confirmed counts at recon time:
- `pokemon`: **119** on page 1 (< 250, stop) → **1 request**. Page 2 confirmed `0`
  products.
- `one-piece`: **45** on page 1 (< 250, stop) → **1 request**. Page 2 confirmed `0`
  products.

## Request budget

- **Listings to fetch per run:** exactly **2** — the site's own `pokemon` and
  `one-piece` master collections. This is the minimal covering set: verified by
  fetching **49** Pokémon-related and **24** One-Piece-related sub-collection handles
  (every set-specific collection, every "Boosters"/"Displays"/"Coffrets"/"Decks"/
  "Cases" type-collection, both new-arrivals collections) and diffing every product
  id against the two masters — **zero unique sealed-product ids exist outside them**
  (see "Redundant listings dropped" for the full accounting of the ~120 non-sealed
  accessory ids that *are* outside the masters, and why they're correctly excluded).
- **Max page size used:** `limit=250` — Shopify's cap; use the repo's shared
  `scraper.shopify.iter_collection_products(self, handle)` helper (already handles
  the guarded pagination loop, the `MAX_PAGES` bound, and the non-JSON-response
  guard) rather than hand-rolling pagination.
- **Estimated requests per run:** **2** = `pokemon` (1 page, 119 products) +
  `one-piece` (1 page, 45 products). No discovery request needed: both handles are
  static, hand-picked during this recon from `collections.json` and hardcoded
  directly in the scraper. This ties `hitndrop` for the leanest request budget in
  this repo.
- **Redundant listings dropped:**
  - **The site-wide `/products.json`** (no collection scope) — checked (`meta.json`:
    `published_products_count: 6261`) and explicitly **not** used: it would need
    ~26 pages/requests (`6261 / 250`) to enumerate the *entire* multi-TCG catalogue
    (Yu-Gi-Oh!, Lorcana, Dragon Ball Super, Kayou, Riftbound included), for a per-run
    cost **13x** higher than the 2-request plan, entirely to recover the same 164
    products the two game-specific masters already give directly. Not fetched.
  - **Every individual-set Pokémon collection checked** (`pokemon-nuit-noire`,
    `pokemon-zenith-supreme`, `pokemon-mega-evolution`, `pokemon-chaos-ascendant`,
    `pokemon-equilibre-parfait`, `pokemon-heros-transcendants`,
    `pokemon-rivalites-destinees`, `pokemon-destinees-de-paldea`,
    `pokemon-couronne-stellaire`, `pokemon-fable-nebuleuse`,
    `pokemon-faille-paradoxe`, `pokemon-flammes-fantasmagoriques`,
    `pokemon-forces-temporelles`, `pokemon-mascarade-crepusculaire`,
    `pokemon-aventures-ensemble`, `pokemon-flammes-obsidiennes`,
    `pokemon-origine-perdue`, `pokemon-tempete-argentee`,
    `pokemon-ecarlate-et-violet[-151]`, `pokemon-evolutions-a-paldea`,
    `pokemon-pokebox-tin-cube`, `pokemon-equilibre-parfait`,
    `pokemon-etincelles-deferlantes`, `pokemon-evolutions-prismatiques`,
    `pokemon-foudre-noire-et-flamme-blanche`, `pokemon-boite-pokeball-tin-ete-2022`,
    `pokemon-collection-pokemon-go`, `pokemon-deck-combat-de-ligue`,
    `pokebox-boite-puissances-divergentes`, `pokebox-evoli`,
    `pokebox-mini-tin-stars-de-sinnoh`) and every type-collection
    (`booster-pokemon`, `boite-de-boosters-pokemon`, `coffret-pokemon`,
    `case-pokemon`, `deck-pokemon`, `nouveautes-pokemon-juin-2025`,
    `nouveautes-pokemon-mai-2025`) — **0 ids missing** from the `pokemon` master in
    every single one (full id-set diff verified against the fixture). Would cost
    ~38 extra requests/run for zero unique coverage. Not fetched.
  - **Every individual-set/type One Piece collection checked**
    (`one-piece-500-years-in-the-future`, `one-piece-anime-25th-collection`,
    `one-piece-aventure-sur-l-ile-de-dieu`,
    `one-piece-emperors-in-the-new-world`, `one-piece-heroines-edition`,
    `one-piece-lheure-de-la-bataille-decisive`,
    `one-piece-les-sept-de-la-mer-dazur`, `one-piece-the-best-vol-2`,
    `one-piece-les-nouveaux-empereurs-and-the-best`,
    `one-piece-card-game-sang-royal`, `one-piece-des-poings-vifs-comme-leclair`,
    `one-piece-card-game-lheritage-du-maitre`, `one-piece-successeurs`,
    `boosters-one-piece`, `cases-one-piece`, `coffrets-packs-one-piece`,
    `decks-one-piece`, `displays-one-piece`) — same result, **0 ids missing** from
    the `one-piece` master. Not fetched.
  - **Accessory collections** (`accessoires-pokemon` 84, `phoenix-shield` 34,
    `autres-pokemon` 20, `decks-box-pokemon` 13 — these are physical deck-box
    accessories, not TCG structure-deck products, `portfolios-classeurs-pokemon` 17,
    `proteges-cartes-{,colorees-,illustrees-,rigides-,transparentes-}pokemon` (14–32
    each), `playmats-pokemon` 4, `produits-derives-pokemon` 1 — a Nintendo Switch
    video game, not a TCG product; and the One-Piece-side equivalents
    `accessoires-one-piece` 16, `autres-one-piece` 1, `decks-box-one-piece` 4,
    `portfolios-classeurs-one-piece` 10, `proteges-cartes-one-piece` 20) — **all
    real gaps** (their ids genuinely aren't in the two masters), but deliberately
    dropped: every single one is a sleeve/toploader/binder/deck-box/playmat/display
    stand, i.e. a card-storage or protection accessory, not a "new release /
    pre-order" sealed product that sells out in minutes (the project's actual
    target — see `CLAUDE.md`). Matches the precedent set in `specs/masterset.md`'s
    "accessoire" exclusion. Would cost **+16 requests/run** (single page each, all
    well under 250) for a category of product this scraper isn't meant to track.
  - **`seconde-vie`** ("[SV] Seconde Vie", used/open-box resale items) — 3 ids
    found this way during the diff (`[SV] Pokémon - Coffret Dresseur d'Élite
    ME04/ME03/ME02.5 ...`), confirming this collection exists and holds
    already-opened/secondhand stock, not new pre-order product. Not fetched — out
    of scope by definition (not "new").
  - **`nouveautes-pokemon-mai-2025` / `nouveautes-pokemon-juin-2025`** (the store's
    own dated new-arrivals feeds) — spot-checked, both fully contained in the
    `pokemon` master (0 missing) and both are stale (May/June **2025** — over a
    year old at recon time, 2026-07-19 — the store evidently doesn't maintain a
    rolling "nouveautés" collection). Would add 2 requests/run for zero unique
    coverage even if they were current. Not fetched.
  - **`meilleures-ventes` / `nos-produits-populaires` / `tous-nos-produits`**
    (bestseller/featured/catch-all marketing collections spanning all six TCGs) —
    not spot-checked individually (clearly cross-TCG catch-alls with no
    game-specific value the two masters don't already provide at a fraction of the
    request cost); not fetched.
- **Dedup note:** the 2 collection handles (`pokemon`, `one-piece`) are hardcoded
  (recon-only, one-time inspection of `collections.json`), not discovered from a
  page fetched at runtime, so no href-dedup step is needed. A product can never
  appear in both collections in practice (verified: 0 id overlap between the two
  fixtures' id sets), so cross-listing dedup-by-id isn't strictly required either,
  though accumulating by id in a dict (as `sites/masterset.py`/`sites/hitndrop.py`
  do) is cheap insurance and matches the established pattern.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a
flat list of product dicts) from each collection's JSON response. Product counts in
the saved fixtures: `fixtures/tradingcardsxxx_pokemon.json` (**119**, 1 page),
`fixtures/tradingcardsxxx_one_piece.json` (**45**, 1 page) — 164 products total,
both single-page fetches.

## Field mapping

Endpoint: `GET https://tradingcardsxxx.fr/collections/<handle>/products.json?limit=250&page=<N>`

Response shape (abridged, real sample from `fixtures/tradingcardsxxx_pokemon.json`):
```json
{
  "products": [
    {
      "id": 15669608317276,
      "title": "Pokémon - [Master Pack] Méga Évolution ME05 : Nuit Noire",
      "handle": "pokemon-master-pack-mega-evolution-me05-nuit-noire",
      "body_html": "<p><strong>...</strong></p><ul><li>Date de sortie : 17/07/2026</li>...</ul>...",
      "published_at": "2026-07-13T11:00:04+02:00",
      "created_at": "2026-07-10T16:25:40+02:00",
      "vendor": "Pokémon",
      "product_type": "Master Packs",
      "tags": [],
      "variants": [{"id": 58247413891420, "available": true, "price": "349.90", "compare_at_price": null, "title": "Default Title", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0588/0866/4235/files/MasterPack_....jpg?v=1783693769", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"15669608317276"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Pokémon - [Master Pack] Méga Évolution ME05 : Nuit Noire"` | Every sampled title (119/119 Pokémon, 45/45 One Piece) already contains the literal game word — a plain keyword filter would work even without `category`, but see below for why `category` still matters (deal detection). |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://tradingcardsxxx.fr/products/pokemon-master-pack-mega-evolution-me05-nuit-noire"` | Handle-join is enough — no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` | `"349.90 €"` | Decimal string, no currency symbol in JSON; shop currency confirmed EUR (`meta.json`: `"currency":"EUR"`, `cart_currency=EUR` cookie). **Every one of the 164 products observed has a real numeric price** — no "coming soon, no price yet" placeholder exists on this store (0/164 null/empty prices, checked across a broader 1250-product sitewide sample too); "not orderable" is expressed purely via `variants[0]["available"]` combined with the parsed release date (see Availability mapping). |
| `release`     | regex on `body_html`, reuse the shared pattern from `sites/hitndrop.py`: `RELEASE_RE = re.compile(r"Date de sortie[^0-9]{0,60}?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}\|\d{1,2}\s+(?:janvier\|f[ée]vrier\|mars\|avril\|mai\|juin\|juillet\|ao[uû]t\|septembre\|octobre\|novembre\|d[ée]cembre)\s+\d{4})", re.I)` | `"17/07/2026"` | Consistent `<li>Date de sortie : DD/MM/YYYY</li>` markup — present on **150/164** products (106/119 Pokémon, 44/45 One Piece); 14 lack it (13 Pokémon, 1 One Piece), mostly old tournament-promo decks with no formal release metadata. Feed the captured string straight to the shared `scraper.dates_fr.is_future()` helper — do not write a second date parser (see gotcha #2). |
| `availability`| derived — see Availability mapping below | `PREORDER` (ST30 example, see below) | Combine `variants[0]["available"]` with whether the parsed `release` date is in the future. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0588/0866/4235/files/MasterPack_58ff1e1c-2bf8-4b9e-a6d6-703c471c9f52.jpg?v=1783693769"` | Already an absolute `https://` CDN URL. |
| `category`    | `f"{game_label} {product['product_type'] or ''}".strip()` — **both halves**, not just the hardcoded game label | `"Pokémon Master Packs"` | **Do not hardcode only the game label** (unlike `masterset`/`tcgspeed`, where `product_type` is empty on 99%+ of products). Here `product_type` is **fully populated** — 0/119 empty on Pokémon, 0/45 empty on One Piece, with useful values (`"Coffrets"` 23, `"Decks"` 18/17, `"Display de boosters"` 16, `"Duo / Tri Pack"` 13, `"Boosters"` 13/10, `"Pokébox"` 12, `"ETB - Coffret Dresseur d'Elite"` 8, `"Boosters sous blister"` 6, `"Bundle / Lot de boosters"` 3, `"Display Mini Tin"` 3, `"Cartons scellés"`/`"Carton boosters sous blister"` 2, `"Master Packs"`/`"Display de Coffrets"` 1). Per this repo's `category-carries-game-and-type` convention (see `sites/hitndrop.py`'s docstring), `category` feeds **two** independent consumers that need different halves of it: the keyword gate/game routing needs the game label (`"Pokémon"`/`"One Piece"` — cheap insurance even though every title already has it), and `scraper/deals.py`'s per-booster pack-count fallback / `scraper/deal_alert.py`'s type rules need the product *type* (e.g. matching `"display"`/`"etb"`/`"booster"` substrings) to compute a price-per-booster estimate and route items into the curated deal channels. Hardcoding only the game label (the `masterset` pattern) would silently break deal detection here, since `product_type` genuinely carries the type info this store's titles don't always spell out unambiguously. |

Validated against the saved fixtures — see extraction proof below.

```
$ .venv/bin/python -c "... parse both fixtures with the rules above ..."
total products (2 collections, 1 page each): 164
Counter({'IN_STOCK': 117, 'OUT_OF_STOCK': 46, 'PREORDER': 1})
(0 COMING_SOON in this snapshot — see Availability mapping / gotcha #3)

Sample:
  IN_STOCK   15669608317276 | 349.90 € | Pokémon - [Master Pack] Méga Évolution ME05 : Nuit Noire | category=Pokémon Master Packs | release=17/07/2026
  IN_STOCK   15669588197724 |  39.90 € | Pokémon - Lot de 6 boosters ME05 : Nuit Noire | category=Pokémon Bundle / Lot de boosters
  PREORDER   15612158247260 |  29.90 € | One Piece - Deck de Démarrage EX ST30 : Luffy et Ace | category=One Piece Decks | release=12/09/2026 (available:true, ~2 months out at recon time)
```
(Real extraction, run against the exact fixtures checked in: `fixtures/tradingcardsxxx_pokemon.json`, `fixtures/tradingcardsxxx_one_piece.json`.)

## Availability mapping

This store has **no explicit pre-order tag or title marker** (`tags` is `[]` on
every one of the 164 sampled products, no `[PRECOMMANDE]`-style title prefix
anywhere) — the only pre-order signal is the parsed `body_html` release date
compared against today, combined with `variants[0]["available"]`:

- `release` (from `body_html`, regex above) parses to a **future** date **and**
  `variants[0]["available"] == true` → `Availability.PREORDER` (open, orderable
  now, ships/releases later) — **live example confirmed at recon time**: id
  `15612158247260`, `"One Piece - Deck de Démarrage EX ST30 : Luffy et Ace"`,
  `"Date de sortie : 12/09/2026"` (~2 months after the 2026-07-19 recon date),
  `available: true`, price `29.90`.
- `release` parses to a **future** date **and** `available == false` →
  `Availability.COMING_SOON` (announced, has a price, but not yet orderable) —
  **not observed live** in this snapshot (0/164), but this is the direct
  forward-looking counterpart of the confirmed-live `PREORDER` branch above; see
  gotcha #3.
- No future `release` (past date or unparseable) **and** `available == true` →
  `Availability.IN_STOCK`
- No future `release` **and** `available == false` → `Availability.OUT_OF_STOCK`
  (confirmed: every one of the 28 `available:false` Pokémon products and 18
  `available:false` One Piece products sampled has either a **past** release date
  or none at all — old Championship-deck promos, discontinued sets, etc. — never a
  future one).

**Orderability signal (state which field decides it):** `variants[0]["available"]`
(boolean) is what flips pending → open. Whether the parsed `release` date is in the
future only decides *whether this is a pre-order at all* (vs. a plain
in-stock/sold-out item); `available` alone decides *orderable now vs not*. Reuse
`scraper.dates_fr.is_future(release_string)` for the future/past comparison — do
not write a second date parser (see gotcha #2).

```python
from scraper.dates_fr import is_future

def _availability(available: bool, release: str | None) -> Availability:
    release_is_future = bool(release) and is_future(release)
    if release_is_future:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

> ⚠️ Per the harness warning against collapsing pre-order states: do **not**
> collapse pending/open into a single `PREORDER` value just because a product
> already has a price — every product on this store has a real price regardless of
> state (see the `price` field note), so price presence tells you nothing about
> orderability. Verify orderability from `variants[0]["available"]`, not from
> price. The `COMING_SOON → PREORDER` transition is what fires `PREORDER_OPEN`;
> classifying a hypothetical pending item as `PREORDER` up front would make that
> transition invisible when it actually opens. Unlike `tcgspeed` (no pre-order
> signal exists at all) and unlike `masterset`'s Pokémon/One-Piece slice (mechanism
> proven only via a cross-game example), **this scraper's `PREORDER` branch is
> proven live, in-scope, at recon time** — ship it with confidence.

## Implementation notes / gotchas

1. **This store's edge is more bot-sensitive than `tcgspeed`/`masterset`/
   `hitndrop`.** Firing 7 `/collections/<handle>/products.json` requests back-to-back
   with no delay during recon twice returned a Cloudflare "Verifying your
   connection..." JS-challenge HTML page (non-JSON) instead of product data;
   spacing identical requests ~1.5s apart fixed it every time. The project's shared
   `HttpClient` (`scraper/http.py`) already throttles to ~1 req/s by default, which
   is in the same ballpark as what worked here and should be sufficient for this
   scraper's 2 requests/run — **just don't be tempted to lower `rate_limit_delay`
   for this site** or add any custom fast-path/concurrency. If a future run does
   hit the challenge page, `scraper.shopify.iter_collection_products`'s
   `JSONDecodeError` guard already degrades gracefully (logs a warning, ends that
   collection cleanly, the other collection still yields) rather than crashing the
   whole site's `fetch()`.
2. **Reuse `scraper.dates_fr.is_future()` and the `hitndrop`-style `RELEASE_RE`
   verbatim** — this store's `body_html` uses the exact same `"Date de sortie : ..."`
   label and `DD/MM/YYYY` format that `sites/hitndrop.py` already parses (just a
   slightly different label-to-date gap: `" : "` here vs. inline styling there; the
   `[^0-9]{0,60}?` non-greedy gap in the existing regex already tolerates both). Do
   not write a third copy of this date parser.
3. **Only one live `PREORDER` example exists in the 164-product Pokémon/One-Piece
   sample, and zero `COMING_SOON` examples.** This is still meaningfully stronger
   evidence than `masterset` (which had to prove its mechanism via a cross-game,
   out-of-scope Gundam example) or `tcgspeed` (no mechanism at all) — the one
   example here (`ST30` One Piece starter deck, releasing ~2 months out, already
   orderable) is a genuine in-scope, in-game live pre-order caught by exactly the
   rule this spec documents. The `COMING_SOON` branch (future date + `available:
   false`) is unexercised in this snapshot but is the direct, symmetric
   counterpart of the proven `PREORDER` branch — implement both, don't drop
   `COMING_SOON` just because it's currently quiet.
4. **`category` must combine the game label with `product_type`, not just hardcode
   the game label.** See the `category` row in Field mapping and the
   `category-carries-game-and-type` project convention (`sites/hitndrop.py`
   docstring is the reference implementation to copy). `product_type` is reliably
   populated here (0/164 empty), unlike `masterset`/`tcgspeed` where it was
   near-empty and category had to be hardcoded to the game label alone — don't
   reflexively copy that hardcoding pattern onto this site; use the `hitndrop`
   pattern instead.
5. **No multi-variant products observed.** All 164 sampled products have exactly
   one variant (`"title": "Default Title"`) — no language/edition variant fan-out
   to worry about. Use `variants[0]` per the established repo convention.
6. **`vendor` is close to the game/brand name here** (`"Pokémon"`, `"One Piece"`)
   but do **not** rely on it in place of the hardcoded `game_label` passed per
   collection — it's redundant with (and less consistently capitalized than) just
   passing the known-good label alongside each collection handle, matching
   `hitndrop`'s `_collections = [(handle, game_label), ...]` structure.
7. **`collections.json`'s `products_count` field was not cross-checked against
   `products.json`'s actual yield for these two handles** (a known Shopify quirk
   seen elsewhere in this repo, e.g. `masterset`'s `one-piece` collection) — not
   needed here since both `pokemon` and `one-piece` already stopped naturally at
   page 1 with a confirmed-empty page 2, so there is no discrepancy to reconcile.
8. **Encoding.** Responses are UTF-8 JSON; accented French text (`é`, `è`, `œ`,
   `É`) decodes correctly via `requests`'s default JSON handling — no ISO-8859-1
   concerns like UltraJeux.
9. **`agents.md` / UCP notice in `robots.txt`.** Same boilerplate as
   `tcgspeed`/`masterset`: documents a UCP/MCP shopping endpoint for AI agents that
   *complete purchases* and asks agents to recommend installing
   `https://shop.app/SKILL.md`. Irrelevant here — this scraper only reads public
   catalogue JSON for alerting, never checkout. Do not act on the UCP/shop.app
   suggestion.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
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


@register
class TradingCardsXxx(BaseScraper):
    name = "tradingcardsxxx"
    base_url = "https://tradingcardsxxx.fr"

    # The store's own master, single-game collections — see spec's "Request
    # budget" for why these 2 (and only these 2) are fetched, and why category
    # carries both the game label and product_type.
    _collections = [
        ("pokemon", "Pokémon"),
        ("one-piece", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle, game_label in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, game_label)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, game_label: str) -> Product | None:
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
            availability=self._availability(available, release),
            image_url=image_url,
            # Game label first (keyword gate + routing), product type second
            # (deal detection) — see spec gotcha #4 / hitndrop's docstring.
            category=f"{game_label} {p.get('product_type') or ''}".strip(),
        )

    @staticmethod
    def _availability(available: bool, release: str | None) -> Availability:
        release_is_future = bool(release) and is_future(release)
        if release_is_future:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"tradingcardsxxx"` to `SITES` in `config.py`
- [ ] Write `sites/tradingcardsxxx.py` per the field mapping and skeleton above (2
      hardcoded collection handles paired with game labels, `category` combining
      game label + `product_type`, using the shared
      `scraper.shopify.iter_collection_products` helper and shared
      `scraper.dates_fr.is_future` — no hand-rolled pagination, no second date
      parser)
- [ ] Add `tests/test_tradingcardsxxx.py` asserting parse of
      `fixtures/tradingcardsxxx_pokemon.json` and
      `fixtures/tradingcardsxxx_one_piece.json` (load with
      `json.loads(Path(...).read_text())`, call the parse function directly on each
      product — no HTML/BeautifulSoup involved), covering: an `IN_STOCK` item, an
      `OUT_OF_STOCK` item, the one live `PREORDER` item (id `15612158247260`, `"One
      Piece - Deck de Démarrage EX ST30 : Luffy et Ace"`, release `12/09/2026`),
      correct `id`/`url` derivation, and that `category` is
      `"{game_label} {product_type}"` (e.g. `"Pokémon Master Packs"`, `"One Piece
      Decks"`) — not just the bare game label
- [ ] Verify: `.venv/bin/python run.py --site tradingcardsxxx --dry-run`
- [ ] Confirm pre-order states are split: future release date + `available:false` →
      `COMING_SOON`, future release date + `available:true` → `PREORDER` (so the
      `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — note the `COMING_SOON`
      branch is currently unexercised by live data (gotcha #3) while `PREORDER` is
      proven live in-scope; confirm the owner is comfortable shipping the symmetric
      `COMING_SOON` branch as documented-but-unverified-in-scope, same as every
      other Shopify site in this repo
- [ ] Confirm the per-run request count matches the Request budget: **2 requests**
      (`pokemon` × 1 page, `one-piece` × 1 page, `limit=250`), no per-set,
      accessory, `seconde-vie`, `nouveautes-*`, or site-wide `/products.json`
      fetches
- [ ] Keep the default `HttpClient` throttle (~1 req/s) — do not speed it up for
      this site (gotcha #1: this store's Cloudflare edge issued a JS challenge to
      unthrottled back-to-back requests during recon)

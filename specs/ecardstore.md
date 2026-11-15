# Site spec: ecardstore

- **Base URL:** https://ecardstore.fr
- **Listing URL(s):**
  1. WooCommerce Store API, whole catalogue, 4 pages:
     `https://ecardstore.fr/wp-json/wc/store/v1/products?orderby=id&order=asc&per_page=100&page={page}&_fields=<woocommerce.FIELDS>`
  2. Pre-order page (HTML, 1 request): `https://ecardstore.fr/precommandes/`
- **Rendering:** JSON API (Store API) + one small server-rendered HTML page. No headless browser.
- **Cloudflare / bypass rung:** the site sits behind Cloudflare (`server: cloudflare`) but serves
  the project's default browser headers a plain 200 on every URL tried (robots.txt, Store API, product
  pages, `/precommandes/`). Rung 0 (headers) is enough; no `impersonate`, no render. ~12 requests
  total during recon, spaced >= 2 s, no 403/429.
- **robots.txt / rate limits:** no `Crawl-delay`. Disallows `/wp-json/wc/store/` (the Store API itself),
  `/cart/`, `/checkout/`, `/search/`, `/*?s=`, `/*?add-to-cart=`, `/*?orderby=`. Treated as
  information, not a veto (owner's scraping philosophy), but it is the reason to stay lean: 5 requests
  per run, one host, default per-host `RATE_LIMIT_DELAY`. `/precommandes/` is not disallowed. The
  robots file explicitly welcomes AI crawlers and points to `/llms.txt`.
- **Platform notes:** WooCommerce + the plugin `product-pre-orders-for-woo` plus a custom theme
  ("ecard-v2"). Not Shopify. No `_fields`-only trick needed beyond `woocommerce.FIELDS`.
- **Games covered & how distinguished:** sells Pokémon, One Piece, Disney Lorcana, Dragon Ball, Yu-Gi-Oh,
  Riftbound, Altered, Wankul, Rise, Magic. **Single listing for everything** (see "Request budget" on why
  per-category queries lose products). Game is attributed per product from categories/name (rules below).
  Scope = sealed Pokémon + One Piece only; singles and graded cards are excluded.

## Pagination
Store API, `per_page=100` (WooCommerce cap), `page=1..N`, `orderby=id&order=asc` (stable page
boundaries). `X-WP-Total: 387`, `X-WP-TotalPages: 4`. Stop at the first page shorter than 100
(`woocommerce.iter_products` does this; page 4 = 87 items). Use `strict=False` (see Availability/absence
below), `allow_empty=False`. `/precommandes/` has no pagination (all 8 pre-orders on one page).

## Request budget
- **Listings to fetch per run:** the full Store API catalogue (1 listing, 4 pages) + `/precommandes/`
  (1 page).
- **Max page size used:** `per_page=100` (the Store API's enforced cap; 200 is rejected with 400).
- **Estimated requests per run:** 4 (387 / 100 rounded up) + 1 (`/precommandes/`) = **5**.
- **Redundant listings dropped / why not per-category:** measured `?category=pokemon` = 196 items
  (2 pages) and `?category=one-piece-tcg` = 59 (1 page) -> 3 requests, which is cheaper by only one
  request but **loses real sealed products**: the shop forgets the game category on some items
  (EV7 Couronne Stellaire Display `4543` and ETB `4546`, ME05 Nuit Noire ETB `16817` (in stock),
  30e Anniversaire coffrets `18201`/`18203`; 24 non-Lorcana/DBS/Wankul items sit in neither
  category). The memory note applies: category queries never include uncategorised items. So take the
  whole catalogue once.
- **Why `/precommandes/` earns its request:** it is the only place the pre-order flag and the
  **release date** exist; neither is in the Store API (see Availability). Without it an open OP18
  pre-order reads as plain `IN_STOCK` and the `COMING_SOON -> PREORDER` flip never fires.
- **Payload note:** with `_fields` = `woocommerce.FIELDS` page 1 is ~380 KB uncompressed (images array
  is heavy), ~1.5 MB for the 4 pages. Do **not** add `add_to_cart` to the fields (not needed, doubles
  nothing but adds ~40 KB/page). Cloudflare serves `x-store-cache: MISS` with ~1 s server time per page.
- **Dedup note:** no dynamically discovered URLs; the page count comes from `iter_products`.

## Product container
- Store API: JSON array, one object per product (100 per page, 87 on page 4).
- `/precommandes/`: `ul.ecard-preorder-grid > li.product` (**8** products in the fixture; "8 produits
  ouverts à la précommande" in `p.ecard-preorder-count`).

## Field mapping
Parse the Store API with `scraper/woocommerce.py` (`iter_products`, `parse_common_fields`); the product
id is `str(item["id"])` (== WordPress post id), which is also the `post-<id>` class on the
`/precommandes/` `<li>`.

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(item["id"])` (`parse_common_fields`) | "19969" | same id as `li.post-19969` on /precommandes/ |
| name          | `item["name"]`, HTML-unescaped (`parse_common_fields`) | "One Piece Display – OP18 – La Domination de Dieu – FR" | raw API has `&#8211;` |
| url           | `item["permalink"]` | "https://ecardstore.fr/product/one-piece-display-op18-la-domination-de-dieu-fr/" | already absolute |
| price         | `format_price(item["prices"])` | "209,90 €" | minor units ("20990"); currency always EUR; no "coming soon" wording - pending pre-orders carry a real price |
| release       | `/precommandes/`: `li.post-<id> .ecard-preorder-release__date` text | "Sortie le 20 novembre 2026" | **only** for the 8 listed pre-orders; `None` otherwise. Format: `Sortie le <d> <mois fr> <yyyy>`, keep the raw string |
| availability  | derived (below) | PREORDER | |
| image_url     | `images[0].src` (`parse_common_fields`) | "https://cdn.ecardstore.fr/2026/11/2.webp" | |
| category      | `", ".join(category names)` (+ game label, see Game attribution) | "Display, One Piece TCG, Display US" | |
| language      | see Language | "fr" / "en" / "jp" / "kr" / "cn" / None | |

Real extracted samples (from `fixtures/ecardstore.json` + `fixtures/ecardstore.html`, validated with
bs4 + the project's `iter`-free offline parse):
`19969 | Sortie le 20 novembre 2026 | En stock | instock | 209,90 € | One Piece Display - OP18 - La Domination de Dieu - FR`;
`18869 | Sortie le 27 novembre 2026 | Rupture de stock | outofstock | 79,90 € | Bundle Pokémon 30ᵉ Anniversaire 6 boosters - FR`.

## Availability mapping
Two independent signals; **neither is in the Store API except stock**. Evidence from the fixtures:

- The `/precommandes/` page lists exactly the shop's open pre-order campaigns, each with a future
  `Sortie le …` date (it advertises "N produits ouverts à la précommande"). Today: 4 in stock (OP18 FR/US
  Display + Double Packs, release 2026-11-20) and 4 out of stock ("Rupture de stock", releases
  2026-11-27 Pokémon 30e Anniversaire Bundle + Mewtwo coffret, 2026-12-04 One Piece Illustration Box 09/10).
- On the product page, a pre-order shows `ecard-preorder-release__date` ("Sortie le 20 novembre 2026,
  Expédition le jour de la sortie") and WooCommerce classes `instock`/`outofstock`. The Store API for
  `19969` has **no** pre-order marker: `is_on_backorder: false`, `is_in_stock: true`, button text
  "Ajouter au panier", no tag, description is marketing HTML, `extensions` only has a GA id, `tags: []`.
  The `Précommande` category is **not** a tell (see gotchas).

Rules, evaluated in this order, with `pre_ids` = ids found in `/precommandes/`:

- id in `pre_ids` and `is_in_stock` is **false** -> `Availability.COMING_SOON`  (announced, not orderable yet)
- id in `pre_ids` and `is_in_stock` is **true** -> `Availability.PREORDER`  (open, orderable now)
- id not in `pre_ids` and `is_on_backorder` is true -> `Availability.PREORDER`  (backorder = orderable,
  ships later; only live case: `18400` "Display Pokémon 30th Celebration – M6A – Japonais",
  `is_in_stock: true`, `is_on_backorder: true`, meta says "PRÉCOMMANDE – EXPÉDITION PRÉVUE FIN SEPTEMBRE 2026")
- else `is_in_stock` true -> `Availability.IN_STOCK`
- else -> `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** the Store API `is_in_stock` boolean (equivalently
the `instock`/`outofstock` class on the `/precommandes/` `<li>`). `/precommandes/` membership says "this is a
pre-order"; `is_in_stock` says whether it can be ordered now. When a pending pre-order opens, its
`outofstock` flips to `instock` while it stays on the page -> `COMING_SOON -> PREORDER`, firing PREORDER_OPEN.

Tally over the fixture (387 products): OUT_OF_STOCK 206, IN_STOCK 172, COMING_SOON 4, PREORDER 4+1.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** The four
> `Rupture de stock` pre-orders already have a real price (39,90 €, 79,90 €) and a release date, and must
> stay `COMING_SOON` until `is_in_stock` turns true. A price alone does not mean open.

**Edge cases:**
- A pre-order that sells out stays on `/precommandes/` with `outofstock` until the release date passes, so
  "sold out pre-order" and "announced, not yet open" are indistinguishable from this data: both grade
  `COMING_SOON`. Acceptable: a sold-out pre-order that restocks re-fires PREORDER_OPEN, which is
  the right alert either way.
- After the release the item leaves `/precommandes/` (inferred, not yet observed): in stock it becomes
  `IN_STOCK` (the runner fires RELEASED from PREORDER); out of stock it becomes `OUT_OF_STOCK`.
- If the `/precommandes/` fetch fails or yields 0 `li` (the page can legitimately be empty between campaigns, so do **not** raise on 0 `li`; a non-200 or challenge page should raise): a silent
  fallback would downgrade every open pre-order to `IN_STOCK`/`OUT_OF_STOCK`. Put the pre-order page
  **first** in `fetch()` so a failure aborts before yielding. Sanity check: parse the
  `p.ecard-preorder-count` number and assert it equals the number of `li`s (and that `main.ecard-preorder-page`
  exists) to tell "page changed" from "no campaigns".

**Sold-out items are NOT hidden.** 206 of 387 products are `is_in_stock: false` yet still listed (back to
2023-era listings). So **do not set `absence_means_unavailable`**. Disappearance is rare (a deleted product);
the runner's carry-over is correct here. `is_password_protected` is false for all 387 (still
handled by `iter_products`).

## Game attribution (so `filters.is_target` does not drop real products)
`Product.category` must carry the game word, because `filters.is_target` needs "pokemon"/"one piece" in
`name + category`, and the shop leaves it out of the *name* of several sealed Pokémon products.
Measured gap (the core would drop it without help): `16817` "Coffret Dresseur d'Elite – Nuit Noire – ME05 – ETB Français", in stock, categories `Elite Trainer Box (ETB)`, `ME05 Nuit Noire`, `Produits scellés` - no "Pokémon" anywhere. Many others have the word only in the category (`19366` name "Coffret Collection classeur 30ᵉ Anniversaire – FR", category `Pokémon`). Rule, prototyped against the fixture:
1. `pokemon` in category slugs, or "pokemon" in normalised name -> prepend label `"Pokémon"` to category;
2. `one-piece-tcg` in slugs, or "one piece" in name -> prepend `"One Piece"`;
3. else if any slug matches `^(me|ev|eb|sv)-?\d` (e.g. `me05-nuit-noire`, `ev10-5-…`, `me-2-5-…`,
   `couronne-stellaire-ev7`) -> `"Pokémon"` (these set slugs are Pokémon-only; Lorcana uses `set-N-…`,
   Wankul `*-wankul`);
4. else leave category unlabelled (Lorcana, Dragon Ball, Yu-Gi-Oh, Riftbound, Altered, Wankul stay untracked
   by the core, as they should).
Do **not** re-implement `is_target`; the label only makes the game visible. Always keep the joined
category names in `Product.category` too (a "Display"/"Coffret"/"Elite Trainer Box (ETB)"/"Tripacks" word
there also feeds deal-pack typing - check both consumers per the CLAUDE.md `category` warning).
`game_hint` stays unset (multi-game shop).

**Singles / graded exclusion (legit plugin-side scope-out, `japondemande` precedent):** ~32 Pokémon
singles and graded slabs carry the `pokemon` category ("Rhinocorne 61/64 Jungle PSA 10", "Aéromite 13/64
Français", "Terapagos ex alt psa 10"). Drop a product when any slug is in
`{"cartes-gradees", "cartes-a-lunite", "cartes-a-lunite-2", "cartes-pokemon-a-lunite"}` **or** when
`filters.is_card_product(product, config.CARD_KEYWORDS)` is false for a game-labelled product (prototype:
all 32 game-labelled singles fail `is_card_product`; none of the sealed ones do). Prototype result over the
fixture: 251 products pass `is_target`, 216 of them are also `is_card_product` (sealed). Accessories need no
slug list: they fail `is_card_product` unless the title
says "BOOSTER" (e.g. "Sleeve pour BOOSTER ULTRA PRO" `642`, which has no game label so is not a target anyway).

## Language
The title usually says it; the category slug is the backup. Set `Product.language`; leave `None` when
nothing says it (core default = French, right for this shop).
1. Title tags (whole-word, accent-insensitive): `FR`, `Français(e)` -> "fr"; `US`, `EN`, `Anglais`,
   `English` -> "en"; `Japonais(e)`/`Japonnais`/`Japanese`/`JAP`/`JP` -> "jp"; `Coréen(ne)`/`Korean`/`KOREAN`
   -> "kr"; `Chinois(e)`/`Chinese` -> "cn". **Match `EN`/`US`/`FR` only upper-case** (and `en` alone is the
   French preposition: "ETB en français" must read "fr", not "en"). If tags disagree, prefer the
   language *word* over the short code.
2. Else the category slug: `display-us` -> en; `display-japonaise`, `edition-japonaise`,
   `display-edition-japonaise`, `coffrets-edition-japonaise` -> jp; `edition-coreenne`,
   `display-edition-coreenne` -> kr; `produits-chinois`, `display-produits-chinois`,
   `coffrets-produits-chinois` -> cn; `display-francaise` -> fr.
3. Else `None`.
Prototype over the 216 sealed Pokémon/One Piece items: fr 114, jp 45, en 18, cn 15, kr 4, None 20 (all
None are untagged French products - "Coffret Tag-Tag ex", "Coffret ex – ME2.5 …", "One Piece Illustration Box 09"
- or ones my prototype mis-parsed as "en français"). Note the shop mixes **US display** variants of the same
OP set: `19974` "OP18 – The Dominance of God – US" (209,90 €) vs `19969` FR (209,90 €), and Japanese
imports tagged `Japonais`/`Japonaise`/`Japanese`/`SV…` with no language word (`10069` "Display SV9A Heat Wave
Arena Japonaise" has it; `4220` `display-japonaise` slug only). The category names themselves ("Display US",
"Edition Japonaise", "Produits Japonais/Coréens") also flow into `Product.category`, so even without
`language` the core's category-aware French check sees them.

## Implementation notes / gotchas
- **Order of fetch:** fetch `/precommandes/` first -> `pre = {id: release_text}`; then the Store API pages.
  Build each Product from the API item and consult `pre`.
- **`Précommande` category is stale, not a tell.** 6 products carry `precommande` (slug) and 4 of them are
  long-dead listings (`1188` Ultra Premium 151, `2614` EV4 display, `3704`/`3711` EV6 — `outofstock`, old
  "precommande-…" URL). Mapping that category to `COMING_SOON` would mark sold-out 2023-24 items as upcoming.
  Likewise the homepage's ~58 "précommande" hits are nav/menu strings and stickers, not 58 pre-orders:
  `/precommandes/` says 8.
- **Names carry HTML entities** (`&#8211;`, `&rsquo;`) and mixed en dashes; `parse_common_fields` unescapes.
- **Duplicate listing of one set across languages** is by design (FR + US + JP displays), each its own id.
- **Prices:** sell-prices of 800/2,500/3,500 € exist for rare vintage displays (`793` 800,00 € "Display EB08",
  `14138` 3 500,00 € Soleil et Lune Alliance Infaillible) - real, collector stock; the deal layer
  handles implausibility.
- **No release date in the API** (description is marketing HTML with set-specific shipping prose, not parsed);
  `release` comes only from `/precommandes/`. Leave `None` for backorder `18400`.
- **Cloudflare:** no challenge seen. If one appears, climb the ladder (`impersonate = "chrome"`); the Store
  API path is the part robots.txt disallows, so keep cadence modest. `Cache-Control`: Cloudflare shows
  `cf-cache-status: DYNAMIC`, `x-store-cache: MISS`, ~1 s server time/page, so there is no CDN cache to lean on.
- The fixtures are static snapshots (2026-11-15): `fixtures/ecardstore.json` = all 387 products merged from the
  4 API pages, `_fields` = `woocommerce.FIELDS`, with `images` trimmed to the first entry (identical to what the
  parser reads); `fixtures/ecardstore.html` = the `/precommandes/` page.

## Suggested skeleton
```python
LIST_URL = ("https://ecardstore.fr/wp-json/wc/store/v1/products"
            f"?orderby=id&order=asc&per_page={{page_size}}&page={{page}}&_fields={FIELDS}")
PRE_URL = "https://ecardstore.fr/precommandes/"
_SINGLE_SLUGS = {"cartes-gradees", "cartes-a-lunite", "cartes-a-lunite-2", "cartes-pokemon-a-lunite"}

@register
class EcardStore(BaseScraper):
    name = "ecardstore"
    base_url = "https://ecardstore.fr"
    # no game_hint, no throttle_group (WooCommerce, own host), no impersonate,
    # NO absence_means_unavailable (sold-out products stay listed)

    def fetch(self):
        pre = self._preorders()                       # {id: "Sortie le 20 novembre 2026"}; raise on challenge/odd page
        for item in iter_products(self, LIST_URL, strict=False, allow_empty=False, what="all"):
            f = parse_common_fields(item, self)
            if f is None or f.slugs & _SINGLE_SLUGS: continue
            game_label = self._game_label(f.slugs, f.name)       # "Pokémon" / "One Piece" / None
            category = f"{game_label}, {f.category}" if game_label else f.category
            avail = self._availability(item, f.id, pre)           # rules above
            p = Product(id=f.id, name=f.name, url=f.url, price=f.price, release=pre.get(f.id),
                        availability=avail, image_url=f.image_url, category=category,
                        language=self._language(f.name, f.slugs))
            if game_label and not is_card_product(p, config.CARD_KEYWORDS): continue   # singles
            yield p

    def _preorders(self):
        soup = self.soup(self.get(PRE_URL))
        if soup.select_one("main.ecard-preorder-page") is None: raise ValueError("page changed")
        out = {}
        for li in soup.select("ul.ecard-preorder-grid > li.product"):
            m = re.search(r"\bpost-(\d+)\b", " ".join(li["class"]))
            d = li.select_one(".ecard-preorder-release__date")
            if m: out[m.group(1)] = d.get_text(strip=True) if d else None
        return out
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "ecardstore" to SITES in config.py
- [ ] Write sites/ecardstore.py per field mapping above (use `scraper/woocommerce.py`: `iter_products`,
      `parse_common_fields`, `FIELDS`; page size 100)
- [ ] Add tests/test_ecardstore.py asserting parse of fixtures/ecardstore.json + fixtures/ecardstore.html
      (e.g. `19969` PREORDER with release "Sortie le 20 novembre 2026"; `18869` COMING_SOON; `18400` PREORDER via
      backorder; `3704` OUT_OF_STOCK despite the `precommande` category; `16817` Pokémon-labelled; singles like
      `4045`/`14937` absent; `4543` language None vs `19974` "en")
- [ ] Verify: `.venv/bin/python run.py --site ecardstore --dry-run` (expect ~216 sealed tracked products)
- [ ] Confirm pre-order states are split: `/precommandes/` + out-of-stock -> COMING_SOON,
      + in stock -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count is 5 (4 Store API pages + `/precommandes/`), no duplicate fetches
- [ ] Do NOT set `absence_means_unavailable` (206 of 387 products are sold out and still listed)
- [ ] Silent first-run seeding applies (new site): run `--no-notify` once before relying on alerts

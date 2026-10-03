# Site spec: plazatcg

- **Base URL:** https://plazatcg.com  (no www needed)
- **Listing URL(s):** `https://plazatcg.com/3-pokemon` (Pokémon, all sub-categories included) and `https://plazatcg.com/5-one-piece` (One Piece)
- **Platform:** **PrestaShop** (theme with `article.product-miniature`; "Presta Advance Preorder" module). Not Shopify, not WooCommerce: `/products.json` is a 404 and there is no public JSON listing, so `shopify.py` / `woocommerce.py` and `impersonate` / `throttle_group` do NOT apply.
- **Rendering:** server-rendered HTML (plain `requests` works; every request in recon got 200 with a Firefox UA, no Cloudflare/challenge).
- **robots.txt / rate limits:** `User-agent: *` only disallows `?order=`, `?tag=`, `?n=`, `?search_query=` etc. Category URLs and `?page=N` are allowed. No Crawl-delay. No 429 seen after ~12 requests spaced 2 s apart.
- **Games covered & how distinguished:** one category listing per game (`3-pokemon`, `5-one-piece`). Other categories (Lorcana, Magic, Riftbound, Dragon Ball) are separate and must NOT be fetched. Category 3 includes its children (displays, ETB, coffrets, pokébox, tripack/duopack, bundle, blister…). Category 27 "cartes à l'unité" and 26 "cartes gradées" are separate top-level categories, so Pokémon singles are NOT in `3-pokemon` (65 products, all sealed, verified by reading all 6 pages).

## Pagination
Fixed 12 products per page; `resultsPerPage=` / `n=` are ignored (tested `?resultsPerPage=60` -> still 12; `?n=` is also robots-disallowed). Pattern: `https://plazatcg.com/3-pokemon?page=N`.
Stop condition: the page has no `a.next.js-search-link` (`rel="next"`) link. Verified: page 1 has `href="https://plazatcg.com/3-pokemon?page=2"`; page 6 (last) and One Piece page 1 have none. Alternative: fewer than 12 `article.product-miniature`. The header text "65 produits" / "12 produits" gives the total. Cap pages at ~15.

## Request budget
- **Listings to fetch per run:** 2 — `3-pokemon` (6 pages) + `5-one-piece` (1 page).
- **Max page size used:** 12 (the real and only size; no page-size parameter is honoured).
- **Estimated requests per run:** 6 + 1 = **7** (Pokémon 65 products / 12 = 6 pages; One Piece 12 products = 1 page). Grows by 1 per 12 new Pokémon products.
- **Redundant listings dropped:** all sub-categories (`16-display`, `30-etb`, `33-coffret`, `38-pokebox`, `31-tripack-duopack`, `15-bundle`, `14-booster-blister`, `4-displays`, `39-display`, `37-japonais`…) are contained in their parent (every product id seen on the home page in those categories also appears under 3/5). The homepage is not needed (subset only; its pre-order carousel is the same data). `37-japonais` is currently empty ("Aucun produit disponible") and is a Pokémon child anyway.
- **Dedup note:** no dynamic discovery; two fixed URLs. Dedup products by `data-id-product` anyway (items can shift between pages mid-crawl).

## Product container
Selector: `article.product-miniature` (12 per page). Fixture `fixtures/plazatcg.html` is a trimmed file: 28 articles across sections `#pokemon-p1` (12, plus `nav.pagination`), `#op` (12), `#preorder` (1, Riftbound id 2342), `#pokemon-p2-sample` (3 sold-out). Use the `article.` selector: `product-miniature-add-to-cart-form` also contains the substring.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `article["data-id-product"]` | "2169" | also the leading digits of the URL last segment `/(\d+)-[^/]*\.html` |
| name | `a.product-thumbnail img` attr=`alt` | "Pokemon - Duopack - Zarude - Français" | **The visible `.product-title a` text is truncated at ~64 chars with "..." (e.g. "Pokémon - Display - Flammes Fantasmagoriques - ME02 -...") and loses the language suffix.** The img alt holds the full name ("... - ME02 - Français"). Use alt, fall back to the title text. |
| url | `a.product-thumbnail` attr=`href` | "https://plazatcg.com/tripack-duopack/2169-pokemon-duopack-zarude-francais-196214141926.html" | already absolute; use self.absolute() anyway |
| price | `.product-price-and-shipping .price` text | "14,99 €" | present even when sold out |
| release | pre-orders only: `input.pre_order_time_limit` attr=`value` | "2026-10-23 11:12:06" | `YYYY-MM-DD HH:MM:SS`; absent on normal products |
| availability | derived | see below | |
| image_url | `a.product-thumbnail img` attr=`src` (jpg; `<source srcset>` is webp) | "https://plazatcg.com/3253-home_default/pokemon-duopack-zarude-francais.jpg" | |
| category | `"<Game> " + first URL path segment`, e.g. "Pokémon displays", "One Piece coffret" | "Pokémon displays" | **Must contain the game** (`filters.is_target`) and a type word (pack counts). Segments seen: tripack-duopack, pokebox, bundle, deck, displays, display, etb, coffret, booster-blister, autre, accueil, pokemon, one-piece. Generic segments (`autre`, `accueil`, `pokemon`, `one-piece`) carry no type; the name does ("Pokémon - Tripack - …"). |

## Availability mapping
Evidence (all pages of 3-pokemon + 5-one-piece, 77 articles): `<li class="product-flag out_of_stock">Rupture de stock</li>` appears on 65 articles and those have **no** add-to-cart button; the 11 in-stock ones have no flag and a `button.add-to-cart` "Ajouter au panier"; one has `<li class="product-flag new">Nouveau</li>` plus the button. **Sold-out products stay listed** (65 of 77), so `absence_means_unavailable` is NOT needed.

Pre-order: the Advance Preorder module puts a hidden `<input class="pre_order_time_limit" data-id="<id>" value="<release datetime>">` (and an inline script that adds a "PRÉ-COMMANDE" flag client-side) **inside the server-rendered article**. Observed on 3 Riftbound displays (ids 2342-2344): add-to-cart button present, no out_of_stock flag, release 2026-10-23 / 2026-12-04, i.e. orderable. **No Pokémon/One Piece pre-order existed at recon time (2026-10-04); that markup is inferred from the Riftbound one, not observed on these games.** The page-level JS `pre_order_data` JSON also lists pre-order products with `available_date`, but the per-article input is simpler.

- `pre_order_time_limit` input present **and** `.product-flag.out_of_stock` present -> Availability.COMING_SOON (hypothesis, unobserved)
- `pre_order_time_limit` input present **and** `button.add-to-cart` present -> Availability.PREORDER (observed on Riftbound 2342)
- no pre-order input, `button.add-to-cart` present -> Availability.IN_STOCK
- `.product-flag.out_of_stock` ("Rupture de stock"), no button -> Availability.OUT_OF_STOCK

**Orderability signal:** presence of `button.add-to-cart` (equivalently absence of `.product-flag.out_of_stock`) in the article; pre-order-ness is the `input.pre_order_time_limit`.

> Reserve `PREORDER` for pre-orders that have the add-to-cart button. A pre-order with the out_of_stock flag is `COMING_SOON`, so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN. Caveat: a pending Pokémon/OP pre-order may instead simply be unlisted until it opens (unknown); inspect the first real one when it appears.

## Language of imports
Titles carry the language as a suffix: "… - Français", "… - Japonais", "… - Anglais"; JP also appears as "(JP)" / "JP" ("OP16 - The Time of Battle - Japonais" 89,99 €, "Natsucomi 2026 (JP)", "Championnat du Monde Anaheim 2025 - JP..."). Because the visible title is truncated, **use the full img alt** or the language token is lost. Category `37-japonais` exists (child of Pokémon, currently empty). `classify.extract_language` reads these words from the title, so passing the full alt title as `name` is sufficient; no `language_hint` needed (optionally set `jp` when the alt contains "Japonais"/"(JP)").

## Singles mixed in
`5-one-piece` contains promo single cards: "Carte - One Piece – Luffy Pastèque – Natsucomi 2026 (JP)" (flag Nouveau, 39,99 €) and "One Piece - Carte - Magazine Vol.21 Promo Card - Monkey…". Tell them by the standalone token `Carte` in the name (`filters.is_card_product` may already cover it; otherwise skip names matching `\bCarte\b`). `3-pokemon` showed no singles.

## Implementation notes / gotchas
- ~77 Pokémon + One Piece products in total, most sold out; expect few IN_STOCK at any time.
- Type segment in the URL can be `accueil` / `pokemon` (home-assigned); don't rely on it for type.
- Thumbnail anchor and title anchor have the same href; use only `a.product-thumbnail`.
- Price is French ("219,99 €"); pass through as is. UTF-8.
- No JSON helper applies: keep a page cap and treat a non-article page as the end.

## Suggested skeleton
```python
@register
class PlazaTcg(BaseScraper):
    name = "plazatcg"
    base_url = "https://plazatcg.com"
    LISTINGS = [("Pokémon", "/3-pokemon"), ("One Piece", "/5-one-piece")]

    def fetch(self):
        seen = set()
        for game, path in self.LISTINGS:
            for page in range(1, 16):
                url = self.base_url + path + ("" if page == 1 else f"?page={page}")
                soup = self.soup(self.get(url))
                for b in soup.select("article.product-miniature"):
                    pid = b.get("data-id-product")
                    if not pid or pid in seen: continue
                    seen.add(pid)
                    a = b.select_one("a.product-thumbnail"); img = a.select_one("img")
                    name = img.get("alt") or b.select_one(".product-title a").get_text(strip=True)
                    href = self.absolute(a["href"]); seg = href.split("/")[3]
                    sold_out = b.select_one(".product-flag.out_of_stock") is not None
                    pre = b.select_one("input.pre_order_time_limit")
                    if pre: avail = COMING_SOON if sold_out else PREORDER
                    else:   avail = OUT_OF_STOCK if sold_out else IN_STOCK
                    yield Product(id=pid, name=name, url=href, price=price_text,
                                  release=pre["value"] if pre else None, availability=avail,
                                  image_url=img.get("src"), category=f"{game} {seg}")
                if not soup.select_one("a.next.js-search-link"): break
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "plazatcg" to SITES in config.py
- [ ] Write sites/plazatcg.py per field mapping above (plain requests; not Shopify, no impersonate/throttle_group)
- [ ] Add tests/test_plazatcg.py asserting parse of fixtures/plazatcg.html (in-stock 2169 at 14,99 €; out_of_stock samples; Riftbound 2342 for the pre-order branch with release "2026-10-23 11:12:06"; `a.next.js-search-link` present in `#pokemon-p1`)
- [ ] Verify: `.venv/bin/python run.py --site plazatcg --dry-run` (expect ~77 fetched, ~65 Pokémon + 12 One Piece, nearly all OUT_OF_STOCK)
- [ ] Confirm pre-order states are split: out_of_stock + preorder input -> COMING_SOON, button + preorder input -> PREORDER
- [ ] Confirm the per-run request count is 7 (6 Pokémon pages + 1 One Piece), no duplicate fetches

# Site spec: ludifolie

- **Base URL:** https://www.ludifolie.com (bare `ludifolie.com` 301s to `www.`; use `www` everywhere, including `robots.txt`)
- **Platform:** **PrestaShop 8-style theme** (NOT Shopify, NOT WooCommerce) -> plain `requests` HTML. No `scraper/shopify.py`/`woocommerce.py`, no `impersonate`, no `throttle_group`. Plain curl with a Firefox UA got 200 on every request (~12 requests total, 2 s apart); no Cloudflare/Akamai challenge seen.
- **Listing URL(s):**
  - Pokémon (the only TCG of interest the shop stocks): `https://www.ludifolie.com/59-cartes-pokemon?resultsPerPage=200` — 182 products, ALL on one page.
- **Rendering:** server-rendered HTML (no JSON API, no product JSON-LD on listings).
- **robots.txt / rate limits:** standard PrestaShop file. Disallows `?order=`, `?n=`, `?q=`, `?tag=`, `?search_query=`, `controller=search`, `/search`. It does **not** disallow `?resultsPerPage=` or `?page=`. No Crawl-delay. No 429 seen. Do not use the site search or `?order=`/`?n=`.
- **Games covered & how distinguished:** **Pokémon only. The shop has no One Piece at all** (zero "one piece" strings on the home page, on cat 59, 60, 156, 199, 201; the nav lists Pokémon, Magic, Yu-Gi-Oh, Dragon Ball Super, Final Fantasy, Lorcana, Star Wars JCE, etc. but no One Piece category; the site search is robots-disallowed so was not probed). The category `59-cartes-pokemon` is Pokémon-only, so set `Product.category`/game from the listing ("Pokémon"). Several titles omit the word Pokémon ("Booster EB11 Origine Perdue", "Mini Tin Kanto Friend - Pikachu", "Coffret Lucario GX", "Toploader …"), so the category MUST carry "Pokémon" or `filters.is_target` drops them (check against both consumers: game detection and pack-count typing — use e.g. `category="Pokémon"`).

## Pagination
`?resultsPerPage=N` is honoured (default page size 24). Verified: `=100` returns 100 (+ `link[rel=next]` -> `?page=2`; page 2 with `&resultsPerPage=100&page=2` gives the remaining 82), `=200` returns all **182** in one response (200 OK, 1.16 MB, 0.8 s, no `rel=next`). Use `resultsPerPage=200`. Still guard: if `link[rel=next]` is present, follow its `href` (cap ~5 pages). Total count text: "Il y a 182 produits." Stop when there is no `link[rel=next]`.
Do NOT go to absurd values (other shops 403 on `99999`); 200 verified fine here.

## Request budget
- **Listings to fetch per run:** 1 (`59-cartes-pokemon`). It already contains everything Pokémon: boosters, displays, ETBs, coffrets, tins, decks, plus accessories.
- **Max page size used:** `resultsPerPage=200` (default 24; 100 and 200 verified, cap above 200 not probed).
- **Estimated requests per run:** 1 listing x 1 page = **1** (2 only if the catalogue ever exceeds 200 and `rel=next` appears).
- **Redundant listings dropped:**
  - `60-boosters-et-decks` (child of 59, 42 products): strict subset of 59 (first 24 are the same ids) — dropped.
  - `199-precommandes-jeux-de-societe` (54 products, global pre-order feed) and `201-nouveautes-…` (242): cross-game, contain **no Pokémon** today (199 holds Cyberpunk, Star Wars Unlimited, board games). A Pokémon pre-order appears in cat 59 itself with the same availability class (generic markup), so not needed. Could be added as a 2nd request purely as an early-warning feed if the owner wants newly-added pre-orders before they reach cat 59 — not evidenced to be needed.
  - No One Piece listing exists.
  - No per-product detail fetches (stock/preorder/release readable from the listing).
- **Dedup note:** URLs are static; nothing discovered dynamically. Each article repeats the product link in two `<a>` tags (image + title); use the title one.
- **Payload note:** 1.16 MB HTML per run (~288x/day) — it is a single request, but heavy; fine for one request.

## Product container
Selector: `article.js-product-miniature` (182 on the `resultsPerPage=200` page; 24 at default size). Fixture has 18 hand-picked articles (16 from cat 59, 2 preorder samples from cat 199) wrapped in `<div class="listing">`.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `article["data-id-product"]` (same as first number in URL `/(\d+)-`) | "24554" | stable PrestaShop id |
| name | `a.product-miniature__title` text (strip) | "Pokemon ME04 : Chaos Ascendant - 36 Boosters" | **not truncated** (also in `img[title]`/`alt`) |
| url | `a.product-miniature__title` attr=`href` | "https://www.ludifolie.com/24554-pokemon-me04-chaos-ascendant-36-boosters.html" | already absolute; use `self.absolute()` anyway |
| price | `.product-miniature__price` text | "209,90 €" | present even when sold out. `.product-miniature__discount-price` is an (empty here) sibling for promos |
| release | `.product-miniature__stock-date` text (only on pre-orders, optional) | "Disponible le 30/10/2026" | format `Disponible le DD/MM/YYYY`; strip the prefix. Some pre-orders have no date (e.g. "Quorum": label "Précommande" only) |
| availability | `.product-miniature__stock` modifier class (below) | PREORDER | |
| image_url | `img.product-miniature__image` attr=`data-full-size-image-url` (fallback `src`) | "https://www.ludifolie.com/65730-home_default/pokemon-me04-chaos-ascendant-36-boosters.jpg" | `src` is the `default_md` variant, also fine; images are not lazy-placeholders |
| category | constant from the listing: "Pokémon" | "Pokémon" | the miniature carries no category; page breadcrumb is "Jeux de cartes > Cartes Pokémon" |

Also available: `.product-miniature__excerpt` ("Display de  36 Boosters Pokémon ME04 Chaos Ascendant en Version Française, Port OFFERT !") — not needed, but it confirms language/pack count if wanted (do not scrape descriptions per project convention).

## Availability mapping
Signal = the modifier class on `p.product-miniature__stock.ludi-availability` (label in `.product-miniature__stock-label`):
- `ludi-availability--preorder` (label "Précommande", optional `.product-miniature__stock-date` "Disponible le 30/10/2026") -> `Availability.PREORDER` — **orderable now**: on the product page of a preorder (Cyberpunk Booster, id 24456) `#product-availability` = "Disponibilité : Précommande" and the `button[data-button-action=add-to-cart]` "Ajouter au panier" is enabled (no `disabled`); the listing form also has an add-to-cart button.
- `ludi-availability--in_stock` ("En stock") -> `IN_STOCK`
- `ludi-availability--last_remaining_items` (label still "En stock", low stock) -> `IN_STOCK`
- `ludi-availability--unavailable` ("Rupture de stock") -> `OUT_OF_STOCK`. **Sold-out products stay listed with their price** (168 of 182 Pokémon products are "Rupture de stock" — they are not removed), so `absence_means_unavailable` is NOT needed.
- Unknown/missing class -> `UNKNOWN`/fallback by label text ("Précommande" / "En stock" / "Rupture").
- `COMING_SOON`: no "announced but not orderable" state was observed on this site (evidence: all 54 items on the pre-order feed are `--preorder` with working cart; none are `--unavailable` with a future date). So COMING_SOON is never emitted. Caveat: if a not-yet-open pre-order is ever shown as `--unavailable` with a `stock-date`, it would read as OUT_OF_STOCK; handle by treating `unavailable` + a `.product-miniature__stock-date` present as `COMING_SOON` (speculative, unobserved — harmless to include).

**Orderability signal:** the `ludi-availability--preorder` / `--in_stock` / `--last_remaining_items` class (mirrored by an enabled add-to-cart button).

> Reserve `PREORDER` for orderable pre-orders: here the preorder class comes with a live add-to-cart, so `PREORDER` is correct. Pokémon products currently carry no `--preorder` item (the closest are the "Pack 2 Boosters Août 2026" `--unavailable` and "Octobre 2026" `--in_stock`, i.e. already released), so the preorder branch is validated on non-Pokémon items from the global feed only (same markup).

## Language
The shop sells French stock; titles carry no language tag, e.g. "Pokemon ME04 : Chaos Ascendant - 36 Boosters" -> `scraper.classify.extract_language` returns `None` (core default French = correct). Where present it reads: "Elite Trainer Box 3.5 Légendes Brillantes Ho-Oh VF" -> `fr`, "Cyberpunk … Booster FR" -> `fr`. No JP/KR/CN/EN imports seen in the 182 Pokémon items (no "japonais"/"VO" etc.). No `language_hint` needed.

## Product types / category notes
Cat 59 mixes sealed product with **accessories/merch (not singles)**: protège-cartes/sleeves ("65 Protège Cartes", "100 Protège Cartes Standard Ultra Pro"), portfolios/binders/classeurs, "Toploader", deck box, playmat, plush ("Peluche Sac à Dos Pikachu"), "Calendrier des Fêtes". Yield everything; the core filters/types them. **No single cards** seen in the 182 items. Ambiguities for the type classifier: "Coffret …" (many distinct products), "Pokébox/Mini Pokebox", "Tin Cube", "Boîte Surprise", "Pack 2 Boosters <Mois> 20XX" (a blister-like pack), "Lot de 6 Boosters" (bundle), "Duo Pack". Titles use `-`/`:` separators and a mix of "Pokemon"/"Pokémon" (unaccented in many; `filters` normalises). Approx counts: 182 Pokémon-category items, of which ~100 are sealed product (boosters, 36-booster displays, ETB "Coffret Dresseur d'Elite", coffrets, pokéboxes, mini tins, decks); the rest accessories. Only ~14 are currently orderable. **One Piece: 0.**

## Implementation notes / gotchas
- Plain `requests`, project default UA works. Read fixture as **bytes** in tests.
- Prices are `NNN,NN €` strings; keep raw.
- `BaseScraper` needs no `throttle_group`/`impersonate` (not Shopify).
- Hyphens in titles include non-breaking hyphen `‑` (U+2011) in some names (e.g. "Ampibidou‑ex") — don't normalise in the plugin.
- Because only Pokémon exists, the scraper should still not re-implement `is_target`; just set `category="Pokémon"`.
- Fixture note: `fixtures/ludifolie.html` = 16 articles from cat 59 + 2 preorder articles (Cyberpunk Booster FR with date, Quorum without date) from cat 199, so tests cover all four classes (`--unavailable`, `--in_stock`, `--last_remaining_items`, `--preorder` with/without date).

## Suggested skeleton
```python
@register
class Ludifolie(BaseScraper):
    name = "ludifolie"
    base_url = "https://www.ludifolie.com"
    LISTING = "/59-cartes-pokemon?resultsPerPage=200"
    CATEGORY = "Pokémon"

    def fetch(self):
        url = self.absolute(self.LISTING)
        for _ in range(5):                       # follow rel=next defensively
            soup = self.soup(self.get(url).text)
            for art in soup.select("article.js-product-miniature"):
                p = self._parse(art)
                if p: yield p
            nxt = soup.select_one("link[rel=next]")
            if not nxt: break
            url = nxt["href"]

    def _parse(self, art):
        pid = art.get("data-id-product"); a = art.select_one("a.product-miniature__title")
        if not (pid and a): return None
        st = art.select_one(".product-miniature__stock"); cls = st.get("class", []) if st else []
        if "ludi-availability--preorder" in cls: av = PREORDER
        elif "ludi-availability--in_stock" in cls or "ludi-availability--last_remaining_items" in cls: av = IN_STOCK
        elif "ludi-availability--unavailable" in cls: av = OUT_OF_STOCK
        else: av = UNKNOWN
        date = art.select_one(".product-miniature__stock-date")   # "Disponible le 30/10/2026"
        ...
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "ludifolie" to SITES in config.py
- [ ] Write sites/ludifolie.py per field mapping above (plain requests, PrestaShop, base `https://www.ludifolie.com`, category "Pokémon")
- [ ] Add tests/test_ludifolie.py asserting parse of fixtures/ludifolie.html (18 articles; 24554 OUT_OF_STOCK 209,90 €; 25293 IN_STOCK; 18168 IN_STOCK (last_remaining); 24456 PREORDER release "Disponible le 30/10/2026"; 24468 PREORDER no date)
- [ ] Verify: `.venv/bin/python run.py --site ludifolie --dry-run` — expect ~182 fetched, ~14 orderable
- [ ] Confirm availability split by `ludi-availability--*` class (preorder -> PREORDER; no COMING_SOON observed)
- [ ] Confirm 1 request per run (`resultsPerPage=200`, no extra fetches, no One Piece listing exists)

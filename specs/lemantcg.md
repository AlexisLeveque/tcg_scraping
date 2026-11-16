# Site spec: lemantcg

- **Base URL:** https://lemantcg.fr  (Shopify, "Léman TCG"; vendor field is the distributor `asmodee`, NOT a game)
- **Listing URL(s):** one store-wide root listing is NOT usable (8 921 products, ~7 088 of them singles -> 36 pages). Use a *covering set of sealed collections* + the newest page of the root (see Request budget):
  - `/collections/precommandes-1/products.json?limit=250`  (16 products)
  - `/collections/produits-scelles/products.json?limit=250&page=1..2`  (259 products)
  - `/collections/one-piece/products.json?limit=250`  (100 products)
  - `/collections/japonais/products.json?limit=250`  (50)
  - `/collections/chinois/products.json?limit=250`  (51)
  - `/collections/pokebox-et-tin/products.json?limit=250`  (39)
  - `/products.json?limit=250` page 1 only (`head_only=True`; newest 250 by `published_at` desc, ~3 months)
- **Rendering:** Shopify JSON API (`products.json`), no HTML scraping.
- **Rung that works:** `curl_cffi` `impersonate="chrome"`. My very first request (plain `curl` with a Firefox UA, `products.json?limit=250&page=1`) answered **429 `local_rate_limited`**; the same URL through `curl_cffi` chrome 60 s later answered 200, and all ~12 later chrome requests (spaced 4 s) were 200. Plain `curl` was not retried (the IP is shared with production cron, so the 429 may be a contaminated reading rather than a fingerprint refusal). Either way every Shopify site already needs `impersonate = "chrome"` + `throttle_group = "shopify"` (enforced by `tests/test_throttle_groups.py`).
- **robots.txt / rate limits:** standard Shopify robots (Allow `/`, only cart/checkout/admin/search-ish paths disallowed; no Crawl-delay). Mentions agents.md / UCP endpoints; nothing restricting `products.json` or `collections/*/products.json`. `collections.json` is also public (used for recon only).
- **Games covered & how distinguished:** multi-game shop (Pokémon, One Piece, Lorcana, MTG, Riftbound, Dragon Ball, Naruto Kayou, Topps F1, Yu-Gi-Oh, Star Wars…). **There is no structured game field**: `vendor` is `asmodee`/`ASMODEE`/`Léman TCG`, `product_type` is a *type* (`ETB`, `coffret`, `Display`…) and is **empty for 216/690 products incl. every One Piece sealed item**, tags are shelf/language labels. The game must be inferred from the title (see Field mapping > category). Sealed Pokémon is by far the main content; One Piece sealed ~87 listings (mostly sold out).

## Pagination
Shopify standard: `?limit=250&page=N`, stop when a page returns < 250 products. Use `scraper.shopify.iter_collection_products(self, handle, strict=True)`; the root uses `iter_collection_products(self, None, head_only=True, max_pages=1)` (only page 1; the root is ordered `published_at` DESC, verified monotonic, so page 1 = newest 250). Only `produits-scelles` (259) needs a 2nd page (page 2 = 9 products) — the only multi-page listing (259 > 250), so budget 2 requests for it.

## Request budget
- **Listings to fetch per run:** 7 listings = `precommandes-1`(1) + `produits-scelles`(2 pages) + `one-piece`(1) + `japonais`(1) + `chinois`(1) + `pokebox-et-tin`(1) + root page 1 (1).
- **Max page size used:** `limit=250` (Shopify cap; confirmed, root page 1 returned exactly 250).
- **Estimated requests per run:** **8** (1 + 2 + 1 + 1 + 1 + 1 + 1). At the 2.0 s Shopify group delay ≈ 16 s of the shared clock — in line with other Shopify sites (~4–10).
- **Why this set (measured, 2026-11-15):** the catalogue is 8 921 products ≈ 36 root pages, of which ~96 % are singles (`product_type=carte`, 351 of the 690 products I pulled) — rejected. No single collection holds all sealed stock: `produits-scelles` (the obvious one, 259 products, all sealed Pokémon, no singles, no OP) **misses** the `précommandes` Pokémon/OP items (EB05 One Piece display, ME06 bundle/UPC…: 12 of 16 `precommandes-1` products are not in it), all One Piece, most JP/KR/CN displays and every Pokébox/mini-tin. I then checked what the 7 listings leave uncovered against the two newest root pages (500 products, Jun–Nov 2026): the only sealed Pokémon/OP items outside the union were Coffret Exagide / Coffret Kyurem (tag `old`), `PACK Pokémon 30 ANS - Vague 1` and an `out`-tagged 2024 Zarude duopack — i.e. effectively complete. Root page 1 earns its request as the safety net for a brand-new product not yet filed in a collection (a hot pre-order is always the newest `published_at`; EB05 / ME06 / ME05.5 items were all in it).
- **Redundant listings dropped:** `booster`/`coffret`/`etb`/`display`/`tripack`/`bundle`/`upc-spc`/`case-carton-scelle` type collections (overlap `produits-scelles`; not individually verified as subsets, but root p1 + `précommandes` catch anything new); per-set collections `me*`/`ev*`/`eb*` (full of singles, 200+ items each); `all` / `all-products-protectmyorder-excluded` (8 9xx products); `rupture` ("Épuisé", sold-out shelf — we need in-stock transitions, not this); `cartes-gradees` (graded — out of scope).
- **Dedup note:** the listings overlap heavily (the 7 listings return ~690 unique products over ~1 000 rows): **dedupe by product `id` across listings** (`seen` set, as `kurostar` does), not by handle per listing. Collection handles are static (hard-code them; no discovery request). Do not discover collections dynamically.
- **Risk:** `produits-scelles` is at 259 → it is already 2 pages; if the shop curates new shelves (e.g. a `one-piece-francais` / `precommandes-2`) the set needs a revisit. A collection could be renamed → `iter_collection_products(strict=True)` raises on a 404/non-JSON so a vanished handle goes red rather than silently empty.

## Product container
Shopify product dict from `products[]` (JSON), 250 per page. In `fixtures/lemantcg.json` (`{"products":[...]}`, 528 de-duplicated products = the union of the 7 listings above + 8 sample singles; fixture is large, ~0.9 MB, kept whole so tests see real multi-variant / tag / language variety).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(p["id"])` | `"…"` (Shopify numeric id) | via `parse_common_fields` |
| name | `p["title"]` stripped | `Coffret Dresseur d'Elite / ETB - Règne Delta ME06 🇫🇷` | keep the flag emoji (it is the language evidence the core/classifier reads) |
| url | `f"{base_url}/products/{handle}"` | `https://lemantcg.fr/products/coffret-dresseur-delite-etb-regne-delta-me06` | via `parse_common_fields` |
| price | **`variants[0].price`** formatted `"119.90 €"` (see multi-variant) | `119.90` | storefront shows `€119,90` — identical (see VAT) |
| release | none | `None` | No release date anywhere in body/tags (see below) |
| availability | derived | see mapping | |
| image_url | `images[0].src` | CDN URL | via `parse_common_fields` |
| category | `"<Game> > <product_type>"` | `Pokémon > ETB`, `One Piece > Display` | **must carry the game** — see below |
| language | title flag/words, then tags | `fr`, `jp`, `kr`, `cn`, `en` | see below |

### Lessons checks (explicit findings)
1. **VAT.** `variants[].price` is the **TTC (tax-inclusive) price**: product page `/products/coffret-dresseur-delite-etb-regne-delta-me06` shows `€119,90` (+ `<meta product:price:amount content="119,90">`, JSON-LD offer `"price":"119.90"`); `products.json` says `119.90`. No VAT correction needed. (`taxable` is True on 440 / False on 134 variants — False are margin-scheme/used singles; irrelevant, price is what is displayed.)
2. **Multi-variant products (sealed).** 30 of 537 non-single products have >1 variant and they genuinely **fold different SKUs**:
   - JP/KR/CN displays: `Display (30 boosters)` **and** `Booster` (e.g. `Display de 30 boosters sv9a … JAPONAIS`: `Display 129.90 available=False`, `Booster 4.00 available=True`). `cheapest_orderable_price` / `any(available)` would alert the **display** as "in stock at 4.00 €" while the display is sold out — a false deal. Likewise `Display de 30 boosters SV6`: display True 100.90, booster False 2.70.
   - FR displays / loose boosters: `1` vs `6 (case scellée)` / `36` / `4 (carton scellé)` (a case/carton at 6× the price). Unit is always first.
   - ETB/coffret: `Propre` vs `Abimé/Abimée` (clean vs damaged box, damaged is cheaper). Clean is always first.
   - `Booster en loose - Scarlet & Violet - JAPONAIS`: 9 variants, one per set (sv2D…sv9), not a size ladder.
   **Rule: the product the title names is `variants[0]` in every sealed case observed** (Display / `1` / `Propre` / `Coffret`). Take price **and** availability from `variants[0]` only — **do not** use `cheapest_orderable_price` / `any(available)` here (the opposite of the usual multi-variant advice; it would price the 4 € booster or the 60 € damaged box as the product). Residual: the 9-variant per-set loose-booster product has variants[0]=sv2D (sold out) while others are orderable — acceptable false-negative, note it.
3. **Language & release date in the body.** Body (`body_html`) never states a release date and never says "précommande" (0 of 515 sealed bodies; the 57 hits on "sortie" are the phrase "sortie de coffret/display" for loose boosters — **not a date, do not parse**). 23 bodies are empty (e.g. the OP EB05 pre-order). Language appears (a) as the **🇫🇷 flag in the title** (301/515 titles; the project's classifier already reads it), (b) as title words `JAP`/`JAPONAIS`/`JPN` (95), `Coreen` (9), `Chinois`/`CN`/`CH` (52), `EN`/`ANGLAIS` (16), `FR`; One Piece titles often have none (`Display … EB05 Heroines Edition vol.2`, `Double Pack - ONE PIECE OP15 …`), and (c) body `Version Française` / `Version JAP` / `Version Coreen` / `Version CH` on loose boosters, and tags `japonais` / `chinois` (tag-vs-title **contradiction: `Coreen` Korean displays carry the `japonais`+`scelles` tags**, so title word beats tag). Recommended `language`: title `🇫🇷`/`\bFR\b` -> `fr`; title `Coreen` -> `kr`; `JAP|JAPONAIS|JPN` -> `jp`; `Chinois|\bCN\b|\bCH\b` or tag `chinois` -> `cn`; `\bEN\b|ANGLAIS` -> `en`; else `None` (do not assume — One Piece untagged items are a mix of FR/JP/EN). No release `release` string is available, so `release=None`.
   **Pre-order banner staleness:** there is no banner text. The only pre-order signal is the tag `précommandes` (below), which can go **stale**: two Lorcana Chapitre 13 items published 2026-06-10 still carry it though Chapitre 14 is now the pre-order. No Pokémon/OP item observed stale (all 7 tagged Pokémon/OP items were published 2026-10-19/27), but the risk is real. No footer boilerplate "précommande" text exists in the JSON.
4. **Structured fields vs title.** Tags/`product_type` are shelf labels, not facts: `product_type` is `''` for all One Piece and all JP/KR/CN displays (so **never** build the category from `product_type` alone); `vendor` = `asmodee` for everything; tag `scelles`/`japonais`/`chinois` are the only reliable language/format tags; `précommandes` is the only pre-order tag. Contradictions: `Coreen` ⊂ tag `japonais`; `product_type='booster japonais'` for a *Coffret Deck Spécial Dracaufeu VSTAR* (it is a deck coffret); `product_type='case blister'` for a *Carton de 12 tripacks*; `product_type='coffret'` for *Pokebox*-like items; `Tripack` vs `tripack` casing. Use the title for type where it matters (the core's classifier does) and `product_type` only as a fallback.

### category (game + type)
`category = f"{game} > {product_type}"` (kurostar pattern; omit the type half when empty), because the core reads `category` for **both** game detection (`filters.is_target`) and pack-count typing — a bare `product_type` (`ETB`, `coffret`) carries no game and the title often has none either (`Coffret Dresseur d'Elite / ETB - Règne Delta ME06 🇫🇷`, `Booster en loose - EB9 Epée et Bouclier…` contain neither "Pokémon" nor "One Piece"), so a category without the game would drop ~85 % of real Pokémon sealed items, exactly the kairyu failure. Game rule, checked over the 909 products I pulled (pk 414 / op 87 / other-games 33 / singles+events 375):
- **One Piece** if title matches `one\s?piece` (87 sealed+singles; every One Piece product has the words in its title; `EB0x` and `OPxx` also occur in Pokémon-looking codes so do NOT key on codes).
- **skip (return None) other games**: title or tags match `lorcana|mtg|magic the gathering|riftbound|dragon ?ball|naruto|kayou|topps|yu-?gi-?oh|star wars|funko|pop mart|ravensburger` (33 seen; `précommandes` and root p1 contain Lorcana/MTG/Riftbound/Naruto sealed). This scopes out a class of foreign games the core cannot tell apart from Pokémon once the category says "Pokémon"; it is not re-deciding the keyword target.
- else **Pokémon** (the shop's sealed shelves are 100 % Pokémon besides the games above — the 414 remaining titles contained only Pokémon products, plus non-sealed items below).
Scope out classes the core cannot distinguish (like japondemande drops singles):
- **Singles**: `product_type == "carte"` (351/690 in the union; none in `produits-scelles`, 12 in `one-piece`), or title ` - Carte One Piece`/`carte one piece`/`^[a-z0-9]{2,5}-\d+ - ` (One Piece singles like `op09-034 - Perona - Carte ONEPIECE`), or tags ending `-carte` (`me04-carte`…). Plus graded singles (`CCC 9`, PSA vendor, collection `cartes-gradees`).
- **Non-sealed noise** appearing in the root page: `PAF dd.mm.yyyy` / `League Challenge …` / `Draft Night` (in-store events, tournament entries priced 6 €), `Phoenix Shield|Ultra PRO` accessories (type `Toploader`/`Protections`/`Classeur`), apparel/merch (`casquette`, `Gourde`, `Mug`, `Serviette`, `Puzzle 4D`, `Figurine`/`Model Kit`/`POP MART`/`Funko`), `DERIVES` tag. Exclude on `product_type` ∈ {carte, Protections, Toploader, Classeur, casquette, Figurine, Tapis*…} / tag `DERIVES` and the event title patterns.
- Keep: sealed boosters (`Booster en loose …` single boosters ARE sealed product the core can type), displays, ETB, tripack/duo pack, bundle, coffrets, pokebox/mini tin, decks, UPC.

## Availability mapping
- `précommandes` tag **and** `variants[0].available == False` -> `Availability.COMING_SOON` (announced, not yet orderable). Seen live: `Display de 24 boosters - ONE PIECE EB05 - Heroines Edition vol.2` (199.90, False), `Collection Ultra-Premium / UPC - 30e anniversaire ME05.5` (500.00, False), `Display de 36 boosters - Règne Delta ME06` (239.90, False).
- `précommandes` tag **and** `variants[0].available == True` -> `Availability.PREORDER` (open, orderable now). Seen live: `Coffret Dresseur d'Elite / ETB - Règne Delta ME06` (119.90, True), `Bundle … ME06` (49.90, True), `Tripack … ME06` (21.90, True), `Coffret Premium Métamorph - 30e anniversaire ME05.5` (100.00, True).
- no pre-order tag and available -> `Availability.IN_STOCK`
- no pre-order tag and not available -> `Availability.OUT_OF_STOCK` (sold-out items stay listed — 478/537 non-single products are unavailable — so `absence_means_unavailable` stays **False**).

**Orderability signal (state which field decides it):** `variants[0].available` (Shopify boolean) decides pending -> open. The pre-order tell itself is the **tag `précommandes`** (a bare tag; no body text, no price convention, no variant naming; product handle is a slug of the title, so no `preco` prefix either). The Add-to-cart button on the storefront reads "Ajouter au panier" on an open pre-order (verified on the ME06 ETB page) — there is no separate "Précommander" label, so the page text adds no information beyond `available`. I could not observe a pending->open flip live; it is inferred from the 7 live pairs above where the tag co-occurs with both `available` values (the ME06 display False next to the ME06 ETB True; the shop opens SKUs individually).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A tagged pre-order whose variant is `available:false` is `COMING_SOON`, not `PREORDER` — even though it has a price. The engine fires `PREORDER_OPEN` only on the `COMING_SOON → PREORDER` transition (`scraper/diff.py`); classifying the pending ones as `PREORDER` up front would swallow the alert. Caveat: `available:false` + tag can also mean *sold out* after an allocation sells (the tag is not removed at release either — see staleness), which then reads `COMING_SOON` rather than `OUT_OF_STOCK`; for the alert path both are silent (`NOTIFY_ONLY_ORDERABLE`), so the cost is cosmetic.
>
> **Stale-tag guard (recommended, cheap):** treat `précommandes` as a live pre-order only when `published_at` is within ~120 days (the Lorcana Ch.13 items are 158 days old and still tagged); older tagged items fall through to IN_STOCK/OUT_OF_STOCK. Without it a released product that keeps the tag stays `PREORDER` instead of `IN_STOCK` and never fires `RELEASED`. `published_at` is present on every product. No Pokémon/OP item needed this at recon.

## Implementation notes / gotchas
- **Shopify tags:** class sets `throttle_group = "shopify"` and `impersonate = "chrome"`.
- **Sold-out items remain listed**, so `absence_means_unavailable` = False (default).
- **`produits-scelles` alone is a trap**: it looks like "the sealed shelf" (379 products per `collections.json`, 259 returned over `products.json` — the count includes unpublished/hidden) yet excludes all One Piece, all pre-orders and most imports. The 7-listing union above is what covers the catalogue.
- **Singles are in the One Piece shelf** (12 `carte` items in `one-piece`) and dominate root page 1 (153/250 are `product_type=carte`): filter them out in the plugin (class scope, not game keyword gating), else they flood the tracked set (e.g. `ST15-002 SP - Edward Newgate - Carte ONEPIECE`).
- Product titles carry `🇫🇷`; some have trailing/double spaces (`Quête … rescousse  - …`) — collapse whitespace.
- Handles are slugs of the current title (frozen at creation); don't read state from the handle.
- `compare_at_price` is present on some variants (Black Friday tag `blackfriday`); ignore, report the live `price`.
- Body text contains a standing disclaimer `ÉTAT PARFAIT NON-GARANTI … 1 PAR FOYER, SINON ANNULATION DE LA COMMANDE` on pre-orders: informational only, not a state signal.
- Many sealed items are **sold out for months** (478 of 537); only ~59 are orderable at any time, so alerts will be mostly PREORDER_OPEN/BACK_IN_STOCK on a handful of SKUs.

## Suggested skeleton
```python
@register
class LeManTCG(BaseScraper):
    name = "lemantcg"
    base_url = "https://lemantcg.fr"
    throttle_group = "shopify"
    impersonate = "chrome"

    # (handle, head_only). handle None = root. produits-scelles spans 2 pages automatically.
    LISTINGS = ["precommandes-1", "produits-scelles", "one-piece", "japonais",
                "chinois", "pokebox-et-tin"]

    def fetch(self):
        seen = set()
        for handle in self.LISTINGS:
            for p in iter_collection_products(self, handle, strict=True):
                yield from self._once(p, seen)
        # newest 250 root products: safety net for a product not yet in a collection
        for p in iter_collection_products(self, None, head_only=True, max_pages=1):
            yield from self._once(p, seen)

    def _parse(self, p):
        # skip singles/accessories/events/other games (class scope), then
        f = parse_common_fields(p, self.base_url)       # variants[0] price/available (title SKU)
        game = "One Piece" if ONEPIECE_RE.search(title) else "Pokémon"
        category = " > ".join(x for x in (game, p["product_type"]) if x)
        preorder = "précommandes" in tags and published within ~120 d
        if preorder: availability = PREORDER if f.available else COMING_SOON
        else:        availability = IN_STOCK if f.available else OUT_OF_STOCK
        # language: 🇫🇷/FR -> fr, Coreen -> kr, JAP|JAPONAIS|JPN -> jp, Chinois|CN|CH or tag -> cn, EN -> en
```
`parse_common_fields` already reads `variants[0]`, which is the correct choice for this shop (do not switch to `cheapest_orderable_price`).

## Ready-to-go checklist for the implementation agent
- [ ] Add "lemantcg" to SITES in config.py
- [ ] Write sites/lemantcg.py per field mapping above (throttle_group="shopify", impersonate="chrome")
- [ ] Add tests/test_lemantcg.py asserting parse of fixtures/lemantcg.json (`{"products":[…]}`): ME06 ETB -> PREORDER (119.90 €, avail True), ME06 display -> COMING_SOON (239.90, False), OP EB05 display -> COMING_SOON (199.90), JP display `…sv9a…` priced from variants[0] (129.90, OUT_OF_STOCK not IN_STOCK via the 4 € booster), a Lorcana pre-order skipped, singles skipped, category carries "Pokémon"/"One Piece"
- [ ] Verify: `.venv/bin/python run.py --site lemantcg --dry-run`; compare the tracked count to the ~540 non-single sealed products in the fixture
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON, open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count is 8 (6 single-page collections + produits-scelles ×2 … i.e. 1+2+1+1+1+1+1) and that products are deduped by id across listings

# Site spec: ludotrotter

- **Base URL:** https://ludotrotter.fr (no `www` needed; 200 directly)
- **Listing URL(s):**
  - Pokémon: `https://ludotrotter.fr/categorie-produit/magasin/cartes/pokemon/` (69 products)
  - One Piece: `https://ludotrotter.fr/categorie-produit/magasin/cartes/one-piece/` (32 products)
- **Platform:** WordPress + WooCommerce (Divi theme, WooCommerce "multishop" plugin; uploads under `/sites/4/`). **NOT Shopify.**
- **Rendering:** server-rendered HTML (plain `requests` is fine; curl with a Firefox UA returned 200 on every page, no Cloudflare/challenge seen).
- **WooCommerce Store API is closed:** `/wp-json/wc/store/v1/products` and `/wp-json/wc/v3/products` both answer `401 rest_not_logged_in`. So `scraper/woocommerce.py` (Store API helper) cannot be used; this is an HTML scraper (like `sites/ultrajeux.py`). Sitemap `product-sitemap.xml` exists but has no stock/price, so it is no use.
- **robots.txt / rate limits:** Yoast robots: `Disallow:` empty for `*` (only wc-logs/uploads/wp-admin disallowed). No rate-limit headers seen; ~25 requests in the recon with 2 s spacing, no 429.
- **Games covered & how distinguished:** one listing URL per game (category tree `magasin/cartes/<game>/`), so set `game_hint` per URL is possible, but titles also end with `– Pokémon` / `– One Piece Card Game`, so the core's detection works too. The parent category includes its child categories (booster, display, ETB, coffret, precommande, accessoires…), so one parent URL per game is the full covering set. Other games on the shop (Lorcana, Star Wars, Magic, Altered, FaB, Gundam, Yu-Gi-Oh…) are separate category trees; do not fetch.

## Pagination
- **12 products per page, not changeable.** Tried `?per_page=100` and `?posts_per_page=100`: both ignored (12 returned). No API alternative.
- Page N: `<listing>/page/N/` (WooCommerce permalink style: `.../pokemon/page/2/`). Default order is "Trié du plus récent au plus ancien" (newest first).
- Stop condition: `p.woocommerce-result-count` reads `Affichage de 1–12 sur 69 résultats`; total = last number, pages = ceil(total/12) (Pokémon 6, One Piece 3). Or stop when the page has no `li.product`/no `a.next` (`nav.woocommerce-pagination a.next`). Page past the end 404s, so use count math or the next link; also cap pages (e.g. 15).
- A single-page category prints `2 résultats affichés` (no "sur N") and no pagination nav (e.g. `precommande-poke`), so handle the missing-total case.

## Request budget
- **Listings to fetch per run:** 2 (Pokémon parent category, One Piece parent category), fully paged.
- **Max page size used:** 12 (the real and only cap; param overrides ignored).
- **Estimated requests per run:** Pokémon ceil(69/12)=6 + One Piece ceil(32/12)=3 = **9** (no discovery request; the category URLs are hard-coded). Compute pages from the result-count on page 1, then fetch 2..N.
- **Redundant listings dropped:** the sub-categories (`precommande-poke`, `precommande-op`, `boite-de-booster-*`, `elite-trainer-box`, …) are subsets of the parent, so none are fetched. The global `categorie-produit/precommandes-generale/` feed (168 products / 14 pages, all games mixed) is too fat. `precommande-poke` currently holds only 2 stale ME04 items.
- **Optional leaner mode (owner decision):** since the order is newest-first and pre-orders/new drops land on page 1, one could fetch only pages 1-2 of each game (4 requests) and the full catalogue less often; but restocks of old items (`BACK_IN_STOCK`, e.g. ME05 boosters on page 1, ME03 display on page 4) live deeper, so 9 requests is recommended and is within budget.
- **Dedup note:** hard-coded URLs, nothing discovered dynamically. Dedupe products by id across pages anyway (a new product inserted between page fetches shifts items and can duplicate one across page boundaries).
- Do NOT set `throttle_group = "shopify"` / `impersonate`: not Shopify, and requests with a normal UA works. Default per-host pacing applies.

## Product container
Selector: `li.product` (inside `ul.products`)  (12 per page; fixture holds 20 hand-picked blocks from several pages)

Scope note: the Pokémon/One Piece category trees contain a few non-sealed or accessory items (see Gotchas) but **no singles** were found (101 products reviewed across all 9 pages).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `re.search(r'\bpost-(\d+)\b', ' '.join(li['class']))` (equals `a.button[data-product_id]`) | "169876" | stable WP post id; slug in URL also stable |
| name | `h2.woocommerce-loop-product__title` | "Display – ME06 – Règne Delta – FR – Pokémon" | en-dash separators; includes set code, language, game |
| url | `a.woocommerce-LoopProduct-link` attr=`href` | "https://ludotrotter.fr/produit/display-me06-regne-delta-fr-pokemon/" | already absolute; use self.absolute() anyway. Note: `li.select_one('a')` first hits the wishlist anchor (no href) – use the class |
| price | `span.price`: if it has `ins`, take `ins .amount` text, else `.amount` text | "214,00 €" | on sale: `<del>` old + `<ins>` new; take the `ins`. **No price** => `span.price` absent or empty (ME06 Bundle/Tripack/ETB/Booster show no price). Return `None` |
| release | not in the listing | None | the product page prose has e.g. "arrive le 6 novembre 2026" but fetching per product would blow the budget; leave `None` |
| availability | derived (below) | COMING_SOON | |
| image_url | `img.lazyload` attr=`data-src` (fallback `noscript img` attr=`src`); plain `src` is a base64 placeholder | "https://ludotrotter.fr/wp-content/uploads/sites/4/2026/08/PKM-ME06-DSP-FR-250x250.jpg" | strip the `-250x250` size suffix if you want the original (`PKM-ME06-DSP-FR.jpg` exists per JSON-LD) |
| category | derive from li `product_cat-*` classes, e.g. `boite-de-booster-pokemon`; combine with the game so both game and type are carried (e.g. `"Pokémon / boite-de-booster-pokemon"`) | | category feeds both game detection and pack-count typing; do not drop the game |

Validated with BeautifulSoup against `fixtures/ludotrotter.html` (ids 169876 / 168828 / 168123 / 159545 / 168523 extracted; prices "214,00 €", "20,00 €" (sale `ins`), "18,00 €", "238,00 €", "140,00 €").

## Availability mapping
Signals on each `li.product` (all verified on the 9 live pages):
- **`div.out-of-stock` ("Hors Stock") inside the product link + button text "Produit épuisé" (`a.button`)** => not orderable.
- **No `div.out-of-stock` + button text "Ajouter au panier" (`a.button.add_to_cart_button`)** => orderable.
- **Do NOT trust the `instock`/`outofstock` class on the `li`.** Counter-evidence: 6 live products carry class `instock` but show "Hors Stock" + "Produit épuisé" (e.g. "Display ME02 Flammes Fantasmagoriques", "ETB EV10.5 Foudre Noire", "Display ME01 Mega Evolution"). The button/`div.out-of-stock` is authoritative. (Never saw `onbackorder`.)
- **Pre-order tell:** the `li` class contains `product_cat-precommandes-generale` (also `-sites-angers` variant). Evidence: all 7 ME06 "Règne Delta" products (released 6 Nov 2026) carry it and the product page says "PRÉCOMMANDE … à partir du 6 novembre 2026". Do not rely on `product_cat-precommande-poke`: it is stale (still on the released ME04 display + booster); the One Piece equivalent is `precommande-op` (none live right now, so unverified: treat `precommandes-generale` or `precommande-op` as pre-order, ignore `precommande-poke`). After release the shop removes the tag (ME05, released, no longer has it).

Mapping:
- pre-order tag + `div.out-of-stock` / "Produit épuisé" -> `Availability.COMING_SOON` (announced; all 7 ME06 items today, some without a price)
- pre-order tag + "Ajouter au panier" -> `Availability.PREORDER` (open). **None observed live yet**, since every ME06 item is currently "Hors Stock"; this transition is inferred from the button, not seen.
- no pre-order tag + "Ajouter au panier" -> `Availability.IN_STOCK` (e.g. "Booster – ME05 – Nuit Noire", 6,50 €)
- no pre-order tag + "Produit épuisé"/`div.out-of-stock` -> `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** presence of `a.button.add_to_cart_button` ("Ajouter au panier") versus `div.out-of-stock`/"Produit épuisé". Not the `instock` class, not the price.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order that's merely announced (shown "Hors Stock" / no "add to cart") is `COMING_SOON`, not `PREORDER`, even when it has a price and the pre-order tag (ME06 Display shows 214,00 € and is still `COMING_SOON`). The engine fires `PREORDER_OPEN` only on `COMING_SOON -> PREORDER`.

**Sold-out products stay listed** (about 85% of the 101 are "Produit épuisé"), so `absence_means_unavailable` is NOT needed. Caveat: an unreleased item could be sold out because quota is exhausted rather than not yet opened; the listing cannot tell the two apart (both are "Hors Stock" + pre-order tag), and both are non-orderable, so `COMING_SOON` is the right value either way.

## Language of imports
- Every title carries a language tag in the `– FR –` / `– EN –` form (e.g. "Booster – OP16 – The Time of Battle – EN – One Piece Card Game"). Some older titles have no tag (e.g. "Bundle ME03 (Display + ETB + Tripack) – Équilibre Parfait – Pokémon", "Collection Illustration Premiers Partenaires – Série 2 – Pokémon") and are French products; the core defaults those to French, which is right here.
- **No JP/KR/CN product exists in the 101 reviewed items.** If the shop adds them the tag will presumably be ` – JP – ` / ` – KR – ` / ` – CN – ` in the title, which `classify.extract_language` reads (uppercase bracket/dash tags). Do not set a blanket `language_hint`. The only "JP" in the data is a deck name ("Yuya Okita – JP Raging Bolt – FR"), so don't regex a bare `JP`.
- Each product page also has a language badge (`span.attribute-button.langue.français`), not present in the listing, so not usable without per-product requests.

## Implementation notes / gotchas
- **Not all items are sealed TCG**, but no singles: a few oddities in the parent category: "Pokémon – Trading Carte Game Classic – EN" (450 € game-box), "One Piece Card Game – Deck Box – Luffy" (accessory, 10 €), Championship decks, Lorcana-style "Lot"/"Bundle"/"Case (x6 Displays)" multi-product lots (e.g. "Lot – Display + ETB + Tripack", 290 €; "Case (x6 Displays)", 1250 €). Yield them all; the core classifies. `accessoires-*` sub-categories are included in the parent listing, nothing to exclude; plugin must not re-implement `is_target`.
- Some names are duplicated across distinct products (two "Display ME01 Mega Evolution – FR – Pokémon" with different ids/prices: 232 € and 235 €), so the id must be the post id, never the name.
- A product with a price hidden: bundle/tripack/ETB/booster of ME06 render no `span.price` => `price=None`.
- Prices are French format ("1250,00 €" without thousand separator; "214,00 €").
- Multi-shop plugin: product pages show "Disponibilité en Boutique : Angers : Hors Stock". Listing reflects the web shop only.
- Wishlist plugin injects an `<a>` before the product link inside the `li`; use the specific class selectors.
- `li.product` classes contain `first`/`last` row markers; ignore.
- Encoding UTF-8; en-dash `–` (U+2013) used as separator in names.

## Suggested skeleton
```python
@register
class Ludotrotter(BaseScraper):
    name = "ludotrotter"
    base_url = "https://ludotrotter.fr"
    LISTINGS = [
        "/categorie-produit/magasin/cartes/pokemon/",
        "/categorie-produit/magasin/cartes/one-piece/",
    ]
    PREORDER_CATS = ("product_cat-precommandes-generale", "product_cat-precommande-op")

    def fetch(self):
        seen = set()
        for path in self.LISTINGS:
            soup = self.soup(self.get(self.absolute(path)))
            total = parse result-count ("sur N résultats") or len(blocks); pages = min(ceil(total/12), 15)
            for page in range(1, pages + 1):
                if page > 1:
                    soup = self.soup(self.get(self.absolute(f"{path}page/{page}/")))
                for li in soup.select("li.product"):
                    pid = re.search(r"\bpost-(\d+)\b", " ".join(li["class"]))
                    if not pid or pid.group(1) in seen: continue
                    ... name/url/price(ins or amount)/image(data-src)/category
                    orderable = li.select_one("a.add_to_cart_button") and not li.select_one("div.out-of-stock")
                    preorder = any(c in li["class"] for c in PREORDER_CATS)
                    avail = (PREORDER if orderable else COMING_SOON) if preorder else (IN_STOCK if orderable else OUT_OF_STOCK)
                    yield Product(...)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "ludotrotter" to SITES in config.py
- [ ] Write sites/ludotrotter.py per field mapping above (plain `requests`; no `impersonate`, no `throttle_group`)
- [ ] Add tests/test_ludotrotter.py asserting parse of fixtures/ludotrotter.html (20 blocks: ME06 Display -> COMING_SOON with price 214,00 €; ME06 Booster -> COMING_SOON price None; ME05 Booster -> IN_STOCK 6,50 €; ME04 Tripack sale -> price 18,00 €; ME02 Display (`instock` class but Hors Stock) -> OUT_OF_STOCK; OP16 Booster FR -> OUT_OF_STOCK no price)
- [ ] Verify: `.venv/bin/python run.py --site ludotrotter --dry-run`; tracked count should be ~101 (69 Pokémon + 32 One Piece)
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON, open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count is 9 (6 Pokémon pages + 3 One Piece pages), no duplicates

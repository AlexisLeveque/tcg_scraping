# Site spec: lesdesgivres

- **Base URL:** https://www.les-des-givres.fr
- **Platform:** Wizishop-style hosted shop (`media.cdnws.com` CDN, `/panier.php`, `shop-id 365538`). **Not Shopify, not WooCommerce** - no `scraper/shopify.py` / `woocommerce.py`, no `throttle_group`, no `impersonate` needed (plain `requests` got 200 on every URL tried, with a Firefox UA). No JSON API found; HTML only.
- **Listing URL(s):** `/cartes-jcc/pokemon/` and `/cartes-jcc/one-piece/` (category pages), plus one product page per tracked product for stock (see below).
- **Rendering:** server-rendered HTML (listing and product page).
- **robots.txt / rate limits:** generic `User-agent: *` disallows only `/p/*`, `/s/*`, `/panier.php*` (search, cart). Category, brand and product pages are allowed. AI-crawler agents carry `Crawl-delay: 10` (not our UA). No 403/429 seen after ~20 requests spaced 3 s apart.
- **Games covered & how distinguished:** the category URL (`/cartes-jcc/pokemon/` -> Pokémon, `/cartes-jcc/one-piece/` -> One Piece). Brand pages `/m/pokemon/` and `/m/bandai/` return exactly the same products (2 and 1), so they add nothing. The product-card brand label is `POKEMON` / `BANDAI`. Category pages contain no singles (sealed only); the shop's other TCG categories (Lorcana, MTG, Altered, SWU) are separate URLs and out of scope.

## Catalogue size (important)
The **category listings are tiny and are a sliver of what exists**: Pokémon = **2** products, One Piece = **1** product (live, 2026-10-04). All 3 are currently **sold out** (confirmed on their product pages), yet still listed.
`sitemaps/sitemap_product.xml` (1405 URLs) contains ~35 more Pokémon/One Piece sealed pages (e.g. `/pokemon-me05-nuit-noire-display`, `/pokemon-coffret-ultra-premium-collection-dracaufeu-ex`, `/one-piece-op11-...-display-en`) that are **not** in the category listings; I fetched two Pokémon ones and one OP one: HTTP 200, schema `OutOfStock`, breadcrumb under Pokemon/One Piece. So the shop shows a product in its category only while it is "live" (rule unknown); a sold-out older product can drop off the listing. Consequence: **a restock of a delisted product is invisible to a listing scrape**, unless the shop relists it (which will then surface it as new). I did not verify whether a restock relists the product; no in-stock product exists today to observe. Decision for the owner: accept this, or additionally poll the sitemap (see Request budget alternatives).

## Pagination
Category pages show 20 products per page; `<link rel="next" href=".../cartes-jcc/2">` exists on `/cartes-jcc/` (48 products). Pokémon/One Piece pages show a `.prod-list__numberProduct` count (`<b>2</b> articles`, `<b>1</b> article`) and fit one page. Stop condition: no `link[rel=next]` in the page. Implement the loop (follow `rel=next`, cap at ~5 pages) but expect 1 page each. No page-size parameter found.

## Request budget
- **Listings to fetch per run:** 2 (pokemon, one-piece category pages) **+ 1 product page per listed product** (stock is not on the listing, see below). Today: 2 + 3 = **5**.
- **Max page size used:** 20 (fixed by the platform; irrelevant, 1 page each).
- **Estimated requests per run:** 2 listings x 1 page + 3 detail pages = **5**. Grows by 1 per product the shop lists in these two categories (expect <=10-15 when stocked).
- **Redundant listings dropped:** `/cartes-jcc/` (48 mixed products over 3 pages, all games), `/m/pokemon/`, `/m/bandai/` (identical to the category pages). Not fetched.
- **Cheaper variant if the owner wants it:** fetch detail pages only for products that are new or whose last known state was not OUT_OF_STOCK... not possible without state access in `fetch()`, so keep the simple plan: fetch every listed product's page (hit cost is tiny). Do not fetch sold-out products' pages is NOT safe, because the listing card is identical for sold-out and in-stock products.
- **Dedup note:** dedupe product links across the two listings (`dict.fromkeys`) before fetching detail pages; a product could appear in both. Space requests (the project's per-host RATE_LIMIT_DELAY is enough).

## Product container
Selector: `article.prod__article` (2 in the Pokémon fixture, 1 in One Piece). Fixtures: `fixtures/lesdesgivres_pokemon.html`, `fixtures/lesdesgivres_one_piece.html` (trimmed to the product list), `fixtures/lesdesgivres_product.html` (trimmed product page: ld+json, og meta, stock block, description).

## Field mapping (listing card)
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `input[name=id_prod]` value (also `a.prod__link` slug) | "1791" | numeric shop product id; stable |
| name | `.prod__name__title` text (or `a.prod__link[title]`) | "Pokémon - Pack 2 boosters août 2026 - Zarude" | |
| url | `a.prod__link` attr=`href` | "/pokemon-pack-2-boosters-aout-2026-zarude" | `self.absolute()`; relative path |
| price | `.prod__price__cur strong` text, or `input[id^=shown-price-]` value | "13,00 €" / "13,00" | build `f"{v} €"`; no no-price wording seen |
| release | not in listing. Product-page description free text, e.g. "La commande sera envoyée pour une réception le 28/08/2026." | "28/08/2026" | optional, regex `réception le (\d\d/\d\d/\d{4})`; only some products have it |
| availability | **product page** (below) | OUT_OF_STOCK | listing carries none |
| image_url | `picture img.prod__img` attr=`data-src` | "https://media.cdnws.com/_i/365538/5010/1025/10/capture-d-ecran-2026-08-18-170904.png" | `src` is a base64 placeholder |
| category | not on card; set from which listing it came from: "Pokemon" / "One Piece" | | **must carry the game** (core `filters.is_target` needs "pokemon"/"one piece"; also add the type words from the name are already in the title) |

Validated against the fixtures with BeautifulSoup: ids 1791, 1678 (Pokémon), 1741 (One Piece); prices 13,00 / 45,00 / 165,00; brands POKEMON / POKEMON / BANDAI.

## Availability mapping
**The listing card is useless for stock**: sold-out products still render the "Ajouter au panier" button on the card (all 3 live cards, all 3 sold out). Stock lives on the **product page**:
- Sold out: `#prod-stock` has classes `stockcontainer stock-ko`, text "Ce produit n'est plus en stock. Nous serons réapprovisionnés très prochainement.", button `#add-cart-btn` text "Stock épuisé" with class `prod__btn--addCart-disabled`, `<meta property="og:availability" content="out of stock">`, ld+json `offers.availability = https://schema.org/OutOfStock`. **Observed** on all 3 listed products plus 3 delisted ones.
- In stock: **NOT observed** (nothing in stock today). Page JS/CSS contains `stock-ok` / `icon-stock-ok` counterparts, so expect `#prod-stock.stock-ok`, enabled add-to-cart, og:availability "in stock", ld+json `InStock`. Implement as: **OUT_OF_STOCK if ld+json availability endswith `OutOfStock` (or `#prod-stock` has `stock-ko`)**, else IN_STOCK if it endswith `InStock`; anything else -> UNKNOWN.
- Pre-order: no pre-order mechanism observed (no "précommande" wording anywhere on three product pages; the OP17 display, pre-sold with a stated reception date 28/08/2026, simply shows normal stock states). So COMING_SOON / PREORDER are **not derivable from markup**; a pre-order would at most be an InStock product whose description gives a future "réception le" date. Optional heuristic (unverified): InStock + parsed future reception date -> PREORDER. Recommend NOT adding it without a live example; map plainly to IN_STOCK / OUT_OF_STOCK.
- Sold-out products **stay listed** in the category (all 3 currently listed are sold out), but other sold-out pages are delisted (see Catalogue size). Do **not** set `absence_means_unavailable`.

**Orderability signal:** ld+json `offers.availability` (also `#prod-stock.stock-ok|stock-ko`).

> Reserve `PREORDER` for orderable pre-orders; no pre-order signal exists on this site, so `PREORDER_OPEN` will not fire here.

## Language (imports)
No JP/KR/CN import stock was found. Language is carried in the title/slug: One Piece products are `... Display` (French, default) vs `... Display (EN)` (title; slug ends `-en`) vs slug `-fr`. Sitemap shows such `-en` variants (OP10, OP11, OP15, PRB02, EB03). Core language reading handles "(EN)"; no `language_hint` needed. Nothing in the listing to set otherwise.

## Implementation notes / gotchas
- Plain `requests` works; Firefox-style UA fine. Not Shopify, so no `impersonate`/`throttle_group`.
- Page encoding UTF-8 (`<meta charset="utf-8">`).
- Product ids are numeric (1678, 1741, 1791) and stable; use them (not the slug, which was visibly reused: `/pokemon-collection-premium-mega-zygarde-ex` is titled "Mega-Amphinobi ex").
- Detail-page failure (non-200/odd body) for one product must not drop the product: yield it with `UNKNOWN`... (or skip with a warning; prefer UNKNOWN so it is still tracked).
- Source titles say e.g. "Collection Premium", "Pack 2 boosters", "Display"; no singles on these categories, no events/tournaments (tournament pages like `/16-05-2026-a-14h-avant-premiere-pokemon-...` exist in the sitemap but not in these categories).
- Approx tracked sealed Pokémon/One Piece products: **3 now** (2 Pokémon + 1 One Piece), all OUT_OF_STOCK. Low-value, low-traffic shop; the main interest is catching a relist/restock.

## Suggested skeleton
```python
@register
class LesDesGivres(BaseScraper):
    name = "lesdesgivres"
    base_url = "https://www.les-des-givres.fr"
    LISTINGS = {"/cartes-jcc/pokemon/": "Pokemon", "/cartes-jcc/one-piece/": "One Piece"}

    def fetch(self):
        cards = {}                                   # id -> (url, name, price, img, category), deduped
        for path, game in self.LISTINGS.items():
            url = self.absolute(path)
            for _ in range(5):                       # follow rel=next, normally 1 page
                soup = self.soup(self.get(url))
                for a in soup.select("article.prod__article"):
                    pid = a.select_one("input[name=id_prod]")["value"]
                    ...                              # name, href, price, img data-src
                nxt = soup.select_one("link[rel=next]")
                if not nxt: break
                url = nxt["href"]
        for pid, card in cards.items():
            page = self.soup(self.get(card.url))     # stock only on the product page
            avail = parse ld+json offers.availability / #prod-stock class
            yield Product(id=pid, name=..., url=..., price=..., availability=avail, image_url=..., category=game)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lesdesgivres" to SITES in config.py
- [ ] Write sites/lesdesgivres.py per field mapping above (no Shopify/Woo helpers)
- [ ] Add tests/test_lesdesgivres.py asserting parse of fixtures/lesdesgivres_pokemon.html, _one_piece.html, _product.html (read bytes)
- [ ] Verify: `.venv/bin/python run.py --site lesdesgivres --dry-run`
- [ ] Pre-order states: no signal on this site; do not invent PREORDER/COMING_SOON
- [ ] Confirm per-run request count = 2 listings + 1 per listed product (today 5), product links deduped

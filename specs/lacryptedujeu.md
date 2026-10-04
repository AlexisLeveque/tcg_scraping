# Site spec: lacryptedujeu

- **Base URL:** https://www.lacryptedujeu.fr (bare `lacryptedujeu.fr` redirects to `https://www.lacryptedujeu.fr/fr/`)
- **Listing URL(s):** `https://www.lacryptedujeu.fr/fr/47-pokemon` (the only Pokémon listing; **no One Piece anywhere**)
- **Rendering:** server-rendered HTML (PrestaShop 1.6, theme `cryptedujeu`, `li.ajax_block_product`). No JSON API, no Cloudflare; plain `requests`-style fetch with a Firefox UA returned HTTP 200 every time.
- **robots.txt / rate limits:** generic PrestaShop robots. Disallows `/*?n=`, `/*&n=`, `/*?orderby=`, `/*?search_query=` (so do not use `n=` or the site search). `/fr/47-pokemon` and `?p=N` are not disallowed. No Crawl-delay, no Sitemap line.
- **Games covered & how distinguished:** Pokémon only, via category 47 ("Pokémon", under "Jeux de cartes"). A text search of the home page, category 47, category 23 (Jeux de cartes, 3,907 products, first page), the TCG category 518 (first 36 of 219) and /nouveaux-produits finds **zero "One Piece"**. The shop is a generalist Marseille games shop (board games, RPG, miniatures, Magic/Yu-Gi-Oh!/Final Fantasy) with a stale TCG shelf.

> **Assessment: very low value.** The whole Pokémon category is 7 products, all `Rupture de stock`, all Soleil & Lune era (2018-19), prices 16-30 EUR. Nothing recent, no One Piece. Optional/skippable; only useful as a watch for a future restock.

## Pagination
PrestaShop 1.6 category pages: **fixed 12 per page**; `?n=100` is ignored (verified on cat 518: `n=100&p=1..3` each returned 12 items, 19 pages for 219 products) and is robots-disallowed. Page N = `?p=N`. Category 47 shows `Il y a 7 produits.` (`span.heading-counter`) so it is **one page**; no `link[rel=next]` and no `ul.pagination` in the fixture. Defensive stop: no `link[rel=next]`; cap at 3 pages. If a next link ever appears, follow its href and check it keeps `p=`.

## Request budget
- **Listings to fetch per run:** 1 (`/fr/47-pokemon`).
- **Max page size used:** default 12 (the only size; `n=` is ignored). Category holds 7 so one page covers it.
- **Estimated requests per run:** 1 listing x 1 page = **1**.
- **Redundant listings dropped:** the 5 child categories of 47 (506 Harmonies des esprits, 507 PokeBox, 508 Alliance infaillible, 520 Coffret, 527 Destinées Occultes) all say "aucun produit"; /nouveaux-produits, 518 and 23 are shop-wide shelves with 0 Pokémon hits in the pages sampled. Pokémon items can sit in other categories (the 7 listed show default shelves `jeux-de-cartes`, `accessoires`, `jeux-en-vrac`), but sweeping 3,907 products at 12/page (~326 requests) is not justified.
- **Dedup note:** no dynamic URL discovery.
- **Risk:** a new Pokémon product filed only outside category 47 would be missed. Accepted.

## Product container
Selector: `ul.product_list > li.ajax_block_product`  (7 products in the fixture)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | regex `/(\d+)-[^/]*\.html$` on the product href (`/fr/<shelf>/<id>-<slug>-<ean>.html`); also `a.add_to_compare[data-id-product]` | "20098" | |
| name | `a.product-name` attr `title` | "Pack 3 boosters Pokémon Soleil & Lune 5 Ultra-Prisme" | **Visible link text is truncated (~40 chars + "...") — use the `title` attr**; strip (one has a trailing space). |
| url | `a.product-name` attr `href` | "https://www.lacryptedujeu.fr/fr/jeux-de-cartes/20098-coffret-detective-pikachu-mewtwo-gx-820650550997.html" | already absolute; use self.absolute() |
| price | `.right-block .price` text, whitespace-collapsed | "30,00 €" | present even when sold out |
| release | none | None | not on the listing |
| availability | derived | OUT_OF_STOCK | see below |
| image_url | `.product-image-container img` attr `src` | "https://www.lacryptedujeu.fr/17860-home_default/coffret-detective-pikachu-mewtwo-gx.jpg" | not lazy-loaded |
| category | first path segment after `/fr/`, prefixed with the game | "Pokémon jeux-de-cartes" | segments seen: `jeux-de-cartes`, `accessoires`, `jeux-en-vrac`. Set `game=Game.POKEMON` and put "Pokémon" in the category. |

## Availability mapping
Evidence (fixture + /nouveaux-produits sample):
- `span.availability > span.label-danger` "Rupture de stock", `<link itemprop="availability" href="https://schema.org/OutOfStock">`, cart button is a disabled non-link `span.ajax_add_to_cart_button.disabled` -> `Availability.OUT_OF_STOCK` (all 7 Pokémon products today).
- `span.label-success` "Disponible", `schema.org/InStock`, cart button is an enabled `a.ajax_add_to_cart_button` (href `?add=1&id_product=…`) -> `Availability.IN_STOCK`.
- Pre-order: **not observed** on this shop (no pre-order category, `.product-flags` empty on every block sampled). Unverified guess: a `.availability` text containing "précommande" -> `COMING_SOON` while the cart button is disabled, `PREORDER` once enabled. Any unrecognised label -> `UNKNOWN`.
- Sold-out products **stay listed** with their price, so no `absence_means_unavailable`.

**Orderability signal (state which field decides it):** `.availability` label class (`label-success` vs `label-danger`), equivalently enabled `a.ajax_add_to_cart_button` vs disabled `span`, or schema.org `itemprop=availability`.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** An announced pre-order (disabled cart / out-of-stock label) is `COMING_SOON`, not `PREORDER`; the `COMING_SOON -> PREORDER` flip fires `PREORDER_OPEN`. Not exercised today since no pre-order exists on this shop.

## Implementation notes / gotchas
- Platform is PrestaShop 1.6, not Shopify/WooCommerce: no `shopify.py`/`woocommerce.py` helpers, no `impersonate`/`throttle_group`. Model on `sites/troll2jeux.py` but with 1.6 selectors (`li.ajax_block_product`, not `article.js-product-miniature`).
- **Non-sealed mix:** of the 7 items, 2 are binders/portfolios ("Portfolio pokemon ombres ardentes + booster", "Portfolio old 180C - UP pokemon - pokeball"), 1 a notebook+booster pack. Yield as-is; the core filters. No single cards seen in cat 47.
- **Language:** titles carry no language tag; `scraper.classify.extract_language("Pack 3 boosters Pokémon Soleil & Lune 5 Ultra-Prisme")` returns `None` (checked), so the French default applies, correct for this FR shop. No imports are sold in this category.
- **Types:** "Starter Pokémon Display Soleil & Lune 5 Ultra-Prisme" is an 18 EUR starter display, not a 36-booster display (beware the deal pack-count default); "Coffret detective pikachu - …" = coffret; "Pack 3 boosters" = tripack. Shelf segments only say where the shop filed it; `jeux-en-vrac` and `accessoires` hold old portfolios (ambiguous).
- Never yield an empty listing silently: cat 47 is not legitimately empty; raise if no `li.ajax_block_product` on page 1.
- First run seeds 7 OUT_OF_STOCK items; real events would only be `BACK_IN_STOCK`/`NEW`.

## Suggested skeleton
```python
@register
class LaCrypteDuJeu(BaseScraper):
    name = "lacryptedujeu"
    base_url = "https://www.lacryptedujeu.fr"
    LIST_URL = "/fr/47-pokemon"          # 7 products, one page of 12

    def fetch(self):
        url = self.absolute(self.LIST_URL)
        for _ in range(MAX_PAGES):        # 3
            soup = self.soup(self.get(url))
            blocks = soup.select("ul.product_list > li.ajax_block_product")
            if not blocks: raise RuntimeError(...)
            for li in blocks:
                a = li.select_one("a.product-name")
                # id: re.search(r"/(\d+)-[^/]*\.html$", a["href"])
                # name: a["title"].strip()
                # price: collapse(li.select_one(".right-block .price").get_text())
                # availability: span.availability > label-success -> IN_STOCK;
                #   label-danger -> OUT_OF_STOCK; "précommande" text -> see above; else UNKNOWN
                # category: "Pokémon " + url.split("/fr/")[1].split("/")[0]
                yield Product(..., game=Game.POKEMON)
            nxt = soup.select_one("link[rel=next]")
            if not nxt: return
            url = self.absolute(nxt["href"])
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lacryptedujeu" to SITES in config.py (owner may prefer to skip: 7 stale OOS products, no One Piece)
- [ ] Write sites/lacryptedujeu.py per field mapping above
- [ ] Add tests/test_lacryptedujeu.py asserting parse of fixtures/lacryptedujeu.html (7 products, all OUT_OF_STOCK, full names from `title`, ids from href)
- [ ] Verify: `.venv/bin/python run.py --site lacryptedujeu --dry-run`
- [ ] Confirm pre-order states are split (none exist today; keep the guard, unknown text -> UNKNOWN)
- [ ] Confirm the per-run request count is 1 (no `n=`: robots-disallowed and ignored)

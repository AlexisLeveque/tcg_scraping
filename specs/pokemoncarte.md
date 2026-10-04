# Site spec: pokemoncarte

- **Base URL:** https://www.pokemoncarte.com/
- **Platform:** PrestaShop 1.6 (theme "footwear"; `<meta name="generator" content="PrestaShop">`). Not Shopify/WooCommerce — plain HTML scraping with `self.get` + `self.soup`. No `impersonate`/`throttle_group` needed (plain `requests` got 200 on every request, ~15 requests total during recon).
- **Listing URL(s):** four category grids, each fetched with `?n=60&orderby=quantity&orderway=desc` (page 1 only, see Request budget):
  - `/34-booster-pokemon` (436 products total; boosters, displays, bundles, ETB, tripacks, mini-tins, pokébox...)
  - `/14-coffret-pokemon` (311)
  - `/13-pokebox-pokemon` (124)
  - `/15-starter-pokemon` (107; decks / starters)
- **Rendering:** server-rendered HTML (the product grid is in the raw HTML).
- **robots.txt / rate limits:** `/robots.txt` returns the 404 HTML page (no robots file, no stated limits). The site was down (nginx 502) earlier on 2026-10-04; keep it gentle. No Cloudflare/challenge seen.
- **Games covered & how distinguished:** **Pokémon only.** There is **no One Piece** on this shop (search `recherche?search_query=one piece` returns Pokémon fuzzy matches only; zero "one piece" in any product title of any category fetched). The site is a Pokémon-only French shop, so set `game_hint = Game.POKEMON` if the framework has it (check `BaseScraper.game_hint`); the titles themselves often lack the word "Pokémon" ("Display 36 Boosters - Méga-Évolution – Nuit Noire - FR"), so the hint matters for `filters.is_target`.

## Singles exclusion
Singles live **only** under `/12-cartes-pokemon-au-detail` and its ~100 per-set/per-rarity sub-categories (`/188-me05-nuit-noire`, `/160-carte-pokemon-illustration-rare`, ...). `/nouveaux-produits` (731 items) and the site search **mix singles in** ("Gromago Pv 130 131/191 - Carte Peu Commune", 1,50 €) and must NOT be used. The four category listings above (34, 14, 13, 15) contained no single cards in any page sampled (page 1 sorted by stock for all four, last page of 34 = old XY boosters, p1 of /34 and /14 titles all sealed). The top menu has exactly five root categories: 12 singles, 34 Booster, 14 Coffret, 24 Portfolio, 13 Pokébox. Dropping accessory shelves is deliberate: `/24-portfolio-pokemon` (134, binders) and `/16-figurine-pokemon` (109, figurines/keyrings) are not sealed TCG product.

## Pagination
`?n=` only accepts the values in the page-size `<select>`: **12, 24, 60, or the category's total count** (e.g. 436). Any other value (`n=100`, `n=731`, `n=999`) is silently ignored and falls back to **12**. So the max practical size is **60** (the "show all" form submits `n=<total>`, also valid but a 436-product page is ~440 KB; not needed).
URL: `/<cat>?n=60&orderby=quantity&orderway=desc&p=<N>`. The next link (`li#pagination_next a[rel=next]`, also `#pagination_next_bottom`) keeps `n`, `orderby`, `orderway`: `/34-booster-pokemon?n=60&amp;orderby=quantity&amp;orderway=desc&p=2` (HTML-escaped `&amp;`; BeautifulSoup unescapes). Total shown in `div.product-count` ("Montrant 1 - 60 436 articles").
**Stop condition:** because of the stock sort (below), stop as soon as a page contains an out-of-stock product, i.e. fetch page N+1 only if the *last* block of page N is still in stock. Today page 1 never needs a successor (in-stock counts: 34 -> 32/60, 14 -> 29/60, 13 -> 7/60, 15 -> 14/60).

## Request budget
- **Listings to fetch per run:** 4 category grids (34 booster, 14 coffret, 13 pokébox, 15 starter), page 1 each, sorted **in-stock first** with `orderby=quantity&orderway=desc` (the sort-select option labelled "En stock" is selected). Verified: page 1 of /34 returned 32 in-stock then 28 sold-out. Every in-stock/orderable product therefore sits on page 1; the ~1,000 old sold-out XY/SL/NB listings behind it never need fetching (the runner carries their old state).
- **Max page size used:** 60 (real cap among accepted values; `n=100` ignored -> 12).
- **Estimated requests per run:** 4 listings x 1 page = **4** (+1 only if a listing ever has >= 60 in-stock items; the loop condition above handles it). Without the stock sort it would be 8+6+3+2 = ~19 pages.
- **Redundant listings dropped:** `/nouveaux-produits` (mixes singles, 731 items, would need 13 pages at n=60; not needed because 34/14/13/15 hold the sealed new releases), `/12-*` and all its sub-categories (singles), `/24` portfolios and `/16` figurines (accessories). Category overlap is large: the Pokébox/coffret/booster shelves share many products (e.g. Pokébox Q3 2026 appears in 34, 13 *and* 14). **Dedup by product id inside `fetch()`** (`seen` set) so a product shown in two grids is yielded once. Coverage check: in-stock items of /14 not in /34 were 22, of /13 not in /34 were 4, of /15 not in /34 were 14, so 14, 13 and 15 each earn their request (13 and 15 are cheap; drop 15 if starters/decks are not wanted).
- **Dedup note:** URLs are static (no dynamic discovery), but dedup products across the four grids by id.
- Note on `absence_means_unavailable`: NOT needed — sold-out products stay listed (shown "En rupture de stock", add-to-cart disabled). But since old sold-out items fall off page 1 (sorted behind in-stock ones), a product that just sold out is still on page 1 until >60 in-stock exist, so the IN_STOCK -> OUT_OF_STOCK flip is observed normally.

## Product container
Selector: `div.product_list > div.ajax_block_product` (inside `div.no-index.product_list.grid.row`; 60 per page at `n=60`, 12 by default). NB: in the theme's *side blocks* there are `li.ajax_block_product` elements (new-products/featured sidebar, 3 of them) — they are not in `div.product_list`; use the `div.product_list >` prefix. Fixture `fixtures/pokemoncarte.html` is a trimmed copy (18 blocks: 10 in stock, 8 sold out, from `/34-booster-pokemon?n=60&orderby=quantity&orderway=desc` + the bottom pagination, 61 KB). It is stored as UTF-8 (read bytes in the test).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | regex `/(\d+)-[^/]*\.html$` on the product href | "11481" | stable PrestaShop id_product; also on `a.ajax_add_to_cart_button[data-id-product]` |
| name | `a.product-name` attr **`title`** (NOT text) | "Bundle 6 Boosters - Méga-Évolution – Nuit Noire - FR" | visible text is truncated with "..." at ~45 chars (34 of 60 titles on one page): "Bundle 6 Boosters - Méga-Évolution – Nuit..." — the `title` attribute is the full name (it is also the full name that carries the `- FR` tag). Unescape done by the parser. |
| url | `a.product-name` attr `href` | "https://www.pokemoncarte.com/booster-pokemon/11481-bundle-6-boosters-...html" | absolute already; use `self.absolute()` anyway |
| price | `span.price.product-price` text; numeric in its `content` attr | "54,90 €" (content "54.9") | `span.old-price` ("59,90 €") present when discounted; use the current price. Every sampled block had a price, even sold-out ones. |
| release | none in the listing | None | no date shown in grid; `div#availability_date` on the product page is empty/hidden |
| availability | derived, see below | IN_STOCK | |
| image_url | `img.product-item__img` attr `src` | "https://cdn2.pokemoncarte.com/13801-home_default/bundle-6-boosters-....jpg" | the second `img.product-item__img-alternate` is the alt photo; ignore |
| category | none per block (the grid is one category) | None | optionally use the grid's category name; the type words are in the title. Do not use a category that omits the game (see CLAUDE.md) — if setting one, make it "Pokémon ..." e.g. "Pokémon Booster" |

## Availability mapping
Stock signal inside each block: `span.availability span.label-danger` text **"En rupture de stock"** AND the add-to-cart anchor `a.ajax_add_to_cart_button` carrying class `disabled` (the `<span>`/`<a>` is a `<span class="ajax_add_to_cart_button disabled">` when sold out, a real `<a ... href="/panier?add=1&id_product=...">` when buyable). In-stock blocks have no `.availability` element at all.
- "En rupture de stock" / `.ajax_add_to_cart_button.disabled` -> Availability.OUT_OF_STOCK
- add-to-cart enabled (no `.availability`) -> Availability.IN_STOCK
- **Pre-orders: no pre-order state was observable.** No "précommande"/"pré-commande"/"date de disponibilité" text appears in any product block of the four categories (grep of every fetched page), and a product page for a current Nuit Noire display (id 11482) shows `allowBuyWhenOutOfStock = false`, `availableLaterValue = ''`, an empty hidden `#availability_date`, `quantityAvailable = 3`. The shop appears to list items only once they are in hand (the newest items, "Pokébox Q3 2026", "Nuit Noire" display, are normal in-stock listings with the "Nouveau" badge `span.new-label`). Hence COMING_SOON/PREORDER are unreachable today. Defensive rule for the implementer: if a block's text/availability contains "précommande"/"pre-order" -> `PREORDER` if add-to-cart is enabled else `COMING_SOON`; otherwise do not invent one. The `schema.org/InStock` `<meta itemprop="availability">` is **always InStock, even for sold-out items** (verified on the sold-out Amphinobi coffret: InStock + "En rupture de stock") — never read it.
- A new release flips OUT_OF_STOCK -> IN_STOCK (restock/arrival) and fires BACK_IN_STOCK/RELEASED rather than PREORDER_OPEN.

**Orderability signal (state which field decides it):** class `disabled` on `.ajax_add_to_cart_button` / presence of `span.label-danger` "En rupture de stock" in `.availability`.

> Reserve `PREORDER` for orders you can place now; none exist on this shop at recon time (see above).

## Language of imports
No imports (JP/KR/CN/EN) on this shop: across 256 titles from /34, /14, /13, /15 (page 1 + last page of /34), `scraper.classify.extract_language` returns `'fr'` for 26 titles with an explicit "FR"/"VF"/"Français" tag and `None` for the other 230 (untagged = French by default). Grep for japon/JP/coréen/anglais/EN/KR/chinois found only "en Jumbo" (French word). No `language_hint` required; the French default is correct. Titles are mixed-case; old (2013-2018) stock is untagged FR too.

## Implementation notes / gotchas
- Visible product name is truncated ("...") -> always use `a.product-name["title"]`; the title is complete in the 18 fixture blocks (0 truncated).
- `n=100` is silently ignored; stay on `n=60`.
- Categories overlap; dedup by id inside `fetch()`.
- The grid contains non-TCG items on the sealed shelves (Kit de Construction du Dresseur, Jeu de Plateau Académie de Combat, Pokémon Lego-style "66 briques", papeterie, figurines in 34 occasionally); let the core filter decide, do not gate in the plugin.
- Price strings are French "54,90 €"; `deals.parse_price` reads them.
- ~1,000 old sold-out XY/SL/NB items (price like 16,58 €, 16,66 € from old VAT conversions) are only visible on later pages; ignored by design.
- Product ids in titles/URLs: the slug includes an EAN-like suffix on new items; use only the leading numeric id after the last `/`.
- Site can 502 (nginx); treat HTTP errors as a failure (the empty-catalogue guard raises when state exists).

## Suggested skeleton
```python
@register
class PokemonCarte(BaseScraper):
    name = "pokemoncarte"
    base_url = "https://www.pokemoncarte.com"
    game_hint = Game.POKEMON   # check base.py for the exact attribute
    LISTINGS = ("34-booster-pokemon", "14-coffret-pokemon", "13-pokebox-pokemon", "15-starter-pokemon")
    QS = "?n=60&orderby=quantity&orderway=desc"
    MAX_PAGES = 3

    def fetch(self):
        seen = set()
        for slug in self.LISTINGS:
            url = f"{self.base_url}/{slug}{self.QS}"
            for _ in range(self.MAX_PAGES):
                soup = self.soup(self.get(url).text)
                blocks = soup.select("div.product_list > div.ajax_block_product")
                for b in blocks: ... parse -> yield (skip if id in seen)
                last_in_stock = blocks and not oos(blocks[-1])
                nxt = soup.select_one("li#pagination_next a")
                if not (last_in_stock and nxt): break
                url = self.absolute(nxt["href"])
```
Empty page 1 of a listing -> raise (guard against a 502 page that parses to nothing).

## Ready-to-go checklist for the implementation agent
- [ ] Add "pokemoncarte" to SITES in config.py
- [ ] Write sites/pokemoncarte.py per field mapping above (name from `title` attr!)
- [ ] Add tests/test_pokemoncarte.py asserting parse of fixtures/pokemoncarte.html (18 blocks: 10 IN_STOCK incl. "Bundle 6 Boosters - Méga-Évolution – Nuit Noire - FR" 54,90 € id 11481; 8 OUT_OF_STOCK e.g. id 423 "Booster Noir & Blanc : Explosion Plasma Illustration Palkia" 30,00 €)
- [ ] Verify: `.venv/bin/python run.py --site pokemoncarte --dry-run` — expect roughly 60 sealed items in stock across the four grids after dedup (~32+22+4+14 before dedup per sample above), tracked count > 0 without a plugin-side keyword gate
- [ ] No pre-order signal exists today (COMING_SOON/PREORDER unreachable); keep the defensive "précommande" text rule only
- [ ] Confirm per-run request count = 4 (page 1 of each of the 4 listings), no duplicate fetches

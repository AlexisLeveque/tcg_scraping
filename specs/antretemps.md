# Site spec: antretemps

- **Base URL:** https://www.antretemps.com/  (L'Antre Temps, Thionville; generalist game shop on a custom PHP CMS - not Shopify/Woo/Presta)
- **Listing URL(s):**
  - One Piece: `https://www.antretemps.com/jeux-de-cartes/one-piece-c899.html` (96 products)
  - Pokemon:   `https://www.antretemps.com/jeux-de-cartes/pokemon-c649.html` (339 products) - NOTE the short path, see gotchas
- **Rendering:** server-rendered HTML (no JSON API found). Charset **iso-8859-1** (`<meta http-equiv=Content-Type ... iso-8859-1>`): pass bytes to BeautifulSoup.
- **robots.txt / rate limits:** no crawl-delay. Disallows only admin/include/caisse/... and `*?add_filters=*`, `*/?filtres=*`, `?preview=`. `?numPage=N` is not disallowed. **No anti-bot wall**: a plain browser-UA request returned 200 on every request (rung 1, headers only; no impersonate/headless/hashcash needed).
- **Games covered & how distinguished:** one category page per game, so `game_hint` can be set per listing. The Pokemon category also holds accessories (playmats, binders, sleeves, portfolios); yield them and let the core filter/type by title. No singles seen (all items are sealed or accessories).

- **429s (2026-12-29):** 25 runs failed that day, every one on a *bare* listing URL (9 Pokemon, 16 One Piece), none on a `?numPage=N` URL, though those are 6 of the 8 requests. So page 1 is requested as `?numPage=1` (verified: same 60 products). Not yet proven to end them; if they persist or reach `numPage` URLs, it is volume: use `config.SITE_MIN_INTERVAL`.

## Pagination
`<listing>?numPage=N` (page 1 = `?numPage=1`; the bare URL serves the same page but gets 429s). **60 products per page**, fixed (no page-size param found). Each page returns only its own 60 blocks (the counter text says cumulative "120 articles sur 339", but the blocks are the next 60).
Stop condition: read `span.total-products-count` (e.g. `339`) and fetch `ceil(total/60)` pages; also stop on a page with 0 blocks. Do not use the "Voir plus d'articles" button (`.jq-pagination`) as a stop signal: it is **still present on the last page** (Pokemon p6 has 39 blocks and still shows it) and page 7 returns 200 with 0 blocks.
Verified: OP p1=60, p2=36 (96 total); Pokemon p1=60, p2=60, p6=39, p7=0.

## Request budget
- **Listings to fetch per run:** 2 category listings (One Piece, Pokemon). No TCG "nouveautes"/pre-order feed exists (the home carousel is mixed; `nouveautes-jeux-de-societe-m60850.html` is board games).
- **Max page size used:** 60 (the site's fixed cap; no override found).
- **Estimated requests per run:** OP ceil(96/60)=2 + Pokemon ceil(339/60)=6 = **8** (page count from `total-products-count` on page 1, no discovery request).
- **Lean option (2 req/run):** fetch only page 1 of each listing. Evidence: the default sort lists `En stock` items first, then roughly newest `idProduit` first (OP p1 ids 29219, 29218, ...; the only in-stock blocks sit at the top; OP17 sold-out "Nouveau" items follow). So a newly open pre-order or a restock should surface on page 1. Not proven for a pending (sold-out) pre-order of an older product, which would sit in the sold-out block and could land on page 2+. Full 8-page sweep is the safe default; page-1-only is a defensible trade for the 5-min cadence. The shop shows sold-out items (`Rupture de stock`), so do NOT set `absence_means_unavailable`.
- **Redundant listings dropped:** the parent `jeux-de-cartes-c10.html` (all TCG incl. Lorcana, SWU...) is a superset with more pages. Pokemon sub-categories are assumed covered by the parent category (`show_sub_cat=1` in the page config; not verified per child).
- **Dedup note:** the two listing URLs are static, nothing is discovered dynamically. Inside a block the product href appears 3x (image, brand, title): use only `h3.bp_designation a`.

## Product container
Selector: `div.product_box`  (60 per full page; `fixtures/antretemps_op.html` = 60, `fixtures/antretemps_poke.html` = 60)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `div.bp[idproduit]` attr `idproduit` (html.parser lowercases it) | "29219" | stable numeric article id; same value in `.favoris_item[data-id]`. Variant products share one id. |
| name | `h3.bp_designation a` text, whitespace-collapsed | "One Piece JCC - Starter Deck 36 Eustass Captain Kidd (English) - Bandai" | raw has double spaces: `re.sub(r'\s+',' ')`. Brand in `.bp_marque` ("Bandai") |
| url | `h3.bp_designation a` attr `href` | "https://www.antretemps.com/one-piece-jcc-starter-deck-36-eustass-captain-kidd-english-bandai/" | already absolute |
| price | `div.bp_prix` text; on promo, `span.barrer_prix` is the struck old price, so remove it first and take the remaining text | "12,90 €"; promo block idx 36 -> "124,90 €" (old "144,00 €") | `&euro;` entity. No-price wording never observed |
| release | pre-order only: `div.bp_precommande` text | "Date de sortie : 19/10/2026 - 08/10/2026 en boutique" | seen on a non-TCG pre-order in the home fixture; format `DD/MM/YYYY` (first = web/ship date, second = in-store). Empty for normal products |
| availability | derived, below | | |
| image_url | `div.bp_image img` attr `src` | "https://www.antretemps.com/upload/image/one-piece-jcc---starter-deck-36---eustass-captain-kidd--english-----bandai-p-image-92741-moyenne.png?1785430232" | absolute |
| category | set by the scraper per listing: `"Cartes Pokémon"` / `"Cartes One Piece"` | | Carries the **game** (so `filters.is_target` + game detection pass; the site's own breadcrumb "TCG / Cartes à collectionner" would not). The **type** (Display, Booster, Coffret dresseur d'élite (ETB), Bundle, Tripack, Illustration Box) is in the `name` and is read from there by classify/deals. Also set `game_hint` per listing. Language is in the title: "(Français)", "(English)", "français", "(fr)". |

## Availability mapping
Observed per block:
- `div.bp_stock span.articleDispo` "En stock" + `.add_to_cart` "Achat rapide" -> orderable.
- `div.bp_stock span.articleRupture` "Rupture de stock" + `.add_to_cart` "Voir le produit" -> not orderable.
- Multi-variant products ("Pokebox Q3 2026 3 Variantes", "Official Sleeves ... 4 Variantes"): `div.bp_stock` holds `<ul class="dispoArticle"><li class="rupture"><span>Enel</span></li>...` one `li` per variant, class `rupture` when sold out (the in-stock class was not observed). No articleDispo/articleRupture span. Rule: any `li` not `rupture` -> in stock; all `rupture` -> OUT_OF_STOCK.
- Pre-order marker: `div.bp_etiquette .bp_etiquette_preco` with text "Précommande" (classes `bp_etiquette_nouveaute bp_etiquette_preco`) plus non-empty `div.bp_precommande` ("Date de sortie : ..."). Other labels in `.bp_etiquette` are NOT pre-orders: "Nouveau", "-13 %", "- 2 €".

Mapping:
- pre-order marker AND not orderable (Rupture / no "Achat rapide") -> `Availability.COMING_SOON`
- pre-order marker AND `En stock` + "Achat rapide" -> `Availability.PREORDER`
- no marker, "En stock" -> `Availability.IN_STOCK`
- no marker, "Rupture de stock" -> `Availability.OUT_OF_STOCK`
- unparseable -> `Availability.UNKNOWN`

**Orderability signal:** `span.articleDispo` ("En stock") together with the "Achat rapide" cart button (`javascript:ajout_panier(...)`).

Evidence and caveat: the only pre-order seen is a board game on the home page (Forêt Mixte, id 30182): label "Précommande", "Date de sortie : 19/10/2026", "En stock", "Achat rapide", i.e. an open pre-order. **No Pokemon/One Piece item carried the pre-order label on 2026-10-09.** The OP17 items (Display 24 boosters 269,90 €, Double Pack, Boosters; label "Nouveau") are "Rupture de stock" with no label or date, so they are currently plain OUT_OF_STOCK. How a *pending* TCG pre-order renders (label + "Rupture de stock"?) is **inferred, not observed**; the implementer should log any pre-order-marked block with an unexpected stock combination so the owner can confirm when one appears.

> ⚠️ Reserve `PREORDER` for pre-orders orderable now (label + "En stock"/"Achat rapide"). Label + sold out / no cart button = `COMING_SOON`. A price alone proves nothing.

## Implementation notes / gotchas
- **Use the short category path + `?numPage=N`**: `/jeux-de-cartes/pokemon-c649.html?numPage=2` works (it is the site's own "next" link). The long breadcrumb path `/jeux-de-cartes/les-differents-univers/pokemon-c649.html?numPage=6` silently ignores `numPage` and returns page 1 (verified), so a loop on it would fetch page 1 six times. Guard: break if a page contributes no new `idproduit`.
- Dedupe by `idproduit`.
- iso-8859-1: feed `response.content` (bytes) to BeautifulSoup.
- Yield accessories (Ultra Pro playmats etc.); do not filter in the plugin.
- Prices are `NN,NN €`; promo shows the struck old price first.
- Release dates exist only for pre-orders; names often carry months ("Décembre 2025").
- Spacing: my requests were ~3 s apart, no throttling seen. Default per-host rate limit is fine; no Shopify throttle group; no `impersonate` needed.
- Fixtures: `fixtures/antretemps.html` (home page, contains the pre-order block with label and date), `antretemps_op.html` (OP p1), `antretemps_op_p2.html` (OP last page, 36), `antretemps_poke.html` (Pokemon p1), `antretemps_poke_p2.html`, `antretemps_poke_p6.html` (last page, 39).

## Suggested skeleton
```python
@register
class Antretemps(BaseScraper):
    name = "antretemps"; base_url = "https://www.antretemps.com"
    LISTINGS = [("/jeux-de-cartes/pokemon-c649.html", "Cartes Pokémon"),
                ("/jeux-de-cartes/one-piece-c899.html", "Cartes One Piece")]
    def fetch(self):
        for path, cat in self.LISTINGS:
            seen, page, total = set(), 1, None
            while True:
                url = self.absolute(path) + f"?numPage={page}"
                soup = self.soup(self.get(url).content)          # bytes
                blocks = soup.select("div.product_box")
                total = total or int(soup.select_one(".total-products-count").get_text())
                fresh = 0
                for b in blocks:
                    p = self._parse(b, cat)                       # skip if no id
                    if p and p.id not in seen:
                        seen.add(p.id); fresh += 1; yield p
                if not fresh or page * 60 >= total: break
                page += 1
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "antretemps" to SITES in config.py
- [ ] Write sites/antretemps.py per field mapping above (short category paths)
- [ ] Add tests/test_antretemps.py asserting parse of fixtures (op p1: 60 blocks, first id 29219 "12,90 €" IN_STOCK; block idx 36 price "124,90 €"; home fixture block id 30182 -> PREORDER with release "19/10/2026"; a variants block does not crash)
- [ ] Verify: `.venv/bin/python run.py --site antretemps --dry-run` (expect 96 + 339 fetched)
- [ ] Confirm pre-order states are split: marker + sold out -> COMING_SOON, marker + En stock/Achat rapide -> PREORDER
- [ ] Confirm 8 requests/run (2 OP + 6 Pokemon), no repeated page-1 fetch, stop by total count

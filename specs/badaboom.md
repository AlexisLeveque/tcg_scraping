# Site spec: badaboom

- **Base URL:** https://www.badaboom-jeux.fr
- **Listing URL(s):**
  - Pokémon: `https://www.badaboom-jeux.fr/index.php?cPath=471_445&nb_per_page=100`
  - One Piece: `https://www.badaboom-jeux.fr/index.php?cPath=471_469&nb_per_page=100`
- **Rendering:** server-rendered HTML (custom platform — the storefront is
  "Shop Application" / "1&1 IONOS e-shop"-style software; footer links to
  `https://www.shop-application.com`). Not Shopify, not WooCommerce. Products,
  names, prices and stock text are all present in the raw HTML fetched with
  plain `curl`/`requests` — no JS execution needed. Evidence: `curl -sL` on
  both listing URLs returned HTTP 200 with the product grid inline (see
  fixture and the `grep -c` counts below).
- **robots.txt / rate limits:** `https://www.badaboom-jeux.fr/robots.txt` (200)
  disallows a long list of dynamic/account/search endpoints
  (`connexion.php`, `mon_compte.php`, `recherche*.php`, `ajax.php`,
  `index.php?*` — **note this last rule technically covers our listing URLs**,
  which go through `index.php?cPath=...`; see Gotchas below for the safe
  alternative). No explicit crawl-delay. No sitemap entries needed — the two
  category URLs are known directly. Be polite: 2 requests/run is trivial.
- **Games covered & how distinguished:** the site has a "Jeux de cartes à
  collectionner" (JCC) hub (`jeuxcartescollectionner-xsl-471.html`) with three
  sub-categories, one per game, confirmed by fetching the hub page:
  - Pokémon: `cPath=471_445` (`jcc-cartes-pokemon-boosters-coffrets-etb-et-accessoires-officiels-xsl-471_445.html`)
  - One Piece: `cPath=471_469` (`jcc-one-piece-card-game-boosters-displays-decks-et-accessoires-officiels-xsl-471_469.html`)
  - Riftbound (League of Legends TCG): `cPath=471_470` — **not scraped**, out
    of scope (neither Pokémon nor One Piece).

  Each listing URL is single-game, so the scraper should set `Product.game`
  explicitly per loop (`Game.POKEMON` / `Game.ONE_PIECE`) rather than relying
  on category-text detection — see "Category mapping" below.

## Pagination

The platform exposes a page-size selector (`nb_per_page`, options `25` / `50`
/ `100` — confirmed from the `<select name="nb_per_page">` markup) and a
`page=N` link for listings that exceed the page size (seen on
`nouveautes.php`, which has 35 products across 2 pages by default).

**Neither Pokémon nor One Piece needs pagination in practice**: with
`nb_per_page=100`, the Pokémon listing returns all 15 of its products on one
page (`Nombre de produits : 15`), and One Piece returns all 14
(`Nombre de produits : 14`) — both confirmed by fetching
`...&nb_per_page=100` and checking the `page_liste_produits_nb_articles`
counter against the actual block count.

**Stop condition (for robustness / future growth):** if
`page_liste_produits_nb_articles` ever reports a count > the number of
`div.liste_produits_produits_v16_article` blocks found, or if a
`span.liste-produits-pages-next a[rel="next"]` link is present, fetch
`&page=2`, `&page=3`, … until no blocks are returned or no next-page link
exists. At 100/page and ~15 products today, this is very unlikely to trigger
for a long time.

## Request budget

- **Listings to fetch per run:** 2 — the Pokémon category and the One Piece
  category, each with `nb_per_page=100`. This is the full, minimal covering
  set: the JCC hub confirms these are the only two sub-categories for these
  games, and `nb_per_page=100` returns the entire category in one request
  each (15 and 14 products respectively — both well under the 100 cap).
- **Max page size used:** `nb_per_page=100` — the real platform cap (options
  are 25/50/100; confirmed from the page-size `<select>` markup).
- **Estimated requests per run:** **2** (1 Pokémon listing × 1 page, 1 One
  Piece listing × 1 page; no discovery request needed — both listing URLs
  are static and known ahead of time).
- **Redundant listings dropped:** `nouveautes.php` (site-wide "new arrivals",
  35 products mixing board games, Pokémon and One Piece) was considered and
  dropped. Every Pokémon/One Piece product observed there is also reachable
  through its game category page (the platform files every product under its
  manufacturer/category tree as soon as it's listed for sale), so scraping it
  would only duplicate products already covered by the 2 category listings
  while adding a third request (plus a second page, since it holds more than
  25 items) for no additional coverage. Not scraped.
- **Dedup note:** not applicable here — both listing URLs are hardcoded
  constants, not discovered from a nav page, so there is nothing to dedupe.

## Product container

Selector: `div.liste_produits_produits_v16_article`
(15 products in the Pokémon fixture; verified with both BeautifulSoup
(`len(soup.select(...))  == 15`) and a raw string count of the exact class
attribute in the HTML — no other element on the page carries this class.)

Each block also carries a `data-pid="<id>"` attribute directly on the
container — the simplest possible id source (no regex needed).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `div[data-pid]` attribute | `"4863"` | Fallback: regex `-(\d+)\.html$` on the product URL — same value, confirmed on the same block. |
| name          | `a.titreproduitliste` (text) | `"Pokémon EV09 : Écarlate et Violet – Aventures ensemble - Booster"` | |
| url           | `a.titreproduitliste` attr=`href` | `"https://www.badaboom-jeux.fr/pokemon-ev09-ecarlate-et-violet-aventures-ensemble-booster-xml-471_445-4863.html"` | Already absolute; still pass through `self.absolute()` for safety. |
| price         | `span.prix` (text, inside `.boxe_la_prix`) | `"6.20 €"` | **Decimal point, not comma** (`"6.20 €"`, `"27.00 €"`, `"130.00 €"`) — unusual for a French site, worth a regression test. Price is present for both in-stock *and* out-of-stock items — there is no distinct "no price yet" wording anywhere observed (see Availability mapping). |
| release       | — (not present) | `None` | No release-date text was found anywhere in the listing or product-detail pages checked (`grep` for `précommande`, `bientôt`, `sortie le`, `disponible le`, and date patterns all returned zero hits across both category fixtures and two product detail pages). Leave `release=None`. |
| availability  | derived from `.boxe_la_stock` div's class (`la_stock_yes` / `la_stock_no`) | `IN_STOCK` or `OUT_OF_STOCK` | See mapping below — **there is no distinguishable third state**. |
| image_url     | `a.img_products img` attr=`src` | `"https://www.badaboom-jeux.fr/images/imagecache/215x300/png/Pokemon-EV09-ecarlate-et-Violet-Aventures-ensemble-Booster-POEV0902b.webp"` | Already absolute. |
| category      | not present per-item in the listing | — | See "Category mapping" below — set `game` directly instead. |

## Category mapping

**Do not derive `game` from a per-item category label** — the listing blocks
carry no per-product category/type text at all (only name, price, image,
stock). Instead, because each listing URL is single-game by construction
(confirmed against the JCC hub's 3 sub-categories), set `Product.game`
explicitly inside the loop for that listing:

- Products from `cPath=471_445` → `game=Game.POKEMON`
- Products from `cPath=471_469` → `game=Game.ONE_PIECE`

This sidesteps the "category must carry both game and type" trap entirely —
there is no `category` field to get wrong, and every product from a given
fetch is unambiguously one game. Product *type* (booster/display/coffret/
tripack/etb/pokébox/starter deck/…) is already spelled out in `name` for
every sample observed (`"...  Booster"`, `"Boîte Méga Clair de Lune"`,
`"Coffret ex..."`, `"Display Pokémon..."`, `"...Tripack"`, `"Pokébox..."`,
`"Starter Deck ST-31..."`), so `scraper/classify.py` can type these from the
title without any help from `category`. `category` can be left `""` (or set
to a cosmetic value like `"Pokémon"` / `"One Piece"`) — it plays no load-
bearing role here.

## Availability mapping

Evidence: fetched both category listings (`nb_per_page=100`) and two product
detail pages — one currently "En stock" (One Piece Starter Deck ST-34,
`.../starterdeckst34-xml-471_469-5728.html`) and one "Indisponible" (One
Piece OP17 Booster Display, an unreleased/very-recent set,
`.../op17-booster-display-24-en-xml-471_469-5757.html`):

- `.boxe_la_stock` inner `div.la_stock_yes` / text `"En stock"` → confirmed
  on the product page as a real "Ajouter au panier" (add-to-cart) button and
  `div.fa_stock_yes` → `Availability.IN_STOCK`
- `.boxe_la_stock` inner `div.la_stock_no` / text `"Indisponible"` → confirmed
  on the product page as `div.fa_stock_no` plus a **"M'avertir lorsque cet
  article est en stock"** (notify-me) widget instead of a working add-to-cart
  → `Availability.OUT_OF_STOCK`
- No price wording (`"Prix Bientôt Disponible"` or similar) was ever
  observed — a price is shown for every product regardless of stock state —
  so there is no `COMING_SOON` signal to key off either.

**Orderability signal:** the stock-state `<div>`'s own class,
`la_stock_yes` vs `la_stock_no` (mirrored on the product detail page as
`fa_stock_yes` / `fa_stock_no`, alongside a real "Ajouter au panier" button
vs a "M'avertir..." notify-me link). That is the *only* binary this platform
exposes.

> ⚠️ **This site does not expose a distinguishable pre-order-pending state.**
> Evidence: the One Piece OP17 display and OP17 double-pack — a set recent
> enough to plausibly still be pre-order-only — are both marked
> `"Indisponible"`, identically to how a genuinely sold-out older set (e.g.
> the EV09 booster) is marked. No release date, no "précommande" wording, no
> distinct badge/picto exists anywhere in the listing or product-detail HTML
> that was fetched (checked by `grep` for précommande/preco/bientôt/sortie
> le/disponible le and date patterns — all zero hits). **Do not invent a
> `COMING_SOON` or `PREORDER` state from this signal alone** — that would be
> a guess, not a scraped fact, and would violate "evidence before claims".
> Map the binary directly: `la_stock_yes` → `IN_STOCK`, `la_stock_no` →
> `OUT_OF_STOCK`. This still achieves the goal of catching a hot pre-order
> the moment it becomes orderable: `diff.py` fires `BACK_IN_STOCK` (not
> `PREORDER_OPEN`, since the site never reports `PREORDER`) on the
> `OUT_OF_STOCK → IN_STOCK` transition, which is an enabled event and alerts
> exactly the same way. The only difference is cosmetic (the Discord label
> reads "De retour en stock" rather than "Précommande ouverte" for a product
> that was really just-announced) — there is no loss of *coverage*, only of
> the more specific wording, because the site itself doesn't distinguish the
> two cases.

**Does the site hide out-of-stock products?** No —
`absence_means_unavailable` should be **`False`** (the default). Evidence:
the Pokémon fixture (`nb_per_page=100`) contains 9 `la_stock_no` /
"Indisponible" products out of 15 total, all still present in the listing
with a price and image — sold-out/not-yet-orderable items are shown, not
hidden.

## Implementation notes / gotchas

- **`index.php?*` is in `robots.txt`'s disallow list**, and the listing URLs
  used here go through `index.php?cPath=...&nb_per_page=100`. However, every
  category also has a clean "pretty" URL
  (e.g. `jcc-cartes-pokemon-boosters-coffrets-etb-et-accessoires-officiels-xsl-471_445.html`)
  which is **not** disallowed — it rewrites internally to the same
  `cPath=471_445` listing. That pretty URL defaults to `nb_per_page=25`,
  though, so the request-efficient `nb_per_page=100` query string has to be
  appended to it: confirmed that
  `.../jcc-cartes-pokemon-boosters-coffrets-etb-et-accessoires-officiels-xsl-471_445.html?nb_per_page=100`
  is the polite, robots-compliant way to fetch the full 100-per-page listing
  (same `cPath`, same rewrite target, and `?nb_per_page=` is not itself
  disallowed — only `sortorder_az=`, `sortorder_id=`, `currency=`,
  `switch_tpl=` and the bare `index.php?*` prefix are). **Use the pretty URL
  + `?nb_per_page=100`, not `index.php?cPath=...`, to stay off the
  disallowed path** while keeping the single-request/100-per-page shape.
- **Price uses a decimal point, not a comma** (`"6.20 €"`), unlike most
  French-site fixtures in this codebase — worth a specific test assertion so
  a future refactor of price parsing doesn't assume comma-only.
- **No release date is ever shown** — `release` should just be left `None`.
  Don't try to derive one from the name; none of the sampled names carry a
  parseable date either.
- **No distinct pre-order state** — see the Availability section above; this
  is the single biggest thing an implementer must not paper over with a
  guessed `PREORDER`/`COMING_SOON` split.
- The site is small (15 + 14 = 29 products across the two games today), so
  don't over-engineer pagination — just include the guarded loop per the
  Pagination section for when the catalogue grows past 100 per game.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)\.html$")

# (listing URL, game) — each listing is single-game, so game is set directly
# rather than derived from a per-item category (the blocks carry none).
_LISTINGS = [
    (
        "https://www.badaboom-jeux.fr/"
        "jcc-cartes-pokemon-boosters-coffrets-etb-et-accessoires-officiels-xsl-471_445.html",
        Game.POKEMON,
    ),
    (
        "https://www.badaboom-jeux.fr/"
        "jcc-one-piece-card-game-boosters-displays-decks-et-accessoires-officiels-xsl-471_469.html",
        Game.ONE_PIECE,
    ),
]


@register
class Badaboom(BaseScraper):
    name = "badaboom"
    base_url = "https://www.badaboom-jeux.fr"

    def fetch(self) -> Iterable[Product]:
        for list_url, game in _LISTINGS:
            yield from self._scrape_listing(list_url, game)

    def _scrape_listing(self, list_url: str, game: Game) -> Iterable[Product]:
        page = 1
        while True:
            sep = "&" if "?" in list_url else "?"
            url = f"{list_url}{sep}nb_per_page=100"
            if page > 1:
                url += f"&page={page}"
            html = self.get(url)
            soup = self.soup(html)
            blocks = soup.select("div.liste_produits_produits_v16_article")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, game)
                if product is not None:
                    yield product
            if not soup.select_one("span.liste-produits-pages-next a[rel='next']"):
                break
            page += 1

    def _parse_block(self, block, game: Game) -> Product | None:
        product_id = block.get("data-pid")
        title_tag = block.select_one("a.titreproduitliste")
        if not product_id or not title_tag:
            return None
        href = title_tag.get("href", "")
        if not product_id:
            m = PRODUCT_ID_RE.search(href)
            product_id = m.group(1) if m else None
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)
        price_tag = block.select_one("span.prix")
        price = price_tag.get_text(strip=True) if price_tag else None

        stock_div = block.select_one(".boxe_la_stock div")
        classes = stock_div.get("class", []) if stock_div else []
        if "la_stock_yes" in classes:
            availability = Availability.IN_STOCK
        elif "la_stock_no" in classes:
            availability = Availability.OUT_OF_STOCK
        else:
            availability = Availability.UNKNOWN

        img_tag = block.select_one("a.img_products img")
        image_url = self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "badaboom" to SITES in config.py
- [ ] Write sites/badaboom.py per field mapping above
- [ ] Add tests/test_badaboom.py asserting parse of fixtures/badaboom.html
      (15 products, mix of `la_stock_yes`/`la_stock_no`, `data-pid` ids,
      decimal-point prices)
- [ ] Verify: `.venv/bin/python run.py --site badaboom --dry-run`
- [ ] Confirm the pretty-URL + `?nb_per_page=100` form is used, **not**
      `index.php?cPath=...` (robots.txt disallows the latter)
- [ ] Confirm availability is the honest binary (`IN_STOCK` /
      `OUT_OF_STOCK` only) — do **not** invent a `COMING_SOON`/`PREORDER`
      split this site provides no evidence for
- [ ] Confirm the per-run request count matches the Request budget: 2
      requests/run (1 per game listing, both fully covered by
      `nb_per_page=100` today)
```

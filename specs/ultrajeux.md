# Site spec: ultrajeux

- **Base URL:** `https://www.ultrajeux.com`
- **Listing URL(s):**
  - Pre-orders: `https://www.ultrajeux.com/cat.php?cat=0&jeu=0&preco=1`
    (149 products, 8 pages, as of 2026-06-30)
  - New releases: `https://www.ultrajeux.com/cat.php?cat=0&jeu=0&nouveaute=1`
    (318 products, 16 pages, as of 2026-06-30)
  - These correspond to the "Précommandes" and "Nouveautés" nav links in the site header.
  - *Superseded 2026-10-03:* the scraper now reads, per game (`jeu=4` Pokémon,
    `jeu=1031` One Piece), `preco=1` and `nouveaute=1` to the end plus the first 3
    pages of the game's whole catalogue (`cat.php?cat=0&jeu=N`, sorted newest
    release first) — ~11 requests instead of ~23, and products that left the
    nouveautés window stay refreshed for a while. Accessory product types are
    dropped in the plugin. See the `sites/ultrajeux.py` docstring.
- **Rendering:** Server-rendered HTML. Product names, prices, release dates, and
  images are all present in the raw HTML response. No JS rendering, no XHR/JSON API,
  no `__NEXT_DATA__`, no `application/ld+json` blocks. A plain `requests` fetch
  (i.e. `self.get`) is sufficient. **No headless browser needed.**
- **Encoding:** The page declares `<meta charset="ISO-8859-1">`. `requests` respects
  this when using `response.text`, so `self.get()` returns correctly decoded French
  characters. When reading the fixture file from disk, open as bytes and pass to
  BeautifulSoup, or open with `encoding='iso-8859-1'`.
- **robots.txt / rate limits:** `https://www.ultrajeux.com/robots.txt` contains only
  `User-agent: *` with **no `Disallow` and no `Crawl-delay`** — fully permissive.
  No Cloudflare, no 403, no JS challenge observed. Standard Firefox UA returns HTTP 200.
  The framework's `HttpClient` throttle is sufficient.
- **Games covered & how distinguished:** `jeu=0` is multi-game (board games, card
  games, TCG, RPG, events — sorted newest-first). Adding `&jeu=4` filters to Pokémon;
  `&jeu=1031` filters to One Piece Card Game. On the general listing, game is encoded
  only in `name` and `category` text — **do not set `game_hint`**; leave game
  detection to the core engine's keyword filter.

## Pagination

Both listing URLs follow the same pattern:

```
# Page 1 (no suffix needed; &page=1 also works)
cat.php?cat=0&jeu=0&preco=1
cat.php?cat=0&jeu=0&nouveaute=1

# Pages 2..N
cat.php?cat=0&jeu=0&preco=1&page=2
cat.php?cat=0&jeu=0&nouveaute=1&page=2
```

The simplest loop: start at `page=1`, always append `&page={page}` (the server
accepts it even for page 1). **Stop condition:** break when
`soup.select_one("a[title='Page Suivante']")` is absent, OR when the page yields
zero `div.block_produit` elements.

Sample pager HTML (fixture page 1 of 8):
```html
<div class="html_link_search">
  <p><b>149 produits</b></p>
  <p>
    <span class="current">1 / 8</span>
    <a href="cat.php?cat=0&amp;jeu=0&amp;preco=1&amp;page=2" title="Page Suivante">&gt;</a>
    <a href="cat.php?cat=0&amp;jeu=0&amp;preco=1&amp;page=8" title="Dernière Page">&gt;&gt;</a>
  </p>
</div>
```

## Product container

Selector: `div.block_produit`

**20 products per page** in the preorder fixture (fixture path:
`fixtures/ultrajeux.html`). Same selector and inner selectors apply to the
nouveautés listing.

Note: Game-hub landing pages (e.g. `jeu-4-pokemon.html`) also use `div.block_produit`
for category navigation tiles, and those have the additional class `lien_type`. They
lack a `p.titre a` element — use the absence of that element as a skip guard.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id` | regex `r'produit-(\d+)-'` on `p.titre a[href]` | `"32728"` | Numeric string; stable and unique within the site. Skip block if no match. |
| `name` | `p.titre a` → `.get_text(strip=True)` | `"Old King's Crown"` | The `<a>` contains a `<b>` child; `get_text()` on the `<a>` flattens it correctly. A country-flag `<img>` is a *sibling* of `<a>` inside `p.titre`, not nested inside `<a>`, so it does not pollute the text. |
| `url` | `p.titre a[href]` via `self.absolute(href)` | `"https://www.ultrajeux.com/produit-32728-..."` | href is relative; always use `self.absolute()`. |
| `price` | `p.prix span.prix` (first); fallback `p.prix span.titre_pourcent` | `"7,90 €"` / `"Prix Bientôt Disponible"` | See price extraction detail below. |
| `release` | `p.disponibilite b` → `.get_text(strip=True)` | `"Sortie le 01/02/2027"` | Full selector path is `p.disponibilite > span > b`; the descendant `p.disponibilite b` matches. May be absent on some blocks; guard with `if tag`. |
| `availability` | derived from `price` text and `release` text | `PREORDER` | See availability mapping below. |
| `image_url` | `img.produit_scan[src]` via `self.absolute(src)` | `"https://www.ultrajeux.com/images/produits/normal/32728.jpg"` | Absent for freshly-listed items (guard: `if img_tag and img_tag.get("src")`). Src is already absolute when present; `self.absolute()` is a no-op on absolute URLs but safe to call. |
| `category` | `span.main_bloc_article_titre a` → `.get_text(strip=True)` | `"Réflexion"`, `"Jeu de Cartes Microgames"` | On some game-hub pages the span has no `<a>` child (e.g. `<span class="main_bloc_article_titre">One Piece Card Game</span>`); fall back to the span's own `get_text()` if the `<a>` is absent. |

### Price extraction detail

`p.prix` has three documented structures:

1. **No price yet:**
   ```html
   <p class="prix"><span class="titre_pourcent">Prix Bientôt Disponible</span></p>
   ```
   `span.prix` absent; read `span.titre_pourcent` text.

2. **Normal price:**
   ```html
   <p class="prix"><span class="prix">7,90 €</span></p>
   ```
   `span.prix` present with the numeric price string.

3. **Discounted price:**
   ```html
   <p class="prix">
     <span class="titre_pourcent">Promo -10%</span>
     58,50 €
     <span class="prix">52,60 €</span>
   </p>
   ```
   Both spans present. **`span.prix` holds the after-discount price**; read it
   first. Reading `span.titre_pourcent` first would return the badge ("Promo -10%"),
   not the price.

Recommended parse order: try `p.prix span.prix` first; if absent fall back to
`p.prix span.titre_pourcent`; last resort `p.prix.get_text(strip=True)`.

## Availability mapping

The `p.disponibilite b` text and `p.prix` content together determine availability.
The `span` within `p.disponibilite` carries a CSS `color` style that correlates but
is not authoritative — use the **text** of the `<b>` tag instead.

| `price` text | `release` (`p.disponibilite b`) text | Availability | Notes |
|---|---|---|---|
| `None`, or contains `"bientôt"` / `"bientot"` (case-insensitive) | any | `COMING_SOON` | Literally: `"Prix Bientôt Disponible"` in `span.titre_pourcent` |
| numeric (e.g. `"7,90 €"`) | `"Sortie le DD/MM/YYYY"` | `PREORDER` | darkviolet span; unreleased |
| numeric | `"Disponible le DD/MM/YYYY"` | `PREORDER` | green span; future date, orderable now |
| numeric | `"Disponible"` (bare) | `IN_STOCK` | green span; no date |
| numeric | `"Indisponible"` | `OUT_OF_STOCK` | red span |
| numeric | absent or other | `PREORDER` | safe default on `preco=1` page |

*Added 2026-10-03:* `"Disponible en Magasin"` (in-store stock only) → `OUT_OF_STOCK`.
Verified on the live product page (produit-33282): two Paris shops "Disponible", no
add-to-cart, only "Alertez-moi !". More generally a tile whose `p.selecteur` offers
the "Alertez-moi !" button and no `input[type=submit]` ("Ajouter") cannot be ordered
online: a dated release text then maps to `COMING_SOON`, anything else to
`OUT_OF_STOCK`. The rows above apply only to tiles with a cart.

**On the `preco=1` (preorders) listing**, only `COMING_SOON` and `PREORDER` appear
in practice. `IN_STOCK` and `OUT_OF_STOCK` are encountered on the `nouveaute=1`
(new releases) listing.

### Availability span color (informational only)

| CSS color | Wording | Meaning |
|---|---|---|
| `color: darkviolet` | `"Sortie le DD/MM/YYYY"` | Preorder, not yet released |
| `color: green` | `"Disponible le DD/MM/YYYY"` or `"Disponible"` | Orderable / in stock |
| `color: red` | `"Indisponible"` | Out of stock |

### Add-to-cart button as availability cross-check (optional)

The `p.selecteur` section contains either:
- `<input type="submit" value="Ajouter">` — item can be ordered
- `<input type="button" value="Alertez-moi !">` — item cannot be ordered (COMING_SOON or allocation full)

A product with a real price but `"Alertez-moi !"` button signals the preorder
allocation is exhausted; the release/price-based logic above still applies but the
implementer may wish to map this to `OUT_OF_STOCK` instead of `PREORDER`. The
existing scraper does not check the button.

## Implementation notes / gotchas

1. **Encoding is ISO-8859-1.** `self.get()` returns correctly decoded text via
   `requests`. When reading the fixture from disk for tests, use
   `open(path, encoding='iso-8859-1')` or pass raw bytes to BeautifulSoup and let it
   detect the charset from the `<meta>` tag.

2. **Price selector order is load-bearing.** Always check `span.prix` before
   `span.titre_pourcent`. Discounted items have both; checking `titre_pourcent` first
   returns the promo badge, not the price.

3. **Guard against absent fields.** `img.produit_scan` and `p.disponibilite b` are
   absent for some freshly-listed products. `span.main_bloc_article_titre a` may be
   absent when the category span has no hyperlink.

4. **Skip non-product blocks.** Any `div.block_produit` without a `p.titre a`
   descendant is a navigation tile; return `None` from `_parse_block` and skip it.

5. **Multi-game listing — no `game_hint`.** The `preco=1` URL returns all games.
   Pokémon and One Piece items are identified by the engine's keyword/name filter.
   Do not set `game_hint` on the class.

6. **Duplicate IDs across listing pages.** A product that was a preorder and has now
   shipped may appear on both `preco=1` and `nouveaute=1`. The engine's dedup key is
   `{site}:{id}` and handles state transitions via `availability` change detection.
   Scraping both URLs and yielding both is safe.

7. **Pokémon jeu ID = 4; One Piece jeu ID = 1031.** The nav anchor for One Piece
   reads `<a href="jeu-1031-one-piece-card-game.html" ... jeu="1029">` — the `jeu`
   HTML attribute says 1029 but the URL uses 1031. In `cat.php` params, `jeu=1031`
   is correct (confirmed: `cat.php?cat=0&jeu=4&preco=1` returns 12 Pokémon preorders;
   `cat.php?cat=0&jeu=1031&preco=1` returns 0 One Piece preorders as of recon, i.e.
   none listed at that moment — not a bug).

8. **No anti-bot protection observed.** Standard Firefox UA, plain `requests`, HTTP 200.

## Suggested skeleton

```python
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"produit-(\d+)-")


@register
class UltraJeux(BaseScraper):
    name = "ultrajeux"
    base_url = "https://www.ultrajeux.com"

    # Scrape both preorders and new releases for full coverage.
    _list_urls = [
        "https://www.ultrajeux.com/cat.php?cat=0&jeu=0&preco=1",
        "https://www.ultrajeux.com/cat.php?cat=0&jeu=0&nouveaute=1",
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            yield from self._scrape_listing(list_url)

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        page = 1
        while True:
            html = self.get(f"{list_url}&page={page}")
            soup = self.soup(html)
            blocks = soup.select("div.block_produit")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product
            if not soup.select_one("a[title='Page Suivante']"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        title_tag = block.select_one("p.titre a")
        if not title_tag:
            return None  # navigation tile, not a product
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)

        name = title_tag.get_text(strip=True)

        cat_a = block.select_one("span.main_bloc_article_titre a")
        cat_span = block.select_one("span.main_bloc_article_titre")
        category = (cat_a or cat_span).get_text(strip=True) if (cat_a or cat_span) else ""

        price = self._parse_price(block)

        release_tag = block.select_one("p.disponibilite b")
        release = release_tag.get_text(strip=True) if release_tag else None

        img_tag = block.select_one("img.produit_scan")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=self._availability(price, release),
            image_url=image_url,
        )

    @staticmethod
    def _parse_price(block) -> str | None:
        prix_p = block.select_one("p.prix")
        if not prix_p:
            return None
        price_span = prix_p.select_one("span.prix")  # check real price FIRST
        if price_span:
            return price_span.get_text(strip=True)
        tpc = prix_p.select_one("span.titre_pourcent")
        text = (tpc or prix_p).get_text(strip=True)
        return text or None

    @staticmethod
    def _availability(price: str | None, release: str | None) -> Availability:
        if not price:
            return Availability.COMING_SOON
        norm_price = price.lower()
        if "bientôt" in norm_price or "bientot" in norm_price or "disponible" in norm_price:
            return Availability.COMING_SOON
        if release:
            norm_rel = release.lower()
            if norm_rel == "indisponible":
                return Availability.OUT_OF_STOCK
            if norm_rel == "disponible":
                return Availability.IN_STOCK
            # "Sortie le" and "Disponible le" (with a date) both map to PREORDER
        return Availability.PREORDER
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"ultrajeux"` to `SITES` in `config.py`
- [ ] Write `sites/ultrajeux.py` per field mapping and skeleton above
- [ ] Ensure `HttpClient` does not force UTF-8 decoding (must use `response.text`,
  which respects the server's declared `charset=ISO-8859-1`)
- [ ] Add `tests/test_ultrajeux.py` asserting parse of `fixtures/ultrajeux.html`
  yields 20 products; spot-check:
  - id `32728` → name `"Old King's Crown"`, price `"Prix Bientôt Disponible"`, availability `COMING_SOON`, release `"Sortie le 01/02/2027"`
  - id `29572` → name `"Microgame - Baiser Mortel"`, price `"7,90 €"`, availability `PREORDER`, release `"Sortie le 31/12/2026"`
  - id `12981` → name `"CLANK ! - Dans l'Espace !"`, price `"52,60 €"`, availability `PREORDER`, release `"Disponible le 31/12/2026"`
  - id `32728` → `image_url` is not None; id `32639` → `image_url` is None (missing scan)
- [ ] Verify: `.venv/bin/python run.py --site ultrajeux --dry-run`
- [ ] Confirm Pokémon and One Piece products appear in dry-run output (they are on
  later pages of the preco listing and will be visible after a full crawl)

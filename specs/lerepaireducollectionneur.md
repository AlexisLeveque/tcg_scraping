# Site spec: lerepaireducollectionneur

- **Base URL:** `https://www.lerepaireducollectionneur.fr`
- **Listing URL(s):** five hardcoded per-language/per-game **collection** JSON endpoints
  (no root `/products.json` — see "Request budget" for why):
  - `https://www.lerepaireducollectionneur.fr/collections/pokemon-francais/products.json?limit=250&page=1`
  - `https://www.lerepaireducollectionneur.fr/collections/pokemon-japonais/products.json?limit=250&page=1`
  - `https://www.lerepaireducollectionneur.fr/collections/pokemon-chinois/products.json?limit=250&page=1`
  - `https://www.lerepaireducollectionneur.fr/collections/pokemon-coreen/products.json?limit=250&page=1`
  - `https://www.lerepaireducollectionneur.fr/collections/one-piece/products.json?limit=250&page=1`
- **Rendering:** JSON API — **Shopify** storefront. `robots.txt` opens with
  `"# Shopify storefront. Public product, collection, page, blog, policy, cart, and
  localized HTML is crawlable."` (fetched 2026-09-03, 200 OK, plain `curl`, no TLS
  fingerprinting resistance observed during this recon). Nothing in `robots.txt`
  disallows `/products.json` or `/collections/*/products.json`.
- **robots.txt / rate limits:** Standard Shopify robots (`Disallow: /admin`,
  `/cart/`, `/checkout`, `/account`, `/services`, `/sf_*`; no crawl-delay for
  `User-agent: *`). Sitemap not checked (unnecessary — collection handles were
  read from `/collections.json`, see below).
- **Games covered & how distinguished:** Mixed multi-collectible storefront — Pokémon
  (FR/JP/CN/KR imports), One Piece Card Game (mixed FR/JP/EN/CN), **plus** a large
  Dragon Ball Fusion World sub-catalogue, graded/vintage single cards, figurines,
  plushies, binders and sleeves. None of those extras are tracked games here, and none
  of them are fetched — scoping to the 5 collections below excludes them naturally
  (see "Redundant listings dropped").
  **The site itself has already done the game/language sorting for us**: five curated
  Shopify collections (`pokemon-francais`, `pokemon-japonais`, `pokemon-chinois`,
  `pokemon-coreen`, `one-piece`) exist, are collectively disjoint (verified: the union
  of their product ids equals the sum of their individual counts — 338 = 41 + 195 + 22
  + 19 + 61, no overlap), and give game **and** language for free — no title/body_html
  classifier is needed (unlike `cardlabtcg`). **Evidence that a title-only classifier
  would be wrong to rely on**: only 123/195 (63%) of `pokemon-japonais` titles contain
  the literal string "pokemon" and only 54/61 (89%) of `one-piece` titles contain
  "one piece" — e.g. `"DRACAUFEU sp Lvl X ED1 002/016"` (Pokémon collection) and
  `"Set Complet NatsuComi 2026"` (One Piece collection) name no game at all in their
  titles — so `category` must still carry the game token explicitly (see "Field
  mapping"); it's just that here the *source* of that token is the collection handle,
  not a regex over the title.

## Pagination

`GET /collections/<handle>/products.json?limit=250&page=N`. `limit=250` is Shopify's
hard cap (confirmed against the root catalogue, see below). Every one of the 5 target
collections fits in a **single page** — page-1 counts fetched live: `pokemon-francais`
41, `pokemon-japonais` 195, `pokemon-chinois` 22, `pokemon-coreen` 19, `one-piece` 61,
all `< 250` ⇒ `iter_collection_products`'s "short page ⇒ last page" stop condition
fires after page 1 for every one of them; page 2 of `pokemon-francais` was fetched
live to confirm (`{"products": []}`). **No pagination loop actually iterates more
than once per collection in practice.**

## Request budget

> **Update 2026-10-03 (coverage audit) — 6 collections, 6 requests.** The three JP
> "Coffret Pokémon 30th Celebration" boxes (Kanto / Johto / Hoenn) are in none of the
> five collections below; they sit in `coffrets-premium` (37 products, Pokémon only,
> the shop's permanent premium-box shelf) and `pokemon-30e-anniversaire` (8, this wave
> only). `coffrets-premium` is now read last, labelled "Pokémon", and a product it shares
> with a language collection keeps that collection's copy (first copy wins) — live, 34 of
> its 37 boxes are also in `pokemon-japonais`. A box read only from it takes its language
> from the product ("Langue : Japonais (JPN)" in the description, else a language word in
> the title) and stays `None` only when neither says.

- **Listings to fetch per run:** the 5 collections above — 1 request each.
- **Max page size used:** `limit=250`, Shopify's real cap (the store-wide root
  `/products.json?limit=250` was also fetched during recon and needed 4 pages for
  980 products total — confirming 250 is genuinely the ceiling, not an artifact of a
  small catalogue).
- **Estimated requests per run: 5.** One request per collection; none needs a second
  page.
- **Redundant listings dropped:**
  - **The store-wide root `/products.json`** (980 products across 4 pages) was fetched
    and inspected first, and dropped. It costs *fewer* raw requests (4 vs. 5) but
    carries **no reliable per-product game signal** to sort those 980 products by
    game: `product_type` is `''` for 247/980 products and otherwise carries
    grading-tier labels like `"SR JAP"`/`"AR JAP"`, not a game; `vendor` is the shop's
    own name for all 980; `tags` are present on only 71/980 products and never say
    "pokemon"/"one piece". Using it would require re-deriving a title/body_html game
    classifier from scratch (the `cardlabtcg` pattern) for no benefit, since the shop
    already publishes exactly the right 5 pre-sorted collections. One more request per
    run than the theoretical minimum is a fair trade for not re-deriving a classifier
    the site has effectively already done for us. Dropped in favour of the
    collections.
  - **`drop-14-09`** ("Cartes japonaises", 124 products) and **`cartes-gradees`**
    ("Cartes gradées", 55 products) — these are the shop's graded/vintage **single
    card** marketplace collections. `drop-14-09` overlaps `pokemon-japonais` on 50 of
    its 124 products (the other 74 are Pokémon singles not otherwise collected
    anywhere); `cartes-gradees` was not fetched at all (its handle alone — "graded
    cards" — combined with the observed title shape of the drop-14-09/pokemon-japonais
    overlap is sufficient to place it in the same "singles marketplace" bucket).
    Neither is fetched: fetching them would add nothing but individual-card noise
    already excluded client-side (see "Single-card exclusion" below) from the 5
    collections that already contain every one of these singles that matters for game
    attribution.
  - **`pokemon-display-japonais`** (59), **`booster-japonais`** (56),
    **`coffrets-premium`** (39), **`booster-francais`** (28), **`coffret-francais`**
    (28), **`etb-bundle-upc`** (21), **`pokebox-fr`** (6), **`meilleures-ventes-*`**
    (8-11 each) — all **product-type or "best sellers" sub-slices** of the same
    catalogue the 5 language/game collections already contain in full (a display is
    still tagged into `pokemon-japonais`; a "meilleures ventes" item is still tagged
    into its game collection). Fetching them would only add duplicate ids to dedupe,
    not new coverage. Dropped.
  - **`dragon-ball`** / **`meilleures-ventes-dragon-ball`**, **`figurines`**,
    **`peluches`**, **`items-dexception`**, **`portes-cles`**, **`pokeball`**,
    **`classeur`**, **`tapis-de-jeu`**, **`protection-*`**, **`sleeve-toploader`**,
    **`accessoire`** — different game (Dragon Ball) or non-card merchandise
    (figurines, plushies, binders, sleeves, keychains, playmats). Out of scope
    entirely; not fetched.
- **Dedup note:** the 5 collection handles are **hardcoded** in the scraper (read once
  from a recon-time `collections.json?limit=250` call — 31 collections total, never
  fetched at runtime), not discovered from a nav page at request time, so there is no
  href-dedup step needed. The 5 collections are confirmed disjoint (see above), so no
  same-run `dict`-by-id accumulation is strictly required either — a flat `yield from`
  over all 5 is safe — though it costs nothing to add as insurance (`sites/outpost.py`
  pattern) in case the shop ever re-tags a product into two of these collections.

## ⚠️ Mandatory Shopify conventions (this IS a Shopify store)

- Use `scraper/shopify.py`'s `iter_collection_products(self, handle)` for the guarded
  pagination loop (page cap, non-JSON guard, non-array guard) — call it once per
  hardcoded collection handle.
- **Never read `variants[0]` as ground truth — multi-variant products are common here**
  (Sans blister / Avec blister, character-split boxes) and the site lists the
  **unavailable** variant first as often as not. Concrete evidence, fetched live:

  | Product | variant[0] | any-orderable |
  |---|---|---|
  | `BOOSTER XY ORIGINES ANTIQUES` (id `15071716737372`) | `Groudon` 139.90€ **available:false** | `true` (Tyranocif/Hoopa) |
  | `DISPLAY POKÉMON MEGA BRAVE (M1L)` | `Avec blister` 99.00€ **available:false** | `true` (`Sans blister` 89.00€) |
  | `Display Pokémon Cyber Judge (sv5m)` | `Sans blister` 64.90€ **available:false** | `true` (`Avec blister` 80.00€) |
  | `Display pokémon japonais mega inferno x (m2)` | `Avec blister` 199.00€ **available:false** | `true` (`Sans blister` 149.90€) |

  Reading `variants[0]` alone would report all four of these **out of stock** when
  they are genuinely orderable (just not in the exact variant listed first). Use
  `any(v["available"] for v in variants)` for orderability and
  `cheapest_orderable_price(variants)` for price, per `scraper/shopify.py`.
- Set `throttle_group = "shopify"` (CI-enforced by `tests/test_throttle_groups.py`).
- Set `impersonate = "chrome"` (CI-enforced by the same test) — per project policy
  every Shopify site fetches via `curl_cffi`, even though this store answered plain
  `curl`/`requests` with 200 throughout this recon session.

## Product container

Not HTML — one JSON object per product in `data["products"]` of each collection's
`products.json` response. Counts per collection (live, page 1, `limit=250`):
`pokemon-francais` 41, `pokemon-japonais` 195, `pokemon-chinois` 22, `pokemon-coreen`
19, `one-piece` 61 — **338 total** across the 5 target collections.

## Single-card exclusion (the one legitimate plugin-side filter)

> **Update 2026-10-03 (coverage audit).** Promo cards and figurines in `one-piece` were
> tracked: "Carte Luffy P-159 Premium Card Collection 29th…" is *rescued* by its
> "premium"/"collection" words, and "Figurine ONE PIECE × NBA MASTER STARS…" names no
> card at all. A title that **leads** with "Carte" or "Figurine" is now dropped with no
> rescue, and promo numbers ("218/XY-P") and card numbers ("ST21-014") count as
> single-looking. The "Livret … Premium Card Collection 25th / FILM RED / UTA…" booklets
> stay: they are the One Piece Premium Card Collection line `data/products.json` groups
> across 25 shops.

Like `sites/japondemande.py`, these collections mix a handful of **individual
(graded/ungraded) single cards** in with sealed products — their titles also say
"Pokémon"/"One Piece" so the central keyword filter can't drop them, and this is
squarely the "product class the core cannot distinguish" case `CLAUDE.md` calls out
as the one legitimate plugin-side filter (see `japondemande`'s `is_card_product`
precedent).

**Plain `filters.is_card_product(product, config.CARD_KEYWORDS)` is not precise enough
here on its own** — evidence: it would also drop 21 genuinely sealed/new-release
products that name no container keyword (`"Set Cartes One Piece Card Game —
Exclusivité V Jump"`, `"Livret Promo One Piece Tony Tony Chopper 1"`, `"Livre One
Piece Magazine Vol.21 + Promo Scellé"`, `"VALISETTE POKÉMON DRACAUFEU"`…) while
missing some singles it should catch. Use a sharper, evidence-backed rule specific to
this shop instead: **exclude a product only when its title looks like a single card
AND `is_card_product` does not also match** (so a container word always wins and
rescues the false negatives above):

```python
FRACTION_RE = re.compile(r"\b\d{1,3}\s*/\s*\d{1,3}\b")          # "102/108", "240/193"
GRADING_RE = re.compile(
    r"\bPSA\s*\d+|\bBGS\s*\d+|\bCGC\s*\d+|\bCCC\d+|Gold Label|carte grad[ée]e", re.I)

def _looks_like_single(title: str) -> bool:
    return bool(FRACTION_RE.search(title) or GRADING_RE.search(title))

# drop only if it looks like a single AND has no sealed-product container word:
if _looks_like_single(title) and not is_card_product(product, config.CARD_KEYWORDS):
    return None
```

Validated against the full 338-product population (5 collections, live fetch):
**51 products excluded**, all genuine single cards on manual inspection (e.g.
`"Aquali Gold Star FR Ex Gardiens Du Pouvoir 102/108"`, `"Carte gradée Monkey D.
Luffy SP OP05-119 SEC CCC10 Gold Label"`, `"Carte Gum Gum event OP09-078 R ⭐️
PSA10"`), while all 21 of the container-less-but-genuinely-sealed products above are
correctly kept. **287 of 338 products (85%) are expected to be tracked** — this is
the number to compare `--dry-run` against.

**Known residual gap (2 products, both harmless):** `"Ectoplasma Et Mimiqui Gx"` and
`"AMPHINOBI 218/XY-P PROMO"` are single cards whose titles carry neither a numeric
`x/y` fraction nor a grading-company token (a promo card number like `XY-P` has a
non-numeric denominator, so `FRACTION_RE` correctly doesn't fire — and firing on it
would risk swallowing a real `OP-17`-style *set* code elsewhere). These two stay
tracked as ordinary (non-card-keyword) products; worst case they show up in Discord
as an odd single-card alert once, not a silent drop. Not worth broadening the regex
for two items — extend it later if more slip through.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(product["id"])` | `"15542163931484"` | Shopify numeric id, stable |
| name          | `product["title"]` | `"Booster de 3 Cartes Promo One Piece Saikyo Jump 5 May 2026"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `.../products/booster-promo-one-piece-saikyo-jump-may-2026` | |
| price         | `cheapest_orderable_price(variants)` — **never `variants[0]`** | `"39.99 €"` | when no variant is orderable, `cheapest_orderable_price` falls back to the cheapest *listed* price (a sold-out preview) — matches project convention |
| release       | regex over (HTML-entity-decoded) `body_html` — see below | `"Date de sortie : 16 Juillet 2026"` | raw text; `None` if no match |
| availability  | derived — see mapping below | `PREORDER` | |
| image_url     | `product["images"][0]["src"]` if present | `"https://cdn.shopify.com/s/files/.../pokemon-3-cartes-promo-one-piece-saikyo-jump-5-may-2026-....png?v=..."` | |
| category      | `f"{game_label} {lang_label}".strip()`, both fixed per collection (see table below) | `"Pokémon Japonais"` | **must carry the game token** — see "Games covered" above for why the title alone can't be trusted |
| language      | fixed per collection for the 4 Pokémon ones; `None` for `one-piece` (genuinely mixed — see gotcha below) | `"jp"` | |

Collection → game/language table (hardcoded in the scraper, not derived per-product):

| handle | game label | `Product.language` | category |
|---|---|---|---|
| `pokemon-francais` | Pokémon | `"fr"` | `"Pokémon Français"` |
| `pokemon-japonais` | Pokémon | `"jp"` | `"Pokémon Japonais"` |
| `pokemon-chinois` | Pokémon | `"cn"` | `"Pokémon Chinois"` |
| `pokemon-coreen` | Pokémon | `"kr"` | `"Pokémon Coréen"` |
| `one-piece` | One Piece | `None` | `"One Piece"` |

`release` extraction: `html.unescape` the raw `body_html`, strip tags, then search for
one of `date de sortie`, `sortie officiel(?:le)?`, `expedition et retrait` /
`expédition et retrait`, `disponibilit[ée].{0,4}expedition|disponibilit[ée].{0,4}expédition`
(case-insensitive, accents both forms since the site doesn't normalize its own copy),
capturing up to ~60 chars or the next newline/tag. Matched 6/338 fixture products
live (evidence): `"DISPLAY POKÉMON MEGA BRAVE (M1L)"` → `"Date de sortie : 1 er aout"`;
`"Carte Luffy P-159 Premium Card Collection..."` → `"Date de sortie : 16 Juillet
2026"`; `"Livret Promo One Piece Tony Tony Chopper 1"` → `"Sortie officiel 23 Avril
2026"`; `"Booster de 3 Cartes Promo One Piece Saikyo Jump 5 May 2026"` → `"Expédition
et retrait magasin à partir du 26 août 2026 pour la première vague de"`. `None` for
everything else (most products have no release-date line in `body_html` at all — it
is only used on newer/pre-order listings).

## Availability mapping — the pre-order tell (evidence-based)

**Shopify variant `available` is the orderability signal** (`any(v["available"] for v
in variants)`, per the mandatory multi-variant rule above). It alone doesn't say
*which kind* of non-/orderable state a product is in — that comes from whether
`body_html` carries pre-order wording (French, since this is a French retailer):
`précommande` / `precommande` / `pre-order` / `preorder` (case/accent-insensitive).

Cross-tab measured on the full 338-product population (5 collections, post
single-card exclusion — 287 tracked):

| `available` | pre-order wording in `body_html` | count | → Availability |
|---|---|---|---|
| `true`  | yes | 6   | `PREORDER` (open — orderable now) |
| `true`  | no  | 88  | `IN_STOCK` |
| `false` | yes | 1   | `COMING_SOON` (announced, not yet orderable) |
| `false` | no  | 192 | `OUT_OF_STOCK` |

**Evidence the split is real** (not just a price/tag coincidence):
- `"Booster de 3 Cartes Promo One Piece Saikyo Jump 5 May 2026"` — single variant
  `available: true`, body reads *"Précommande Booster contenant 3 Cartes promo one
  piece saikyo jump 2026 — Expédition et retrait magasin à partir du 26 août 2026..."*
  → **PREORDER**, and it is genuinely addable to cart today at 39.99 €.
- `"Livre One Piece Magazine Vol.21 + Promo Scellé"` — both variants
  `available: true`, body opens *"⌛ Article en Précommande — Réservez dès maintenant
  votre exemplaire. Disponibilité & expédition estimées : Décembre 2026."* → also
  genuinely orderable now, a real deposit-style pre-order → **PREORDER**.
- `"Set Cartes One Piece Card Game — Exclusivité V Jump"` — same pattern, same
  outcome.

**⚠️ This shop has essentially no observed `COMING_SOON` state — read this before
concluding the shop has no pre-announcement stage.** Only 1 of 338 products combines
`available:false` with pre-order wording, and that one case (`"Coffret Pokémon
Chinois Nouvel An Lunaire 2026"`, body: *"Envoi sous 48h (sauf si votre commande
comporte des précommandes, dans ce cas voir la description de l'item précommandé)"*)
is a **false positive** — that sentence is boilerplate shipping-policy language about
*other* products in the same order, not a claim this specific box is pre-order. The
mapping rule still correctly classifies it `COMING_SOON` (harmless: both
`COMING_SOON` and `OUT_OF_STOCK` are non-alerting under `NOTIFY_ONLY_ORDERABLE`), but
don't mistake this single row for validated `COMING_SOON` evidence.

**The likely real explanation, from independent evidence** (see "Implementation
notes" below for the full discrepancy): `collections.json` reports `pokemon-francais`
has **51** products while `/products.json` for that same collection returns only
**41** — a 10-product gap not explained by pagination (page 2 verified empty).
`pokemon-japonais` shows a smaller 198-vs-195 gap. The most likely explanation is that
this shop **doesn't publish a product to the storefront until it's ready to sell** —
i.e. the announced-but-not-orderable stage happens entirely off-catalogue (draft/
unpublished in Shopify admin), so this scraper structurally cannot see a `COMING_SOON`
pre-order the way `cardlabtcg`/`outpost` do. This is not fixable client-side. Products
still transition `PREORDER → IN_STOCK` and `OUT_OF_STOCK → IN_STOCK`/`PREORDER`
observably (a product simply *appears* in the collection already at `PREORDER`, which
still fires `NEW` rather than `PREORDER_OPEN` — a real but minor loss: the "just
opened" signal becomes "just spotted", one run later at most given the 5-min cadence).

**Orderability signal (state which field decides it):** Shopify variant `available`
(`any(v["available"] for v in variants)`). The pre-order-wording regex only decides
*which* non-/orderable sub-state applies; it never overrides `available`.

> ⚠️ Per the standing project rule: do **not** collapse `available:false` +
> pre-order-wording into `PREORDER` — that is `COMING_SOON`. Only
> `available:true` + pre-order wording is `PREORDER`. This shop simply has very few
> observed instances of the pending state (see above) — the rule must still be
> written to distinguish them, for the rare row (and any future one) where it occurs.

## Implementation notes / gotchas

- **Multi-variant products are common** (41/338 in the fixtures) — see the mandatory
  Shopify-conventions section above; this is not a rare edge case on this store.
- **`collections.json` `products_count` doesn't match `/products.json`'s returned
  count** for at least two of the five target collections: `pokemon-francais` reports
  51 vs. 41 actually returned (page 2 confirmed empty, so it's not a pagination
  artifact), `pokemon-japonais` reports 198 vs. 195. `pokemon-chinois` (22),
  `pokemon-coreen` (19) and `one-piece` (61) match exactly. Evidence doesn't
  conclusively say why (most likely: draft/unpublished products still assigned to the
  collection by rule, which is benign — those aren't real storefront listings anyone
  can buy anyway) — flagged per the project's "evidence before claims" rule rather
  than asserted. Not actionable from the scraper side; noted here so a future
  `--dry-run` discrepancy against `collections.json` isn't mistaken for a bug.
- **No `absence_means_unavailable` needed.** Sold-out products stay listed with
  `available: false` and a real price rather than disappearing — 192/338 fixture
  products are currently unavailable and still present in their collection's
  `products.json`. No evidence of listings vanishing when sold out.
- **`tags` are present on only 71/338 products** (`"shoptok"` ×50, `"Dresskare"` ×5 —
  internal merchandising labels, not game/pre-order signals) — don't use them for
  anything.
- **`product_type` is inconsistent junk for typing** (`"item FR"`, `"Drop 14/09"`,
  `""`, `"display"`, `"Coffret"`, `"ONE PIECE"` mixed within a single collection) —
  don't use it for anything beyond the (already-covered) `is_card_product` category
  string fed into the single-card exclusion check.
- **`one-piece`'s language is genuinely mixed and mostly untagged** — only 28/61
  titles carry an explicit language word (`"Japonais"`, `"Chinoise"`, `"Japanese"`…);
  the rest (McDonald's Japan promos, Shonen/Saikyo Jump magazine tie-ins, NatsuComi
  event promos) name no language at all. Left as `Product.language = None` so the
  central `filters.is_french` heuristic applies (defaults to French absent a tag) —
  this will misclassify some Japanese-import One Piece promos as French for the
  curated French-only deal channels. Documented, not fixed here (same class of gap as
  `docs/curation-plan.md`'s "per-site language defaults" item) — an implementer who
  wants to close it could hardcode `"jp"` only for titles matching a JP-tell like
  `saikyo jump|shonen jump|natsucomi|mcdonald`, but this spec doesn't mandate it.
- **HTML-entity decoding matters for the release/pre-order regexes** — `body_html`
  encodes `&` as `&amp;` (e.g. `"Disponibilité &amp; expédition estimées"`), so
  `html.unescape()` before matching, or the "disponibilité...expédition" pattern
  silently never fires.

## Suggested skeleton

```python
from __future__ import annotations

import html
import re
from collections.abc import Iterable

import config
from scraper.base import BaseScraper
from scraper.filters import is_card_product
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price, iter_collection_products

FRACTION_RE = re.compile(r"\b\d{1,3}\s*/\s*\d{1,3}\b")
GRADING_RE = re.compile(
    r"\bPSA\s*\d+|\bBGS\s*\d+|\bCGC\s*\d+|\bCCC\d+|Gold Label|carte grad[ée]e", re.I)
PREORDER_RE = re.compile(r"pr[eé]-?commande|pre-?order", re.I)
RELEASE_RE = re.compile(
    r"(date de sortie|sortie officiel(?:le)?|expedition et retrait|"
    r"expédition et retrait|disponibilit[ée].{0,4}expedition|"
    r"disponibilit[ée].{0,4}expédition)\s*:?\s*[^\n<]{0,60}", re.I)

# handle -> (game category label, Product.language)
_COLLECTIONS = {
    "pokemon-francais": ("Pokémon Français", "fr"),
    "pokemon-japonais": ("Pokémon Japonais", "jp"),
    "pokemon-chinois": ("Pokémon Chinois", "cn"),
    "pokemon-coreen": ("Pokémon Coréen", "kr"),
    "one-piece": ("One Piece", None),  # genuinely mixed language, see spec gotcha
}


@register
class Lerepaireducollectionneur(BaseScraper):
    name = "lerepaireducollectionneur"
    base_url = "https://www.lerepaireducollectionneur.fr"
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle, (category, language) in _COLLECTIONS.items():
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, category, language)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, category: str, language: str | None):
        product_id = str(p.get("id") or "")
        variants = p.get("variants") or []
        if not product_id or not variants or not p.get("handle"):
            return None

        title = p.get("title", "").strip()
        if FRACTION_RE.search(title) or GRADING_RE.search(title):
            dummy = Product(id=product_id, name=title, url="", category=category)
            if not is_card_product(dummy, config.CARD_KEYWORDS):
                return None  # single card, no sealed-product container word

        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)
        body = html.unescape(p.get("body_html") or "")
        has_preorder_wording = bool(PREORDER_RE.search(body))
        if has_preorder_wording:
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

        m = RELEASE_RE.search(re.sub(r"<[^>]+>", " ", body))
        images = p.get("images") or []

        return Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{p['handle']}",
            price=price,
            release=m.group(0).strip() if m else None,
            availability=availability,
            image_url=images[0]["src"] if images else None,
            category=category,
            language=language,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "lerepaireducollectionneur" to SITES in config.py
- [ ] Write sites/lerepaireducollectionneur.py per field mapping above, using
      `scraper/shopify.py`'s `iter_collection_products` + `cheapest_orderable_price`
      (never `variants[0]`) across the 5 hardcoded collection handles
- [ ] Set `throttle_group = "shopify"` and `impersonate = "chrome"` on the class
- [ ] Implement the single-card exclusion (`FRACTION_RE`/`GRADING_RE` AND NOT
      `is_card_product`) — confirm it drops ~51/338 and rescues the container-less
      sealed products named in the spec (`"Set Cartes One Piece Card Game — Exclusivité
      V Jump"`, `"Livret Promo One Piece Tony Tony Chopper 1"`, `"VALISETTE POKÉMON
      DRACAUFEU"`)
- [ ] Add tests/test_lerepaireducollectionneur.py asserting parse of the 5
      `fixtures/lerepaireducollectionneur_*.json` files
- [ ] Verify: `.venv/bin/python run.py --site lerepaireducollectionneur --dry-run`
- [ ] Confirm pre-order states are split: `available:false` + pre-order wording ->
      COMING_SOON, `available:true` + pre-order wording -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN) — note this shop has almost no
      observed COMING_SOON rows (see spec), so don't be surprised if `--dry-run` shows
      pre-orders arriving already-open (NEW, not PREORDER_OPEN) in practice
- [ ] Confirm the per-run request count is 5 (one page per collection, no root
      `/products.json`, no `drop-14-09`/`cartes-gradees` singles collections fetched)
- [ ] Compare `--dry-run` tracked count against the ~287/338 expected coverage
      (338 minus ~51 excluded singles); investigate if it's materially lower

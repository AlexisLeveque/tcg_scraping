# Site spec: allofgeek

- **Base URL:** https://www.allofgeek.store (custom PHP storefront on Apache since 2026-12-22; the WooCommerce store and all of `/wp-json/` are gone). Belgian shop "All of Geek by JonAx", EUR.
- **Listing URL(s):** `https://www.allofgeek.store/` (the homepage inlines the whole catalogue)
- **Rendering:** server-rendered JSON inside an inline `<script>` (`const data=[...];`). No JSON endpoint, no headless browser, no HTML card parsing (the grid is built client-side from `data`).
- **robots.txt / rate limits:** not re-requested for this rebuild (the previous recon found no robots file, only the homepage answered). No rate-limit headers looked for beyond that. **Rung: plain browser headers** (`curl` with a Firefox UA, empty cookie jar -> 200, 54 KB). No challenge.
- **Session / token:** none needed. The response sets a `__Host-aogstore` cookie and embeds a CSRF token; both only serve the cart (`/?pulse22`, `/?test=panier`). **Never call those** (they are cart writes).
- **Games covered & how distinguished:** each item has `cat`: `Pokémon`, `One Piece`, `Magic`, `Lorcana`, `Yu-Gi-Oh!`, `Accessoires`, `TCG KAYOU`. No One Piece item in today's payload, but the menu code lists the category.
- **Fixture:** `fixtures/allofgeek.html` (the full homepage, CSRF token replaced by `REDACTED`). **Delete `fixtures/allofgeek.json`** (dead WooCommerce payload) together with the old tests.

## Pagination
None. `data` is the complete catalogue (44 items). "Afficher la suite" (`limit=12`, `limit+=12`) and "Tout voir" only slice that array in the browser. No stop condition.

## Request budget
- **Listings to fetch per run:** 1 (`GET /`)
- **Max page size used:** n/a, everything is in one document (~54 KB, much of it footer base64 images)
- **Estimated requests per run:** **1**
- **Redundant listings dropped:** category and pre-order "views" are client-side filters of the same array, not URLs. There are no product pages. Images are not fetched by the scraper.
- **Dedup note:** no URL discovery.

## Product container
Not a CSS selector. Locate the literal `const data=` and decode one JSON value from there:

```python
i = page.index("const data=") + len("const data=")
data, _ = json.JSONDecoder().raw_decode(page, i)
```

Use `raw_decode`, not a `\[.*?\];` regex (descriptions and names are free text). A missing marker, or a value that is not a list, must **raise** (never yield nothing or a partial list). 44 items in the fixture, 44 unique ids.

Item shape (excerpt):
```
{"i":9907,"maxPerClient":4,"lotSize":2,"lotUnit":18990,"grams":750,
 "name":"Pokémon JCC - Méga-Évolution - Display de Pack de Booster ME07 Poings Fluides (Display x36) - FR",
 "promo":null,"price":20000,"qty":9,"cat":"Pokémon","img":"/?image=d180f282...","vis":0,
 "pre":true,"stock":true,"desc":"Date de sortie 06/02/2027","edited":true,"availableForMe":4}
```

## Field mapping
| Product field | Rule | Sample value | Notes |
|---------------|------|--------------|-------|
| id | `str(item["i"])`, **no prefix** | "9907" | see "Ids" below |
| name | `" ".join(item["name"].split())` | "Pokémon JCC - ... ME07 Poings Fluides (Display x36) - FR" | plain UTF-8 after JSON decoding, no HTML entities |
| url | `f"{base_url}/#produit-{i}"` | "https://www.allofgeek.store/#produit-9907" | no product pages exist (detail is a modal, the JS reads no id from the URL); the fragment only keeps URLs distinct |
| price | `item["price"]` in cents -> `"200,00 €"` | 20000 | see "Price" below |
| release | regex on `item["desc"]`: `Date de sortie\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})` (I) | "06/02/2027" | **no colon** today (it had one before); dd/mm/yyyy; present on 3 of the 4 ME07 items; `desc` may be "" |
| availability | `pre` + `stock` | PREORDER | below |
| image_url | `self.absolute(item["img"])` | "https://www.allofgeek.store/?image=57bbf4fb..." | verified: 200 `image/jpeg` without cookie (Discord can embed it) |
| category | `item["cat"]` | "Pokémon" | carries the game; see below |
| language | `classify.extract_language(name)` | "fr", "cn" (9826 "Booster 30ans Chinois") | |

### Ids: keep the bare integer
The new shop **kept the WooCommerce post ids**: 28 ids are shared between the old `fixtures/allofgeek.json` and the new payload, and all 28 have the same name (ignoring punctuation). Examples: 9225 (ME04 display), 9009, 8740, 9826. New items continue above the old maximum (old fixture max 9832, new max 9910). A prefix (`a{id}`, as for curiouspop) would break that continuity: every product would re-alert as NEW and `history.db` rows, overrides and merges would be orphaned.
**To check before merge** (recon did not read the live state): for every id present in both the live `state/allofgeek.json` and the dry-run, the names should match, especially for ids >= 9833.

### Price
`price` is what the shop charges for one unit: `showPrice()` displays `price` (with `originalPrice` struck through when set), and `lotAmount()` bills `q*price`. When `promo` is set it equals `price` (14 items have `originalPrice`, no `promo != price` case). `lotSize`/`lotUnit` is a quantity discount (9907: 2 x 189,90) and must be **ignored**. `originalPrice` is the old price, never use it. `woocommerce.format_price` is not needed; `f"{cents/100:.2f}".replace(".", ",") + " €"`.

### category (checked against both consumers)
`cat` alone: game detection sees "Pokémon"/"One Piece"; pack-count typing gets its type words from the title. There is no `precommandes` category any more, so the old title-based game inference is unnecessary.

## Availability mapping
`pre` = `item["pre"]` **or** the name starts with `Précommande` (accent-folded). The ME07 pre-orders have no prefix, so the flag is the main signal.

- `pre` and not `stock` -> `COMING_SOON`
- `pre` and `stock` -> `PREORDER`
- not `pre` and `stock` -> `IN_STOCK`
- not `pre` and not `stock` -> `OUT_OF_STOCK`

**Orderability signal:** `item["stock"]` (the page's `allowed(p)` returns 0 when false: no add-to-cart button, tag "Épuisé"). `stock == (qty > 0)` on all 44 items. Ignore `availableForMe`/`maxPerClient` (per-session purchase limits).

Observed: (pre, stock) = (True, True) 6, of which 4 Pokémon ME07 and 2 Lorcana; (False, True) 36; (False, False) 2 (Magic 9282, 8993); **(True, False) none**, so the COMING_SOON case is inferred, not seen. The payload has no field that separates "not yet open" from "sold-out pre-order"; both read COMING_SOON, so a reopening fires `PREORDER_OPEN`.

> `PREORDER` only when orderable now (`pre` AND `stock`). A price alone does not prove that.

`vis` is 0 on every item; meaning unknown (presumably visibility, filtered server-side). Do not filter on it.

### Sold-out items and absence
Sold-out items **can** stay listed (9282, 8993 show "Épuisé"), but products do also disappear: the 3 ME06 pre-orders, the OP-13 display 8278 and many other items that were out of stock in the November fixture are not in the new payload. Whether that was the migration or routine pruning cannot be told. **Recommendation: set `absence_means_unavailable = True`.** Its precondition holds (one request, one JSON array, complete or nothing), and it is what lets a hidden-then-relisted product alert. This requires the raise-on-bad-payload rule above.

## Scope (plugin-side exclusions)
Only classes the core cannot tell apart:
- `cat == "Accessoires"`
- normalised name matching `\b(nintendo|switch|console|cartouche|yahtzee|monopoly|dobble|boxbreak|assurance|pca|psa)\b`. In today's payload this drops 8049 and 8046 (Switch games filed under `cat: "Pokémon"`, which pass the keyword gate).

Everything else goes to the core (`filters.is_target` drops Magic, Lorcana, etc.).

## Expected yield (verified by running this mapping over the fixture)
44 items, **8 tracked**, all Pokémon:
- PREORDER: 9910 (18,90 €), 9909 (39,90 €, release None), 9908 (6,00 €), 9907 (200,00 €)
- IN_STOCK: 9826 (cn, 9,00 €), 9225 (215,00 €), 9009 (199,90 €), 8740 (35,90 €)

One Piece sealed: 0 today.

## Shop on pause
The old store answered 503 "Boutique en pause" when the owner shut it. Keep that as `SiteClosed`; what the new platform serves when paused is **unknown**. Simplest form, still 1 request: fetch `/` with `impersonate="chrome"` (not for any anti-bot reason: the `requests` transport retries 503 three times and raises `RetryError` without the body, `curl_cffi` does not retry and keeps it). On an HTTP error whose status is 503 and whose body matches `boutique\s+en\s+pause`, raise `SiteClosed`; also raise it if a 200 page has no `const data=` but matches that phrase. Anything else re-raises.

## Implementation notes / gotchas
- UTF-8. In tests, `FIXTURE.read_bytes().decode("utf-8")`.
- No `throttle_group` (own host).
- The `ME07` hero banner and menu are decoration; only `data` matters.
- "Nous serons absents du 23 au 25 décembre" only delays order processing.

## Suggested skeleton
```python
@register
class Allofgeek(BaseScraper):
    name = "allofgeek"
    base_url = "https://www.allofgeek.store"
    absence_means_unavailable = True

    def fetch(self):
        page = self._homepage()            # one GET, SiteClosed on the pause page
        for item in _catalogue(page):      # raw_decode; raises if missing/not a list
            product = self._parse_item(item)
            if product is not None:
                yield product
```

## Ready-to-go checklist for the implementation agent
- [ ] "allofgeek" is already in SITES in config.py (no change)
- [ ] Rewrite sites/allofgeek.py per the field mapping above
- [ ] Rewrite tests/test_allofgeek.py against fixtures/allofgeek.html; `git rm fixtures/allofgeek.json`
- [ ] Cover synthetically: pre + out of stock -> COMING_SOON, missing `const data=` raises, pause page -> SiteClosed
- [ ] Verify: `.venv/bin/python run.py --site allofgeek --dry-run` (8 tracked)
- [ ] Check id/name agreement with the live state before merge
- [ ] Confirm pre-order states are split (COMING_SOON vs PREORDER)
- [ ] Confirm 1 request per run

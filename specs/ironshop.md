# ironshop.fr — scraper spec

IronShop, a physical card shop in Paray-le-Monial with a Shopify storefront.
Recon date: **2026-08-18**.

## Platform

Shopify (`ironshop.fr`, `.myshopify.com` alias `a05jqx-hp`, theme "xtra").
Being Shopify, the scraper sets both of the mandatory attributes enforced by
`tests/test_throttle_groups.py`:

- `throttle_group = "shopify"` — Shopify rate-limits per client IP across every
  store, so this site queues behind the shared clock.
- `impersonate = "chrome"` — Shopify's edge 429s urllib3's TLS fingerprint.

No Cloudflare challenge, no bot manager: the pages answer 200 to plain `curl`
and to the project's client alike.

## The shop is a singles house — this drives the whole design

| collection | products |
|---|---|
| `pokemon` | 4 882 (of which `pok-mon-single` 4 867) |
| `one_piece` | 2 834 (of which `one-piece-single` 2 807) |
| `magic` | 2 783 (2 777 singles) |
| whole catalogue | ~10 700 |

The **sealed** range this project tracks is ~25 items. Everything below follows
from that ratio.

## Request budget — 4 requests/run, via tag listings

> **Update 2026-10-03 (coverage audit) — 5 requests/run.** The tags no longer cover
> everything the shop sells: its vintage and Play! Pokémon boosters (five in stock —
> "Booster de Play! Pokémon Packs Récompense Première/Sixième/Septième Série", "Booster
> Pokemon Expension Pack 1996"…) carry **no tag**, only the product type `TCG - Scellé`.
> Shopify's built-in `/collections/types?q=TCG%20-%20Scell%C3%A9` (HTML, same
> `ul#collection` grid) lists exactly that type: 13 products, no singles (the shop types
> those otherwise), 8 of them Pokémon. It is read as a fifth listing, *not* bound to a
> game (it also holds Lorcana, Riftbound and a One Piece item), so the runner reads the
> game off the title. "One Piece OP15 Avant-premeir" there is an event ticket (it sits in
> the shop's `tcg-event-avant-premier` collection) and is dropped on its token. Still
> unreachable: "Pokemon Académie de Combat" (no tag, no type).

```
/collections/one_piece/pr%C3%A9vente            →  1 product
/collections/one_piece/scell%C3%A9              → 19 products
/collections/pokemon/pr%C3%A9vente              →  0 products
/collections/pokemon/pok%C3%A9mon-scell%C3%A9   →  5 products
```

The `prévente` listings are fetched **first** on purpose: a product carrying
both tags is kept from the first listing that yields it, and the pre-order
reading is the one to keep. `PREORDER` and `IN_STOCK` are both orderable, so
preferring it loses nothing, while the reverse order reports an open pre-order
as `IN_STOCK` — and `diff.py` then fires `BACK_IN_STOCK`/`NEW` instead of
`PREORDER_OPEN`.

Shopify serves `/collections/<collection>/<tag>` as the collection page filtered
to one tag, and this merchant tags every sealed listing (`Scellé` on One Piece,
`Pokémon Scellé` on Pokémon, `Prévente` on pre-sales). One request each, single
page each (the grid paginates at 24; `<link rel="next">` in `<head>` is the
signal, absent on the last page).

The pagination path is verified against this theme rather than assumed: none of
the tag listings is long enough to paginate, so `/collections/one_piece` (2 834
products) was used — page 1 carries `<link rel="next" href="…?page=2">` and
page 2 carries both `prev` and `next` (→ page 3). That page-1 response is saved
as `fixtures/ironshop_paginated_p1.html`, and the test drives `_scrape_listing`
across it into a real terminal page to prove the scraper follows the link and
stops.

**Paths must be percent-encoded.** Every tag here is accented and the shop 404s
anything else — `/collections/pokemon/scelle` returns a page with zero products
rather than an error, so an un-encoded URL fails *silently*.

### Why not `products.json`

`products.json` cannot filter, only paginate 250 at a time, so covering the
sealed range through it means sweeping both game collections whole: **20 + 12 =
32 requests/run**, at 288 runs/day, to surface 25 products.

Neither tag-filtered alternative exists:

- `/collections/<c>/<tag>/products.json` → **404** (tested, both games, with and
  without accents).
- `/collections/<c>/<tag>.atom` → **200 but unfiltered**: it silently returns the
  whole collection (One Piece singles included, `self` link pointing back at
  `one_piece.atom`). A silent wrong answer, so it must not be used.
- The theme advertises `filter.p.tag` / `filter.p.product_type` in its markup,
  but the parameters are **ignored** — `?filter.p.tag=Scellé` returned all 2 834
  products. Only the tag *path* filters.

### Why not the shop's own sealed collections

They lag reality, measured:

- `one-piece-produit-sceller` lists **11** of the 19 One Piece sealed products.
  It misses both OP-17 displays (FR and EN) and both Illustration Boxes — i.e.
  precisely the new releases this project exists to catch.
- `collections.json`'s `products_count` is a **stale cache**: it claimed 39 for
  `tcg-pokemon-produit-scelle`, which holds 5 (confirmed against both
  `products.json` and the collection page's own "5 produits" counter). Do not
  size anything from that field.

### Coverage audit (full sweep, 2026-08-18)

Both game collections were swept whole (32 requests, one time) and diffed
against what the tag pages return. Of 7 716 Pokémon + One Piece products, the
tag pages miss **36 non-single items**:

- **35** are a single frozen bulk import dated 2026-06-24 — TCGplayer-shaped
  rows (tags "Near Mint"/"Normal"), *every one* unavailable, several at a
  placeholder price (`1 000,00 €`, `600,00 €`). Pokémon tins, blisters, ETBs,
  theme decks, One Piece booster boxes. The shop does not sell these; they are
  catalogue data.
- **1** is the OP-16 pre-sale double pack, which the `prévente` listing covers.

Nothing the shop actively sells sits outside the tags. Note the merchant does
re-tag an import row when it becomes real stock (the ME01 display appears in
both the legacy `pok-mon-box-set` collection *and* under `Pokémon Scellé`), so
the tag is the shop's own marker for "this is a product we sell".

**Known gap:** a sealed product the merchant forgets to tag is invisible to this
scraper. The cost of closing it is the 32-request sweep above; not worth it at
288 runs/day for a range this size. Re-run the audit if the shop's sealed
catalogue ever looks smaller than expected.

## Page cost

Each tag page is ~600 KB of HTML against ~30 KB for a `products.json` page —
but four of them is still far less traffic than the 32-request sweep they
replace. Shopify's Section Rendering API (`?sections=<id>`) returns the same
grid in 90 KB and **was rejected**: the section id embeds the theme template id
(`template--29453745881465__main-collection`), which changes when the merchant
edits the theme, trading a silent breakage for a byte saving we don't need.

## Field mapping

Grid card: `ul#collection li.product-card` — always **scoped to the grid**.
The game is a property of the listing rather than of the product, so a card the
theme renders outside the grid (a "recently viewed" carousel, or the
suggestions an empty tag page is liable to show — `pokemon/prévente` holds 0
products today) would otherwise be emitted with that listing's hardcoded game
and a fabricated category. Verified: all 19 / 5 / 1 cards sit under
`ul#collection` in the three fixtures.

| field | source | notes |
|---|---|---|
| `id` | `button[data-product-id]` | numeric Shopify product id |
| `name` | `h3 a` text | |
| `url` | `h3 a[href]`, absolutised | `/products/<handle>` |
| `game` | **the listing URL** | not read off the product — see below |
| `category` | game label + `h3 span.small` | e.g. `One Piece / Bandai / One Piece TCG` |
| `price` | `p.price` text | raw, `€19,99` / `€1.000,00` |
| `release` | `div.info` description text | labelled forms only — see below |
| `availability` | the `unavailable` class on the `<li>` | see below |
| `image_url` | first `figure img[src]`, absolutised | protocol-relative in source |

### `id` — and the fallback

The numeric id lives on the wishlist button the theme renders in every card. If
that button ever disappears (it is a theme element, `class="… hidden"`, subject
to a settings change) the scraper falls back to the URL handle rather than
skipping the card. Rationale: losing every product is silent — an empty
catalogue is indistinguishable from a shop with no stock — whereas a key change
costs one duplicate `NEW` alert per product, once, and self-heals.

The fallback strips any query string and fragment before taking the last path
segment. This theme's card links are clean, but Shopify grids commonly append
`?variant=` / `?_pos=&_sid=`, and a variant id inside the key would change it
whenever the default variant does — recurring duplicate alerts rather than the
one-off above.

### The listing decides the game

Each URL is bound to a `Game` (as in `sites/givet.py`) and the game's label is
prepended to `category`. This is not cosmetic: **Pokémon cards carry no vendor
line at all** (`h3 span.small` is absent on all 5), and the keyword gate matches
`config.KEYWORDS` against name + category. Only the game label is hardcoded,
never a type word.

### Availability

The state is a class on the `<li>`, not text:

| card | availability |
|---|---|
| no `unavailable` class ("N en stock") | `IN_STOCK` |
| `unavailable` class ("Rupture de stock") | `OUT_OF_STOCK` |
| pre-sale, orderable | `PREORDER` |
| pre-sale, `unavailable` | `COMING_SOON` |

**The buy button is not a signal.** The theme prints "Ajouter au panier" on
sold-out cards too — verified on the OP-16 pre-sale, which is `unavailable`,
shows "Rupture de stock", and still renders the button.

A card is a pre-sale when it came from a `prévente` listing **or** its name
carries "prévente"/"précommande" (this merchant titles them `… FR - PRÉVENTE`),
so a pre-sale filed under the `scellé` tag is still read as one. Mapping an
unavailable pre-sale to `COMING_SOON` rather than `OUT_OF_STOCK` is deliberate:
when it opens, the alert then reads "Sortie" instead of "De retour en stock" for
an item that was never in stock.

The theme also runs a pre-order app (`ul.f8pr-preorder` is in the product-page
markup) but it is **empty on every product** today — no product is currently
sold as a buyable pre-order, so that element is not read.

`absence_means_unavailable` stays **False**: this shop shows its sold-out items,
so a product missing from a run is a fetch gap, not a sell-out.

### Release dates

The grid embeds each product's full description, which carries a release date
for 21 of the 24 sealed products, in two labelled forms: `Date de sortie : 31
juillet 2026` (20×) and `Sortie officielle : 28 août 2026` (1×).

**Only those labelled forms are matched.** The same descriptions use the bare
word in prose — "premier set principal en sortie mondiale", "et sortie
anticipée" — which a looser pattern captures as the release date.

### Price

Kept raw, as every site does; `scraper.deals.parse_price` reads this format
directly including the thousands separator (`€1.000,00` → 1000.0 EUR).

**Zero** products in the 7 716-item catalogue carried a `compare_at_price` when
this was written, so a discounted card's markup is unobserved. The parser drops
`<s>`/`<del>` nodes defensively — concatenating an old and a new price would
corrupt the one field this project alerts on.

### Language needs no handling

The merchant suffixes every name with `- FR` or `- EN`, which
`filters.is_french` already reads (the uppercase code is matched
case-sensitively). No `language_hint`, no per-product language.

## Core bug this site exposed — `EXCLUDE_KEYWORDS` substring matching

`config.EXCLUDE_KEYWORDS` contains `"event"` (to drop tournament tickets) and
`filters.is_target` matched exclusions as **plain substrings** of the
accent-stripped text. French puts that string inside two words that matter here:
**pr(event)e** and **r(event)e**. So a shop titling its pre-sales "… -
PRÉVENTE" — this one — had exactly its pre-orders dropped, silently, since an
untracked product leaves no trace in state, logs, or the status board.

Fixed in `filters.is_target` by anchoring exclusion keywords at a leading word
boundary (trailing side left open, so "event"→"events" and "tournoi"→"tournois"
still exclude), the same construction and reasoning as
`deals._keyword_pattern`. The inclusion keywords are untouched.

Blast radius checked before changing it: across every saved fixture, **no
product name at any other site** collides ("revente" hits were page boilerplate;
the rest were JavaScript identifiers, which the filter never sees). The live
effect is one product, this shop's OP-16 pre-sale, going from dropped to
tracked.

## Live verification (2026-08-18)

`run.py --site ironshop --dry-run`: **25 fetched, 25 tracked, 0 errors, ~1.5 s**.

Spot checks:
- `Display Pokémon Méga-Évolution Nuit Noire (ME05) - 36 boosters - FR`,
  `€220,00`, in stock → `6,11 € / booster 🔥 BON PLAN` (correct: 36 read from
  the name, under the 6.4 EUR threshold).
- `One Piece OP-17 - Display … (24 boosters) - FR`, `€250,00`, out of stock,
  release `28 août 2026`.
- `One Piece OP-16 - Booster Double Pack FR - PRÉVENTE` → `COMING_SOON`.

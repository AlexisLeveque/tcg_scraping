# Site spec: pokecop

> **Scope widened 2026-09-27 — this supersedes the single-page target below.** The owner
> asked for invitations on *every* product, at an hourly cadence. Every `/liens/<slug>`
> payload embeds the same site-wide `data.invitations.games[].series[].items[].suppliers[]`
> index (the key this spec originally said to ignore), and
> **`https://pokecop.com/liens/_payload.json`** carries that index and nothing else.
> Verified 2026-09-27: 10 series (me01–me06, 30-anniversaire, pokebox,
> premiers-partenaires, heros-transcendants — exactly the `/liens` index), **45 Amazon
> invitations, 45 unique ASINs**, and the per-set payloads agree with it (`series:me06`
> has only Cardmarket "upcoming" links, as does the index — the "me06 invitation" noted
> under *Sibling pages* was this index, embedded in that page). So the scraper fetches
> that one URL (1 request/run), throttled to ~hourly via `config.SITE_MIN_INTERVAL`.
> Product names are prefixed with the series name (item names such as "Bundle 6
> boosters" repeat across sets), with the series `setCode` appended only when it is a
> real expansion code (`ME02`, not the placeholders `30TH` / `ME--`). The fixture
> `fixtures/pokecop.json` is now that index payload. After review: **no `price` is
> carried** (the field below is pokecop's reference price, not Amazon's) and the site
> opts out of price history (`record_history = False`). The rest of this document is the
> original single-page recon, kept for the devalue format and the field notes.

- **Base URL:** https://pokecop.com
- **Listing URL(s):** https://pokecop.com/liens/30-anniversaire (the one page requested;
  see "Sibling pages" below for what else exists but is explicitly out of scope)
- **Actual fetch target (this is what `fetch()` should call):**
  `https://pokecop.com/liens/30-anniversaire/_payload.json`
  — Nuxt's server-rendered page-data payload for that route. Verified byte-identical
  with and without the build-id cache-busting query param (`?_b=<hash>`), so the
  scraper does **not** need to discover a build id first: fetch this exact URL, no
  query string, every run.
- **Rendering:** Nuxt 3 (Vue) SSR site. The HTML itself is boilerplate/CSS; the actual
  product data ships as a **devalue-encoded JSON payload**, either inline in the page
  (`<script id="__NUXT_DATA__">`, minimal/shell in this case) or — the one to use — at
  the sibling static path `<page-url>/_payload.json`, served with
  `content-type: application/json`. This is the same JSON API pattern the framework
  prefers, just Nuxt's own convention rather than a hand-rolled `/api/` route.
- **robots.txt / rate limits:** `https://pokecop.com/robots.txt` — generic
  `User-agent: *` → `Allow: /` (no crawl-delay, no path disallowed for this route).
  Only Googlebot-Image, and a list of AI-training crawlers (GPTBot, ClaudeBot,
  anthropic-ai, CCBot, Google-Extended, Bytespider), are restricted — irrelevant to us.
  Site sits behind Cloudflare; the payload endpoint answered `cf-cache-status: HIT`
  on a plain `curl` with a normal desktop User-Agent (no challenge, no 403). Polling
  this exact URL every 5 minutes hits Cloudflare's edge cache, not pokecop's origin,
  so it is about as cheap a target as exists.
- **Games covered & how distinguished:** The `/liens/30-anniversaire` page is 100%
  Pokémon (the JSON's own `series.game` field says `"Pokemon"`). Set `game_hint =
  Game.POKEMON` on the scraper class — no per-item game detection needed since this
  page is scoped to one set. (Other `/liens/<slug>` pages on the same site are also all
  Pokémon — see "Sibling pages" below; no One Piece content was found anywhere on
  pokecop.com.)

## What this scraper is for (read this before the field mapping)

This is **not** a retailer catalogue. `pokecop.com` is a French Pokémon aggregator: for
each named product in a set (here, the "30e Anniversaire" / 30th-anniversary set) it
lists 1-2 **affiliate links out to real retailers** (Cardmarket, Amazon), each tagged
with its own `availability` state. Per the task, this scraper must **only** surface the
subset of those links that are:
1. supplier name `"Amazon"`, **and**
2. supplier `availability` value `"invitation"` — Amazon's invite-only "request an
   invitation" purchase flow (used for high-demand launches before Amazon opens direct
   checkout to everyone).

Every other link (Cardmarket entirely; plain/open Amazon links) must be ignored, per
the task. This is the one legitimate case of a plugin filtering by more than
`filters.is_target` — it's not re-deciding what counts as a *target product*, it's
excluding a link *class* the core has no concept of (a site plugin here yields one
`Product` per **link**, not per physical item), the same shape as
`sites/japondemande.py` dropping single cards.

## Pagination

None. One JSON document contains the whole set's item list (26 items for
"30e Anniversaire") in a single response — no `?page=` param, no cursor, nothing to
paginate. Stop condition: there is none needed; the payload is complete in one fetch.

## Request budget

- **Listings to fetch per run:** 1 — `GET https://pokecop.com/liens/30-anniversaire/_payload.json`.
- **Max page size used:** N/A — the endpoint isn't paginated; it returns the full
  26-item set in one response (54 KB).
- **Estimated requests per run:** **1.** This is as lean as the framework gets — no
  discovery request, no build-id lookup needed (verified identical response with the
  query param stripped), no pagination, and the response is served from Cloudflare's
  cache rather than pokecop's origin.
- **Redundant listings dropped:** The sibling `/liens/<slug>` pages (see below) were
  deliberately **not** added — the task scopes this scraper to `30-anniversaire` only.
  Nothing on that one page is duplicated by fetching it once (single JSON blob, no
  overlapping paginated copies to dedupe).
- **Dedup note:** N/A — no dynamically-discovered URLs here; the one fetch URL is a
  fixed constant. Within the payload, do not accidentally double-count: some items
  carry **more than one** Amazon supplier is never observed, but always iterate
  `item["suppliers"]` and filter, rather than assuming one Amazon entry position.

## Decoding the payload (devalue format) — do this before anything else

Nuxt's `_payload.json` is **not** plain nested JSON. It's a flat JSON *array* where
every value (object, list, string, number — even `null`) is hoisted into its own array
slot and referenced elsewhere **by integer index**. This is the "devalue" wire format
Nuxt uses for SSR payloads (handles shared references/cycles that plain JSON can't).
Concretely, verified against `fixtures/pokecop.json`:

```json
[{"data":1,"prerenderedAt":902}, ["ShallowReactive",2], {"invitations":3,"series:30-anniversaire":810}, ...]
```

- `data[0]` is the root object. Its field values (`1`, `902`) are **indices**, not
  literal values — resolve them by looking up `data[1]`, `data[902]`, recursively.
- `data[1] = ["ShallowReactive", 2]` — a Vue reactivity wrapper; unwrap by resolving
  its second element (index `2`) instead.
- Plain dict values and plain list elements are **always** indices to resolve, except
  the string literal that tags a wrapper (`"ShallowReactive"` above).
- Leaf values (strings, numbers, `null`, booleans) are stored at their own array slot
  and returned as-is once you land on them (no further resolution).
- The **only** wrapper tag observed in this payload is `ShallowReactive` (checked by
  scanning every array-valued slot in `fixtures/pokecop.json` for a string-tagged
  list). A generic resolver should still treat `Reactive`/`Ref`/`ShallowRef` the same
  way (unwrap to their single referenced index) in case a future payload uses them,
  but nothing here requires handling `Set`/`Map`/`Date` — none appear.

Minimal resolver (verified working against the fixture — see "Field mapping" below for
the exact output it produces):

```python
_UNWRAP_TAGS = {"ShallowReactive", "Reactive", "Ref", "ShallowRef"}

def _resolve_devalue(data: list):
    def resolve(idx):
        return resolve_val(data[idx])
    def resolve_val(v):
        if isinstance(v, dict):
            return {k: resolve(val) for k, val in v.items()}
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _UNWRAP_TAGS:
                return resolve(v[1])
            return [resolve(x) for x in v]
        return v
    return resolve(0)
```

After resolving, the shape is:

```
root["data"]["series:30-anniversaire"] = {
  "slug": "30-anniversaire", "setCode": "30TH", "name": "30e Anniversaire",
  "game": "Pokemon", "releaseDate": "2026-09-16T00:00:00.000Z",
  "items": [
    {
      "name": "...", "image": "https://images.pokecop.com/...", "description": "...",
      "price": 55.99, "priceMax": 59.99 | null, "ean": "...",
      "suppliers": [
        {"name": "Cardmarket", "availability": "link"|"upcoming", "url": "..."},
        {"name": "Amazon", "availability": "invitation"|"link", "url": "..."}
      ]
    },
    ...
  ]
}
```

(`root["data"]["invitations"]` is a *different*, unrelated key in the same payload —
a cross-set "games → series → items" index used elsewhere on the site. Ignore it; the
per-page data you want is under the `"series:<slug>"` key, i.e.
`"series:30-anniversaire"` for this URL.)

## Product container

Not a CSS selector (no HTML parsing) — the container is
`root["data"]["series:30-anniversaire"]["items"]`, a plain Python list of 26 dicts once
the payload is decoded. Within each item, iterate `item["suppliers"]` (list of 1-2
dicts) and yield a `Product` **only** for entries matching `name == "Amazon"` and
`availability == "invitation"`.

Verified against `fixtures/pokecop.json`: **26 items total**, **21 Amazon supplier
entries** (5 items have no Amazon supplier at all — Cardmarket-only), of which **20
have `availability == "invitation"`** and **1 has `availability == "link"`** (a plain,
already-purchasable Amazon link for "Bundle 6 boosters" — correctly excluded by the
filter). **20 products should be yielded** from this fixture.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | ASIN from the Amazon URL: `re.search(r"/dp/([A-Z0-9]{10})", url).group(1)` | `"B0H8SVJL9F"` | Stable, unique per fixture (no collisions across the 20 entries); ASIN is Amazon's own permanent product id. |
| name          | `item["name"]` | `"Coffret Dresseur d'Élite 30 ans (ETB)"` | The generic product name, not Amazon's own listing title (pokecop doesn't expose Amazon's title). |
| url           | `supplier["url"]` (already absolute, an `amazon.fr` affiliate link) | `"https://www.amazon.fr/dp/B0H8SVJL9F?&linkCode=ll2&tag=pcop-21&linkId=...&ref_=as_li_ss_tl"` | No `self.absolute()` needed — always absolute. Keep the full URL including the affiliate tag (`tag=pcop-21`) as-is; do not strip query params, they are the owner's affiliate revenue. |
| price         | `str(item["price"])` formatted, e.g. `f"{item['price']:.2f} €"` | `"55.99 €"` | This is pokecop's own **reference/RRP price** (labelled "Prix recommandé" in the rendered page), *not* a live Amazon price — Amazon doesn't show a price on an invitation-only listing. Treat it as context only. `None` if `item["price"]` is `null` (not observed in this fixture, but the field is nullable per its `priceMax` sibling being nullable). |
| release       | `series["releaseDate"]` (ISO 8601, shared by every item in the set) | `"2026-09-16T00:00:00.000Z"` | Rendered on-site as `"16 septembre 2026"`; pass through the ISO string or reformat, either is fine since nothing parses it downstream except display. |
| availability  | derived — see "Availability mapping" below | `Availability.PREORDER` | **Read the mapping section before implementing — this is the one non-obvious call in this spec.** |
| image_url     | `item["image"]` | `"https://images.pokecop.com/pokecop-blog/895551-36d7525a.png"` | Already absolute (different host, `images.pokecop.com`). |
| category      | not present per-item; suggest a constant/derived string | `"Pokémon 30e Anniversaire"` | Build from `series["name"]` (`"30e Anniversaire"`); `game_hint` already handles game routing so this is just embed context, not load-bearing for filtering. |

## Availability mapping

This site has exactly one supplier-state we ever look at (`Amazon` /
`"invitation"`, by the filter itself), so there is no multi-state ladder to map the
way a normal retailer's stock wording maps to the enum. The one real decision is
**which single `Availability` value to assign to every yielded product**, and it has a
load-bearing consequence — read carefully:

- Amazon's own semantics: `"invitation"` means "request an invitation; you **cannot**
  add to cart or check out yet" — literally not orderable. `"link"` (seen once, on
  "Bundle 6 boosters") means the invitation period is over and Amazon now sells it
  through an ordinary, directly-purchasable link.
- Taken at face value, the framework's own guidance (`ADDING_A_SITE.md`'s warning
  quoted in this project's playbook) would map `"invitation"` → `Availability.COMING_SOON`
  ("announced, not yet actually orderable" — no add-to-cart, matches the
  `available:false`-style case the warning describes almost exactly).
- **But `config.NOTIFY_ONLY_ORDERABLE = True` (the project default) drops every event
  whose product is `COMING_SOON` or `OUT_OF_STOCK`, for every channel, before any
  notifier runs** (`models.is_unorderable`, applied in `runner.py`). If these products
  are marked `COMING_SOON`, the `NEW` event that fires the moment a fresh invitation
  link appears — the entire reason this dedicated channel was requested — would be
  **silently suppressed**, every time, forever. It would only ever fire once the
  product later became "actually orderable" — which under this scraper's filter never
  happens, because the moment an item's Amazon link flips from `"invitation"` to
  `"link"` it stops matching the filter and simply disappears from the feed (no event
  either way).
- **Recommendation: map `"invitation"` → `Availability.PREORDER`, not `COMING_SOON`.**
  Justification: for *this specific channel's purpose*, "an Amazon invitation link
  exists" **is** the actionable state — requesting the invitation is the action the
  owner wants to be alerted to take, immediately, the same way "pre-order is open" is
  actionable even though the item hasn't shipped. Marking it `PREORDER` is what makes
  `NEW` (and later `PRICE_CHANGED`) actually reach Discord under the project's default
  gating. This is a deliberate, informed stretch of the enum's normal meaning for one
  narrow site whose "product" is a link-state, not a stock level — flag it as such in
  code review rather than silently deviating.
- If the owner instead wants strict semantic correctness (`COMING_SOON`) they would
  also need to either set `config.NOTIFY_ONLY_ORDERABLE = False` (affects every site,
  not just this one) or add a per-site bypass of the orderability gate in `runner.py`
  — both are actual product decisions outside a plain site-plugin change, so this spec
  flags the tradeoff rather than picking silently.

**Orderability signal:** the `supplier.availability` string itself — `"invitation"` is
the only value this scraper ever sees (by construction of the filter); there is no
stock boolean, cart button, or badge to read beyond that string.

## Implementation notes / gotchas

- **Devalue decoding is the whole trick here — see the section above.** Do not attempt
  to regex the raw payload; resolve it properly first, then work with plain dicts/lists.
- **Discord routing needs an explicit decision, not just a scraper change.** The task
  asks for alerts to go to "a NEW dedicated Discord channel (separate from the per-game
  channels)". Today `cli.py` routes every product by `game` (Pokémon → its webhook, One
  Piece → its webhook). Since this scraper sets `game_hint = Game.POKEMON`, its products
  would, unmodified, also land in the normal Pokémon channel. Confirm with the owner
  whether pokecop alerts should go **only** to the new channel or **also** ride along
  in the standard Pokémon channel — and wire the new webhook (e.g.
  `DISCORD_WEBHOOK_POKECOP_INVITATIONS` in `.env`) plus the routing rule in `cli.py`
  accordingly. This is a `cli.py`/config change, not something this scraper file alone
  can decide.
- **One `Product` per link, not per physical item.** An item with both a Cardmarket and
  an Amazon-invitation link yields exactly one product (the Amazon one); an item with
  no Amazon-invitation link yields none. Do not yield a product per `item` and then
  try to cram both suppliers into one row — the id (ASIN) only exists on the Amazon
  side anyway.
- **Amazon link URLs already carry the affiliate tag and tracking params
  (`linkCode`, `tag=pcop-21`, `linkId`, `ref_`).** Keep them verbatim — this is the
  owner's affiliate revenue, not cruft to strip.
- **`price`/`priceMax` are pokecop's own reference price, not Amazon's.** Don't present
  it as "the Amazon price" in the alert copy — Amazon shows no price at all on an
  invite-only listing.
- **No pagination, no auth, no anti-bot friction observed.** Cloudflare-fronted but
  answered a plain `curl` with a normal desktop UA with `HTTP 200` and `cf-cache-status:
  HIT`; no challenge page, no 403. Nothing here suggests `impersonate` or
  `throttle_group` are needed.
- **Sibling pages exist and also carry Amazon invitations, but are out of scope for
  this scraper** (task explicitly targets only `/liens/30-anniversaire`). Confirmed via
  `https://pokecop.com/liens` (index page) linking to `/liens/heros-transcendants`,
  `/liens/me01` through `/liens/me06`, `/liens/pokebox`, `/liens/premiers-partenaires` —
  all Pokémon sets. Spot-checked `/liens/me06/_payload.json`: it also contains at least
  one `"invitation"`-tagged Amazon supplier. If the owner later wants full coverage of
  Amazon invitations across all Pokémon sets pokecop tracks, this is a natural
  follow-up (same 1-request-per-page pattern, one extra request per additional slug) —
  but it is a separate, explicit ask, not implied by "scrape the 30th-anniversary page".

## Suggested skeleton

```python
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})")
_UNWRAP_TAGS = {"ShallowReactive", "Reactive", "Ref", "ShallowRef"}


def _resolve_devalue(data: list):
    def resolve(idx):
        return resolve_val(data[idx])

    def resolve_val(v):
        if isinstance(v, dict):
            return {k: resolve(val) for k, val in v.items()}
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _UNWRAP_TAGS:
                return resolve(v[1])
            return [resolve(x) for x in v]
        return v

    return resolve(0)


@register
class Pokecop(BaseScraper):
    name = "pokecop"
    base_url = "https://pokecop.com"
    game_hint = Game.POKEMON

    _PAYLOAD_URL = "https://pokecop.com/liens/30-anniversaire/_payload.json"

    def fetch(self) -> Iterable[Product]:
        data = self.get_json(self._PAYLOAD_URL)
        root = _resolve_devalue(data)
        series = root["data"]["series:30-anniversaire"]
        release = series.get("releaseDate")
        category = f"Pokémon {series.get('name', '')}".strip()

        for item in series.get("items", []):
            for supplier in item.get("suppliers", []):
                if supplier.get("name") != "Amazon":
                    continue
                if supplier.get("availability") != "invitation":
                    continue
                url = supplier.get("url") or ""
                m = ASIN_RE.search(url)
                if not m:
                    continue  # no derivable stable id -> skip, per project convention
                price = item.get("price")
                yield Product(
                    id=m.group(1),
                    name=item.get("name", ""),
                    url=url,
                    category=category,
                    price=f"{price:.2f} €" if price is not None else None,
                    release=release,
                    availability=Availability.PREORDER,  # see spec's Availability mapping section
                    image_url=item.get("image"),
                )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "pokecop" to `SITES` in `config.py`
- [ ] Write `sites/pokecop.py` per field mapping above (devalue resolver + Amazon/
      invitation filter)
- [ ] Add `tests/test_pokecop.py` asserting parse of `fixtures/pokecop.json` — expect
      **20** products, all with a 10-char uppercase-alnum `id` (ASIN), all
      `Availability.PREORDER`, and none from the one Amazon `"link"`-state entry
      ("Bundle 6 boosters") or from any Cardmarket-only item
- [ ] Verify: `.venv/bin/python run.py --site pokecop --dry-run`
- [ ] **Resolve the Availability mapping open question with the owner before shipping**
      (`PREORDER` vs `COMING_SOON` — see that section; this is not a stylistic choice,
      it decides whether alerts fire at all under `NOTIFY_ONLY_ORDERABLE`)
- [ ] **Resolve the Discord routing open question with the owner** (new channel only,
      or new channel *and* the standard Pokémon channel) and wire the webhook +
      `cli.py` routing accordingly
- [ ] Confirm the per-run request count matches the Request budget: **1** request per
      run, no pagination, no discovery fetch

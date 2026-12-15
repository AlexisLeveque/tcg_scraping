# The price-insight website (`web/`)

The scraper fleet alerts; this reads back. One FastAPI app over `state/history.db`,
**read-only**, meant to be opened from a phone while deciding whether 209 € is a
good price for a display. It runs in **one** place: on the box, beside cron, over
the live database, with the review screens — and it is reachable from the public
internet through a Tailscale Funnel, see *Hosting it on the public internet*
below. It ran on fly.io too until 2026-09-01, over a mirror rebuilt nightly and
without the review screens; that host is gone and nothing here is a mirror any
more.

```bash
.venv/bin/python -m web                 # 0.0.0.0:8321
.venv/bin/python -m web --host 127.0.0.1 --port 9000
```

Access is a **Discord guild membership check** — see *Who gets in* below. Left
unconfigured (no `WEB_DISCORD_CLIENT_ID`) the site is open, which is the LAN
arrangement it was built as. The box now sets `WEB_REQUIRE_AUTH=1`, which turns
a missing secret into a refusal to start rather than an open site — and which,
now that the box *is* the public host, is the single thing standing between a
mistyped `.env` and a published price database.

## What is on it

| Route | What it answers |
|---|---|
| `GET /` | "What is tracked, and what does it cost?" — one card per canonical product (photo and name first, figures under them), filterable and sortable, 100/page. Since 2026-11-26 the form offers search, game, set, language, a price range and the sort; `type`, `site` and `dispo` are **URL-only** — still honoured, shown as removable chips while set, carried through filter changes, but no longer offered as dropdowns (the board is read to find one product). |
| `GET /?non_classes=1` | The same board for listings that belong to no group yet — **two thirds of the catalogue** (7,735 of 11,244 rows on 2026-08-22). Without this toggle most of what the fleet knows would be invisible until Phase 5's review queue exists. Its dropdowns are built from *its own* population, not from `canonical_products`: `coffret`, `single`, `accessory` and `other` are the very types that keep a listing ungrouped, so the groups' vocabulary would leave 4,381 of those 7,735 rows (57%) unreachable by any click. (Since 2026-11-26 the `type` filter is URL-only here too, by the owner's choice — `/?non_classes=1&type=coffret` is the way to that 57%; the per-board vocabulary still backs `queries.filter_options`.) |
| `GET /p/{id}` | One canonical product: every shop's current price, the lowest ever recorded, **each shop's own record low**, a step-line price chart, and a sparkline of the cheapest orderable price across all shops. |
| `GET /api/p/{id}/historique.json` | That chart's payload, plus the `minimum` series the sparkline draws. |
| `GET /produit/{id}` | One raw listing, with its full observation history. Works for anything in `products`, grouped or not. |
| `GET /boutiques` | The shop scorecard: for every product at least two shops currently price, how each shop's price sits against the middle of the market. Sortable. |
| `GET|POST /admin/sets` | The set-registry editor — add a set, a code alias or a name to `data/sets.json`, and re-derive the catalogue. Behind `admin_guard` like the rest of `/admin`. |
| `GET /admin/lignes` | The line-discovery board: wording that recurs across shops and that no registry explains, ranked by how many shops use it. The only screen that *proposes* work. |
| `GET /admin/lignes/{token}/annonces` | Every listing behind one candidate — the "is this really one product?" view. |
| `POST /admin/lignes/creer` | Seed a candidate into `data/products.json` as a product line. |
| `POST /admin/lignes/ignorer`, `GET /admin/lignes/ignorees`, `POST /admin/lignes/restaurer` | Rule a candidate out, list what has been ruled out, and put one back. |
| `GET /connexion`, `GET /connexion/discord`, `GET\|POST /deconnexion` | The Discord login, its OAuth callback, and the logout. The only pages reachable without a session. Logging out is the **POST**; the GET only shows the button. |
| `GET /sante` | Liveness for the platform's health check. Also open, deliberately. |

## Who gets in (Discord)

The audience is the people already in the owner's Discord server, so that server
**is** the user list: there is no user table, no password, and no invite list to
keep in step with anything. A reader completes an OAuth2 code flow with the
`identify guilds` scopes and is let in only if `WEB_DISCORD_GUILD_ID` is among
the guilds Discord says they belong to. Nothing is stored server-side — the
signed session cookie carries their Discord id and their handle, and that is the
entire record.

All of it is `web/auth.py`, which is what the seam was for: the routes, the
templates and the queries are untouched by this.

| Setting (`.env`) | What it is |
|---|---|
| `WEB_DISCORD_CLIENT_ID` / `WEB_DISCORD_CLIENT_SECRET` | The Discord *application* (OAuth2 tab). Not the bot token the status channel uses — different credential, different app tab. |
| `WEB_DISCORD_GUILD_ID` | The server whose members are allowed in. Defaults to the owner's; an empty value falls back to that default rather than to "any server". |
| `WEB_SESSION_SECRET` | Signs the session cookie. `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `WEB_BASE_URL` | The public origin, no trailing slash. The redirect URI is built from it, and `https://` is what marks the cookie `Secure`. **Required** when `WEB_REQUIRE_AUTH` is on. |
| `WEB_SESSION_MAX_AGE_HOURS` | Default 168 (a week). Also the window in which a removed member loses access. |
| `WEB_REQUIRE_AUTH` | `1` ⇒ a missing client id, secret, session key **or base URL** is a startup failure instead of an open (or insecurely-cookied) site. |
| `WEB_ADMIN_DISCORD_IDS` | Comma-separated Discord ids allowed to **write**. Empty ⇒ every member may, which is the LAN arrangement — and a startup failure when `WEB_REQUIRE_AUTH=1` and the review screens are mounted. |

One-off setup: <https://discord.com/developers/applications> → your application →
**OAuth2** → copy the Client ID, reset the Client Secret, and register the
redirect `<WEB_BASE_URL>/connexion/discord`. No bot, no intents, no new server
invite: `identify guilds` reads nothing else, and the consent screen says so.

Six things about this that are decisions rather than details:

- **Reading and writing are two different questions, and there are two rungs.**
  Guild membership answers the first: everyone in the server may read the price
  history, which is what the server is for. It is not an answer to the second —
  the review screens rewrite curation `state/history.db` holds the only copy of,
  and soon a record of what was bought and for how much. So writing takes
  `WEB_ADMIN_DISCORD_IDS`, an allowlist checked in `auth.admin_guard`: a member
  who is not on it reads the site normally and gets **403** on `/admin` (403, not
  404 — the screens exist here; the 404 is reserved for a host where the router
  is genuinely not mounted, and telling the two apart is how you know which knob
  is wrong). That 403 is the site's own page — `interdit.html`, through the
  app-wide `HTTPException` handler in `web/app.py`, which keeps the JSON body
  only under `/api/`; a bookmark to `/admin/verifier` is how a reader actually
  meets this refusal, and FastAPI's default `{"detail": …}` on a phone is the
  same complaint that put `_bad_request` there. The navigation does not offer
  links that would 403, which is why `admin_actif` is a function of the request
  rather than a boolean global — and why `can_write` asks `_authorise_write` for
  its *quiet* form: it runs on every render, so logging the refusal from the
  shared core made "écriture refusée" mean "somebody loaded a page".
  Setting the allowlist while Discord sign-in is **not** configured logs a
  warning and nothing else: there is no id to compare against, so it is inert,
  and the symptom would otherwise be silence.
  Keyed on the Discord **id**, never the handle: a handle is whatever its owner
  last chose, and an allowlist a rename can join is not one. Empty ⇒ every
  member may write, unchanged, so the box on the LAN and `python -m web` behave
  exactly as before — but empty **with** `WEB_REQUIRE_AUTH=1` and the screens
  mounted is a refusal to start, the same shape as a missing session secret and
  for the same reason: that state looks exactly like it working.

- **It gates everything and it fails closed.** One HTTP middleware refuses every
  request whose path is not in `auth.OPEN_PATHS` (login, callback, logout,
  health) — so `/`, `/api/`, `/static` and `/admin` alike, *and a path with no
  route at all*, which is the point: a route added next month is protected
  because it is on this app, not because someone remembered to decorate it.
  `tests/test_web_auth.py::test_chemin_inconnu_est_aussi_garde` is that
  invariant. This is the opposite shape from the middleware `web/auth.py`'s first
  version argued against — one that *adds* protection by matching `/admin` stops
  matching when a route moves; one that *removes* it for four named paths cannot.
- **`/static` is gated too**, which is why `connexion.html` does not extend
  `base.html` and carries its own CSS inline. A login page whose stylesheet 302s
  to itself renders unstyled and puts a spurious redirect in every log line.
- **The refusal has three dialects**, for the same reason the 404 and the 503 do:
  a browser navigation gets a 303 to `/connexion?suivant=<where it was going>`,
  an HTMX fragment gets a 401 with `HX-Redirect` (swapping a login page into a
  table cell renders a form the reader cannot use), and `/api/` gets JSON.
- **Membership is re-checked by expiry, not by polling.** A session lasts
  `WEB_SESSION_MAX_AGE_HOURS` and then the reader goes through Discord again, so
  someone removed from the server loses access within that window. Asking Discord
  on every request would put a third-party API in the path of every page load —
  a worse failure mode than a bounded staleness. The age is enforced in
  `current_user` against the stored issue time, *not* left to the cookie's
  `max-age`: the cookie is whatever the client chooses to send back.
- **`?suivant=` is normalised in one place** (`auth.safe_next`), on the way in
  *and* on the way out into the login form's hidden field. `//evil.example` is
  not a relative path, and a login page that will redirect anywhere is a phishing
  page with this site's domain on it. A refused **POST** does not carry its own
  path as `suivant` — the admin forms work with JavaScript off, so an expired
  session mid-correction would otherwise land the curator on a `GET` of a
  POST-only route (a bare 405, on top of the correction already lost); the
  referring page is used instead, and `safe_next` still has the last word.
- **Logging out is a POST.** As a GET it was the one state change on this app a
  cross-site request could reach — a link prefetcher, a prerender hint or
  someone else's `<img src=".../deconnexion">` would silently log the reader out.
  `SameSite=lax` withholds the cookie from a cross-site POST entirely, so the
  method is the whole protection and no token is needed. The header's link is a
  one-button form, and `GET /deconnexion` shows that button rather than pressing
  it.

Behind a proxy, set `WEB_BASE_URL`: the app itself only ever sees plain `http`
there, so a redirect URI derived from the request would be an `http://` one
Discord refuses. With it unset the fallback reads `X-Forwarded-Proto` /
`X-Forwarded-Host` rather than the socket, for the same reason. `WEB_BASE_URL`
starting with `https://` is also what marks the session cookie `Secure` — a
plain-http box must not set that flag, or the cookie is never sent back and the
login silently does nothing.

Filters: game, set, type, langue, boutique, dispo, price band, free text.
Sorts: nom, prix mini actuel, plus bas historique, dernière vue.
HTMX swaps only the table; the same handler renders the whole page for a plain
navigation, so a browser with JavaScript off sees exactly the same data. The
fragment does **not** rebuild the filter dropdowns — `_liste.html` never reads
them, and the five `SELECT DISTINCT` sweeps behind them cost 28.7 ms of a 63 ms
request that the search box fires on every pause in typing.

**The board toggle carries the filters over.** `set`, `type` and `langue` are
dropped — the two boards' vocabularies are disjoint by construction, so keeping
them would land the reader on an empty board — but `q`, `game`, `boutique`,
`dispo` and the price band travel, because they are the question that was
actually being asked. The link sits in the filter form, outside the swapped
region, so the HTMX fragment re-sends it out-of-band after every filter change.

**`/api/` answers JSON even when it says no.** A 404 there is
`{"erreur": "introuvable"}` and a 503 is
`{"erreur": "base de données indisponible", …}`, whatever shape the mistake had
— `/api/p/abc/…` used to return the site's HTML 404 page while `/api/p/0/…`
returned JSON, so whether a consumer's `.json()` parsed depended on which kind
of wrong the id was.

**The search matches the shops' own titles, not only the stored group name.** A
group's `display_name` is derived from its key ("Pokémon ME05 display [FR]"), so
matching it alone answered *nothing* for `?q=nuit` while "Nuit noire" was printed
as the set subtitle on 92 of the 100 rows of page 1. It is a group-level filter
implemented as a set of matching ids (the `qmatch` CTE), deliberately **not** a
member-level one: a search must not change which listings the price columns are
computed over, or searching "nuit" would silently reprice the group to whichever
shop's title happens to contain the word.

`site` and `dispo` are the two **member** filters, and they narrow *both* price
columns — "prix mini" and "plus bas" always describe the same set of listings.
`?site=ultrajeux` on the ME05 display board reads 219,90 € / 219,90 €, not
219,90 € / 195,90 € (which was shop-tcg's price; ultrajeux has never been below
219,90 €).

## Four things the numbers mean

**Prices are compared in `price_eur`, always.** Sorting, the price band, "prix mini"
and "plus bas" are all computed on it. A CHF or USD shop shows its own figure next
to the conversion — `180.00 CHF ≈ 190,80 €` — and the conversion is the ECB rate of
the day the observation was recorded, never today's. (The Discord alert thresholds
keep their own per-currency behaviour; that is alert policy, not website math.)

**"Prix mini" is the cheapest thing you can actually buy.** Minimum `price_eur` over
the group's members whose *latest* observation is `preorder` or `in_stock`. An
unbuyable listing keeps its last price in the record, and letting it win the group
would answer with a price nobody can pay. Measured on `/p/51` (Pokémon ME05
display FR, 28 listings across 27 shops, 2026-08-22):

| | value | shop |
|---|---|---|
| prix mini | **199,00 €** | gamesavenue, `in_stock` |
| naive `MIN(price_eur)` over the latest rows | 195,90 € | shop-tcg, `coming_soon` — announced, not open |
| plus bas | 195,90 € | shop-tcg |

A group where nothing is orderable shows "—" and sorts last; 356 of the 754 live
groups have at least one orderable member.

**"Plus bas" is a different question** — the lowest `price_eur` ever recorded for any
member, whatever the availability was at the time. That is what tells you whether
today's price is a good one.

**Today it is very nearly the same answer**, and that is worth knowing before
trusting it: the recorder landed recently, so of 11,291 observations, 10,644 were
written on 2026-08-21 (the first full-catalogue pass) and only **38 of 11,244
products have more than one observation at all**. The whole record is 258 rows
from the 2026-07-20 backfill, 382 from 08-20, and everything else from 08-21
onwards. "Plus bas" therefore ≈ "the current price" for almost every group right
now, and the price *history* — the chart, the record low, the whole point of
Phase 4 — only becomes meaningful as change-points accumulate over the coming
weeks. Nothing in the code needs to change for that; it just has not happened
yet.

**"Plus bas par boutique" is the question a reader acts on.** The group-wide
record low answers "has *anyone* ever sold this cheaper"; the per-shop table
answers "has **this** shop?", beside what that shop is asking today. One shop's
195 € over its own 180 € of three weeks ago is a reason to wait; the same 195 €
over another shop's long-gone 180 € is not. Per **shop** and not per listing — a
shop that lists the same display twice has one record — and over every
observation whatever the availability then, like the group-wide figure.

**The cross-shop minimum is a replay, not a fourth query.** `/p/{id}`'s sparkline
is built in Python from the same rows the chart already fetches
(`insights.cross_site_minimum`): walk the observations in time order, hold each
listing's last known state, and emit a point whenever the cheapest *orderable*
price across all of them changes. `null` where no member was buyable, so the line
breaks rather than drawing a price across the hole. A listing is **not** dropped
when it goes quiet — same rule as the members table, which shows a stale price
and badges it. Note the line starts at the group's first observation, so on a
freshly-backfilled group the opening plunge is the fleet *discovering* the other
shops, not a price falling; the page says so.

**Observations are change-points, not samples.** `scraper/history.py` writes a row
only when the price or availability actually moves, so "the current price" is the
latest observation and may be days old. That is not a gap. The badge that says a
listing may be out of date keys on **`products.last_seen_at`** (> 48h), which is
refreshed every run the shop actually served the listing. The 48h threshold, not
something shorter: `philibert` runs weekdays 08–18h only and would otherwise be
badged stale every weekend.

## The shop scorecard (`GET /boutiques`)

One row per shop, over the products that can be compared at all. Everything is
computed **in SQL, per request** (`web/queries.py::scorecard_rows`), from one
`comparable` CTE that defines the population once:

* the listing belongs to a **canonical group** (tombstone chain followed, so a
  merge creates a comparison rather than destroying one);
* its latest observation is **orderable** and carries a `price_eur > 0`;
* the fleet has been served it within **48 h** — the same
  `insights.COMPARABLE_WINDOW` that is `app.STALE_AFTER`, so a listing badged
  "périmée" on `/p/{id}` is exactly one that no longer scores its shop here;
* a shop counts **once per product**, at its cheapest listing;
* and the product has **at least two such shops**, or there is no median to
  deviate from and nobody to be cheaper than.

The three columns: the **median of that shop's per-product deviations from the
product's median price** (a median of deviations, not a deviation of medians — a
shop that only stocks cheap sets must not read as cheap); the **share of those
products where it is the cheapest** (ties count for every shop holding them); and
the **coverage**, i.e. the sample. Plus a per-game split, computed *within* each
game rather than sliced out of the overall number.

**The real N is small, and the page says so.** On the live database (2026-08-22,
11,256 listings / 754 canonical rows): **178 comparable products**, 737
shop-product comparisons, **44 shops**. That is 178 of 732 populated groups — the
rest are single-shop, out of stock, unpriced or stale. The page prints all three
figures above the table, because a median deviation is a statement about
*that* slice and a table without them reads as a statement about the fleet.

**Small samples are separated, not ranked.** A shop needs
`insights.MIN_SAMPLE = 10` comparable products to enter the ranked table.
Everything below it is rendered underneath, alphabetically, and no sort can
interleave the two lists — they are two lists. The live tail is what the rule is
for: `lemaitredejeux` is "the cheapest shop" on **1 of 1** products and
`vcollect` on 3 of 4, i.e. 100% and 75%, against `destocktcg`'s 45% over 40.
Sorting those together puts the two shops nobody should shop at on top. Ten was
chosen against the live distribution: it keeps the 20 shops carrying 649 of the
737 comparisons (88%) and sets aside 24 carrying 88.

A threshold rather than a Wilson bound or a shrunk estimator, deliberately: this
page is read on a phone, and "pas assez de données" is a sentence a reader can
act on where a re-ordered confidence interval is not. The count is printed beside
every share ("9 sur 13"), so the sample is never only in one column.

What the numbers still cannot see: a **bad grouping** corrupts one product and
therefore one cell in several shops' medians. The median protects against
isolated cases, not against a systematic error, which is why the page links to
`/admin/fusion`.

## Merged products and the tombstone chain

A merge (`history.merge`) does not delete the folded-away group — it tombstones it
via `merged_into`, so ids stay resolvable and merges stay reversible. Every read
here follows that chain:

* **`GET /p/{merged-away-id}` redirects (HTTP 302) to the keeper.** Not a 301: a
  merge is undone by clearing `merged_into` and the members' locks, and a browser
  that cached a permanent redirect would outlive the undo.
* A listing that ends up pointing at a tombstone — the recorder threads run outside
  the merge's transaction, so a worker can land its `UPDATE canonical_id` just after
  a merge — still appears under the keeper, on the list and on the detail page.

## Product photographs

The fleet has always recorded one — `Product.image_url`, persisted into
`products.image_url` by `history.record_run` — and until 2026-08-30 nothing read
it. Live coverage is **10,647 of 11,666 listings (91%)**, and **772 of 809
canonical groups** have at least one member with a photo. The two sites at 0%
(`catscollectibles`, `givet`) are disabled or stale, not missing the code.

They appear on four surfaces: both boards on `/` (as card photos since
2026-11-26, asked for at `images.CARD_WIDTH` = 400 rather than 240 — a ~170 px
card on a 2× phone needs it; the page weights measured below were taken at
240 and have not been re-measured at 400), `/p/{id}` (one for the group,
plus each shop's own in the price table), and `/admin/verifier`. Three of those
needed no query change at all — `list_singletons`, `canonical_members` and
`review_queue` were already selecting `p.image_url`.

**They are hotlinked, and nothing is cached** — but the reason that decided it
has since expired, so it is worth being clear about what is left. It used to be
the fly.io deployment: that host served a **mirror baked into the Docker image**,
7 MB, replaced wholesale every night, which is exactly what let the machine
suspend at `min_machines_running = 0`; a thumbnail cache is a few hundred
megabytes that would have had to be baked in and rebuilt beside it. With that
host retired (2026-09-01) the remaining case is weaker: nothing is fetched, so
nothing can be stale or need invalidating, and no reader has asked for it. The
CDNs were checked for hotlink protection before this shipped rather than assumed:
a cross-origin `Referer` against Shopify and four different shop hosts answered
200 every time.

What *has* appeared meanwhile is a reason to reconsider: `ludiworld` answers a
**browser** 403 on the same URL curl gets a 200 for (17 of 33 tiles on one queue
page — see below), and a server-side cache is the only thing that would fix those
tiles. Not urgent, and not a decision taken here; it is simply no longer argued
away by the deployment.

Every `<img>` is written by one Jinja macro (`web/templates/_image.html`) so the
attributes cannot drift apart: `loading="lazy"`, `decoding="async"`,
`referrerpolicy="no-referrer"` (the reader's browser reaches out to 36 retailer
hosts to draw a board, and none of them needs to be told which page it was on),
and a CSS box with `object-fit: contain`. `contain` and never `cover`: a
display's box and a sealed booster are different shapes, and cropping them both
to a square is precisely how two products come to look alike, which is the one
thing these pictures exist to prevent. A listing with no photo — 9% of them —
renders an **empty frame** rather than an absent cell, because a row that loses
its first column takes the grid's alignment with it.

### The size problem, and the only rewrite that is provable

Shops serve **originals**. One Shopify photo in the live catalogue is 2.5 MB, and
one page of the grouped board is 100 tiles. Shopify's CDN takes a `width=`
parameter — the same photo is **92 KB at `width=240`** — and it covers 62% of
stored URLs (6,616 on `cdn.shopify.com`, plus 25 served through a shop's own
domain, where the only tell is the `/cdn/shop/` path).

WooCommerce is the second family and is **not** rewritten, though it looks like
it could be: WordPress publishes `-300x300` variants beside the original and one
was verified working (66 KB → 11 KB). It exists only where the theme registered
that size, under a name that varies, so the rewrite is a guess that 404s into a
broken tile on the shops that do not have it. Same line the price-increase policy
and the orderability gate draw: only the provable case. Everything else is
emitted verbatim and held in place by the CSS box and lazy loading.

`web.images.thumbnail` also returns `None` for anything not served over **https**
— the public site is https, so an http image is blocked as mixed content and
draws a broken tile, whereas `None` draws the honest empty frame. All 10,647
stored URLs are https today; the guard is for the site that adds one.

### Which of a group's photographs gets shown

A canonical product is the same physical thing at up to 55 shops (median 9), so
it has that many photographs. `web.images.pick` chooses on **weight, then
stability**:

1. Prefer a member whose host takes a width. This is not a nicety. Taking the
   earliest listing regardless put 25 of 98 groups on a resizable host and
   weighed **21.4 MB** a page, median 160 KB a tile; preferring the resizable
   member — available in **94 of those same 98 groups** — gives **7.7 MB, median
   15 KB**, and warm it is mostly ~50 KB WebP (Shopify content-negotiates WebP
   off the browser's `Accept`).
2. Then the lowest `products.id`, the earliest listing ever recorded for the
   group. Ranking on anything *live* — the cheapest shop, the freshest listing —
   would move the picture every time a price did.

Both halves are deterministic, so the photograph changes only when the group's
membership does. Choosing on grounds other than "which is the best picture" is
safe for a specific reason: grouping *asserts* these are one product, so any
member's photograph is a correct photograph of it. **And that asymmetry pays
for itself** — a tile that plainly does not match its neighbours is the visible
tell of a wrong group, which is the `coffret` / `case` identity failure this
project has so far only been able to infer from a price spread. On `/p/{id}` the
per-shop thumbnails make the same audit one glance long.

One artefact worth knowing before measuring any of this yourself: a Shopify
resize that is not yet in the CDN's cache is answered with the **original** while
the variant is generated, so a freshly-published URL reads as 2-4 MB once and
~50 KB thereafter. It is a warm-up, not a failed rewrite — and it is why an early
measurement here said 26 MB.

### A shop can refuse, and the page has to survive it

Hotlinking means the reader's browser asks the shop directly, and a shop may say
no in a way no query can predict. Measured on **ludiworld**: the same URL that
answers curl with `200 image/webp` answers a browser with **403 text/html**,
which Chrome then blocks as an opaque response (`ERR_BLOCKED_BY_ORB`). It was 17
of 33 tiles on one live page of `/admin/verifier`, and it is a bot rule on their
side, not a referrer problem — the block is identical with and without a
`Referer`, and identical for one image as for seventeen, so neither the
`no-referrer` policy nor the burst causes it. Others will simply have deleted the
photo.

So a refused tile draws the **same empty frame** a missing one does. That is one
capturing listener on `document` in `base.html`, not an `onerror` on every tag:
image errors do not bubble (hence the capture phase), there can be a hundred
tiles on a page, and a listener on the document also covers rows HTMX swaps in
later, which a per-page hook would not. Without JavaScript the browser's broken
icon is what it always was — this can only improve on it.

Worth knowing when a page looks empty of pictures: `/admin/verifier` sorts by
title, and ludiworld's listings (`(CN) 1 Booster …`) cluster on page 1, so the
first screen of the queue is mostly empty frames while `?site=poke_geek` is
mostly photographs. That is the shop, not the feature.

### Cost

`group_thumbnails` is a **second query**, not a column on the board's SQL: that
statement is wrapped twice (once as `SELECT COUNT(*) FROM (body)`, once with the
`LIMIT` outside), so a subquery in its SELECT list would run for every group the
filters match and then again for the count, to render 100. Asked separately, by
id, it is **7.5 ms** and the whole photo column costs the page **+11 ms** (121 →
132 ms measured on the box, with and without). It deliberately ignores the
board's filters: `?site=…` narrows which listings a group is *priced* from, and
if it narrowed the photograph too, one product would wear different pictures
depending on how the reader arrived at it.

## Performance, measured

On the cron box (Intel i5-4590, SSD), against a copy of the live database on
2026-08-22: 11,244 products, 11,291 observations, 754 canonical products, 55 sites.

| Request | Server time |
|---|---|
| `GET /` (754 groups, page 1 of 8) | ~102 ms |
| `GET /` again, with the photo column (809 groups, 2026-08-30) | ~132 ms (121 ms without) |
| `GET /?game=pokemon&type=display&langue=fr` | ~32 ms |
| `GET /?q=nuit` (11 groups, matched on member titles) | ~36 ms |
| `GET /?non_classes=1` (7,735 rows, page 1 of 78) | ~66 ms |
| `GET /p/51` (28 listings across 27 shops) | ~14 ms |
| `GET /api/p/51/historique.json` (28 series, 55 points) | ~3 ms |
| `GET /boutiques` (178 comparable groups, 44 shops) | ~66 ms |
| `GET /admin/sets` (108 sets) | ~13 ms |
| `GET /admin/lignes` (4,177 listings → 442 candidates) | ~400 ms |

`/boutiques` is three aggregates over the same CTE — 23 ms per shop, 23 ms per
shop-and-game, 14 ms for the scope — plus the render. Nothing is materialised: a
nightly rollup would be a second copy of the comparability rules that goes stale
the moment someone merges two groups, and 66 ms does not buy that.

`/admin/lignes` is the slowest page on the site and is the one place that is fine:
13 ms of SQL, ~165 ms windowing 4,177 titles into ~67,000 phrases, and the rest in
the re-vote that hands refused buckets' listings back — on a screen a human opens
when they sit down to curate, not one a search box fires on every keystroke. It is not materialised for a stronger version of `/boutiques`' reason: a
stored answer to "what is the registry still missing?" is stale the moment anyone
edits either registry, which is precisely what the reader of that page is about to
do. `/p/51`'s two
Phase 6 additions cost about a millisecond between them (`canonical_lowest_by_site`
0.4 ms; `cross_site_minimum` 0.1 ms over rows the page already had).

Two of those moved when the search and the dropdowns were fixed, and both are
paid for: `?q=` now also scans `products.name` (21 → 36 ms, and it returns
answers instead of zero), and the singleton board derives its own dropdown
vocabulary through the `effective()` SQL over 7,735 rows (37 → 66 ms, of which
~30 ms is the five `SELECT DISTINCT`). Both are well inside the "a phone on the
LAN" budget; revisit together with the indexing note below.

The unfiltered board is the slowest page because it aggregates every observation
twice — once for each member's latest price, once for the all-time low. Adding
`observations(product_id, price_eur)` and `products(canonical_id, id)` was measured
on a copy of the live database and bought **5%** (90 ms → 85 ms), which is not worth
a schema migration; the cost is the two temp B-tree GROUP BYs, not the lookups. A
narrow filter is already ~2× cheaper because the count query is skipped whenever the
first page comes back short. Revisit when `observations` passes a few hundred
thousand rows.

## The set-registry editor (`/admin/sets`)

The highest-leverage screen on the site, and the reason is arithmetic: **5,415 of
11,256 live listings carry no set code**, so they are ungrouped, uncomparable and
absent from every price board. Phase 5's review queue fixes those one row at a
time; one registry entry fixes them by the hundred. The screen adds a set, a code
alias, or a name, and lists what is already there.

Everything that touches the file is in `web/sets_editor.py` — no `json.dump` in a
route handler, the same rule the database writes follow.

**The file stays committable.** `data/sets.json` is git-tracked reference data,
edited here and committed by hand. So the serialiser is canonical and stable —
fixed key order, sets ordered by `(game, code)`, `indent=2`,
`ensure_ascii=False`, one trailing newline — and dumping the committed file
reproduces it **byte for byte** (asserted by
`tests/test_insights.py::test_the_serialiser_round_trips_the_committed_file`).
Adding one set is a 12-line, one-hunk diff with nothing removed; measured on a
copy of the real file. What is *not* sorted: the alias lists inside an entry keep
their order, because sorting them would rewrite entries nobody touched.

**The write is atomic** — temp file in the same directory, `fsync`, `os.replace`.
The fleet re-reads this file at the start of every 5-minute run, and a
half-written JSON there is a crashed run across all 55 sites. A failed write
leaves the old file *and* no debris.

**Validation is the classifier's own.** A code must survive
`classify._normalise_registry_code` unchanged (so `ME6` is refused, naming `ME06`
as the spelling that works — otherwise the index is keyed under something the
file does not say), and a name must pass `classify._alias_is_safe`, which is what
refuses `151`: `load_registry` silently drops an alias that short, so a form
accepting it would write a line that never fires. A code alias another set
already claims — including through its `regional_codes` — is refused, because an
alias naming two sets merges them (the `SV11` failure, mechanised as far as a
file can see it).

**"Reclassifier maintenant" runs in the background.** `history.reclassify` +
`history.remap` over the live catalogue take **1.7 s** (measured: 1.66 + 0.06),
which is not a thing to hold a browser on, and it grows with the catalogue. So it
runs on a daemon thread with its **own** read-write connection and reports back
on the page; a second click while one is in flight is refused, not queued (the
job is idempotent, so a queue of them has nothing to do). It does not collide
with cron either, and that is not new code: both functions already commit in
batches of 500 rows, each its own short `BEGIN IMMEDIATE`, so a scrape landing
mid-job waits milliseconds for one batch and never for the job.

A registry edit reaches rows already recorded **only** through that button (or
`python -m scraper.history --reclassify`, or bumping `CLASSIFIER_VERSION`):
`record_run` re-derives a listing only when its title moved. The page says so.

## The line-discovery board (`/admin/lignes`)

`/admin/sets` lets a human write down a set they already know. This screen answers
the question that comes *first* — **which line should I add next?** — and it is the
only screen on the site that proposes work rather than displaying it.

The population is the listings **no registry reaches**: `canonical_id IS NULL`, not
locked, no set code from either half, no line key from either half, and not a
`single` or an `accessory`. Live that is **4,170 listings**. Deliberately narrower
than the review queue, which also holds rows that are merely missing a language.

It looks for **wording that recurs across shops**. Live: **442 candidates at ≥3
shops, covering 2,640 of those listings**. The unit is *shops*, never listings: one
shop that lists a product four times — a pre-order page, a restock page, two
languages, all of which the catalogue does — says nothing about whether anybody
else calls it the same thing, and cross-shop agreement is the entire signal.

The top of the live board, all of them real products with no registry entry:

| shops | listings | candidate |
|------:|---------:|-----------|
| 20 | 21 | `collection premium mega amphinobi ex` |
| 18 | 31 | `ex de la team rocket` |
| 17 | 18 | `combat de ligue mega lucario` |
| 13 | 13 | `coffret mega latias ex` |
| 12 | 19 | `tin pack set` (volumes 1, 2) |
| 12 | 18 | `calendrier des fetes` |

### The five rules, and what each one cost to learn

**A candidate must clear the vocabulary the project already has.** The first sweep
returned "one piece" (44 shops), "collection premium" (34), "mini tin" (27) — a
game, a shelf label, a *type*. `discovery.NOISE` is assembled from
`config.KEYWORDS`, `config.GAME_KEYWORDS` and every `ProductType` value rather
than written out, so it cannot answer "is *display* a type word?" differently from
`scraper/classify.py`. Two-word phrases need two unknown words; three-or-more need
one, because a real line can be built **entirely** out of packaging nouns — One
Piece's "Tin Pack Set" is three of them and sells at 12 shops.

**Every listing votes exactly once.** Ranking phrases directly returned one coffret
as five candidates ("mega amphinobi", "amphinobi ex", "premium mega amphinobi",
"collection premium mega amphinobi ex", …). So the direction is inverted: each
listing picks the phrase from its own title that yields the longest **alias** and
is still cross-shop. Ranking on the *trimmed* form rather than the raw window is
not cosmetic — two equal-width windows slide over one title and trim to three
words and four, so picking on raw width was a coin flip decided by window
position, and half the time it dropped a real word off the product's name.

**The volume is stripped before windowing and read back off the titles.** "Vol.2"
and "Volume 2" are different tokens, so a shop writing one never shared a window
with a shop writing the other, however plainly they named the same line. Stripping
first makes "tin pack set" a phrase all of them literally share. The volumes are
then collected from the member titles with `scraper.products._ORDINAL_RE` — the
matcher's own regex, so the board and the thing it feeds cannot disagree about
what a volume looks like — and two or more of them is the evidence that the
ordinal belongs in the key.

**Trimming uses a much narrower vocabulary than qualifying.** `EDGE_NOISE` is the
game's own name plus shelf and language words, and *not* `NOISE`: trimming type
words left "Tin Pack Set" as "set". Only the ends are trimmed (an interior word is
part of the name), and what survives is the human's call, in an editable box —
the machine genuinely cannot tell "Coffret Méga-Amphinobi" (a shop describing)
from "Tin Pack Set" (a product named). The qualifying bar is then re-applied to
the **trimmed** alias, which is not redundant: "pokemon mini tin 2" passes as a
four-word window and trims to "mini tin", a type at 14 shops that names nothing.

**A refused candidate hands its listings back.** A phrase five shops write can
still collect only two *voters* — the other three had something more specific to
say — so the leftover bucket is two shops calling two different things by a
generic name, and is refused. Those listings were merely outbid, and usually
match a shorter phrase too. Stopping there discarded **492 live listings**, a
fifth of the board's own coverage, and lost eight real candidates outright
(`combat rivalite`, 4 shops, among them). So refused aliases are struck off and
their rows re-vote, **one alias at a time, longest first** — banning a whole
round at once was tried and is wrong, because a short fallback can hold one voter
in the round where it is judged, and banning it then starves it of the rows about
to arrive. Only the banned bucket's rows re-vote, never the population: an
assignment that already reached `MIN_SHOPS` can only gain rows, so it can never
later be refused.

### Set codes are flagged, not hidden

`sv5k wild force`, `sv4k ancient roar`, `sv5a crimson haze` — 47 candidates carry a
set-code-shaped token. Those are real findings and real work: they are the JP
families CLAUDE.md records as the known gap in `data/sets.json`. But seeded *here*
they would become a line whose key competes with the set route for the same
listings, so the card carries a warning and a link to `/admin/sets` instead.
Two letters minimum in the token, so "Coffret Académie de Combat **V3**" — a real
title at seven shops — is not sent to the wrong registry.

The warning is a *banner*, and a banner is what a curator working through a list
skims past — so the refusal is on the **write**: `POST /admin/lignes/creer` rejects
a set-code alias unless the form's confirmation box is ticked, and the board's
warning and that check call one predicate (`discovery.looks_like_set_code`) so
they cannot drift apart.

### Seeding, and the two things that did not follow from it

Seeding a candidate is supposed to remove it from the board. It did not, for two
reasons that compounded, and both are worth knowing before touching this screen.

**The population reads `product_key` out of the database, and seeding does not put
one there.** `record_run` re-classifies a listing only when its *title* moved or
`classifier_version` is stale, and adding a line to `data/products.json` is
neither — so no scrape ever picks a new line up, whatever the registry says. The
phrase a curator had just written down therefore headed the board again on the
next render, asking to be added a second time. Measured on the live catalogue:
**134 listings across all nine registry lines** were still being mined as
candidates, `tin pack set` (30), `premium card collection` (23) and `devil fruit
collection` (14) among them — and one of them had been *dismissed by hand* to get
it off the board, which is the workaround this cost.

Two fixes, deliberately independent, because they answer at different speeds:

- `discovery.candidates(known=…)` drops any listing the registry can already
  name, so a seeded candidate is gone on the **next render** rather than when a
  background job lands. It costs ~4 ms of the board's ~400 ms. The whole listing
  is dropped, not just that one phrase: a row about to be keyed is leaving this
  population, and a vote it casts on the way out inflates a neighbouring
  candidate with listings that will not be there to support it.
- `POST /admin/lignes/creer` **launches the re-derivation itself**, so the rows
  actually move. It passes `rerun_if_busy=True`, which is the one case
  `Reclassification`'s single-flight refusal gets wrong: `_pass` loads
  `data/products.json` when it *starts*, so a line seeded a moment later is
  absent from the index that run is using, and a plain refusal would drop it
  silently while the page reported success. Any number of such requests coalesce
  into exactly one extra pass — still not a queue.

**The forms swap their own card instead of reloading the page** (`hx-target`
`#<handle>`, `outerHTML`), the idiom `admin/_ligne.html` already uses for a
queue row.

The card's id is `discovery.make_handle(token)` — a digest — and **not** the
token, which is the trap this screen sets. A token is `game~alias` and an alias
always carries spaces, so `id="cand-one_piece~tin pack set"` is invalid HTML5
*and*, as a CSS selector, parses without error into four combined selectors that
match nothing. htmx resolved the target to nothing, fired `htmx:targetError` and
issued no request: every button on every card did nothing at all in any browser
with JavaScript on, while a test asserting the id string appeared in the HTML
stayed green. `admin/_ligne.html`'s precedent is safe only because `row.id` is an
integer. A digest rather than a slug because the safety has to be structural —
`game="one"` + `alias="piece tin pack set"` and `game="one_piece"` + `alias="tin
pack set"` slugify identically. `tests/test_discovery.py` now resolves every
`hx-target` as a real selector and insists it finds its own card. Every action here used to be a 303 back to `/admin/lignes`, which
recomputes 442 candidates and returns the reader to the top of a long list having
lost the one they were working on — a 107 KB page where the reply is now a 314-byte
fragment. A refusal swaps the card **back, form and all**, because typing a
rejected id is the normal outcome and the next thing the curator does is type a
better one. `method`/`action` are kept, so a browser with JavaScript off still
posts and still gets its redirect.

### Dismissal, and why it needs a table

**Refusing a candidate has no other expression at all**, so without somewhere to
record it, an accessory brand heads page one for ever and the board stops being
worth opening. Schema **v5** adds `dismissed_lines(game, alias, dismissed_at)`,
keyed on the *phrase* because a candidate is recomputed from scratch on every
request and has no row to point at — which also means the dismissal outlives the
listings that produced it. Reversible from `/admin/lignes/ignorees`, for the reason
`history.merge` tombstones instead of deleting: every refusal here is a judgement
made from three example titles.

### Cost

**~400 ms** per request over 4,177 listings (13 ms query, the rest windowing and
the re-vote), and
nothing is materialised — `/boutiques`' argument, sharper: a stored rollup of "what
the registry is still missing" is a second copy of these rules that goes stale the
moment anyone edits either registry, and being a live reading of the gap is this
board's entire job.

## The product-line registry editor (`web/products_editor.py`)

`data/products.json`, on `sets_editor`'s exact terms — no `json.dump` in a route,
temp file + `fsync` + `os.replace` in the registry's own directory, the file mode
preserved so an atomic write cannot quietly make a world-readable registry private,
and a serialiser that reproduces the committed file **byte for byte** so one added
line is a one-hunk diff the owner reads rather than takes on trust.

Two rules are its own, and both are about a failure the set registry does not have.

**The payload is recompiled before it replaces a file that works.** `save` writes
the candidate text to a temp file, runs `products.load_registry` over it, and only
then replaces the real one. A set registry that fails to build costs the site its
pretty names; a *product* registry that fails to build makes `runner` record every
product with no `product_key` and un-groups the lot on the next `remap`.

**An alias claimed by another line — or by any variant of one — is refused.**
`load_registry` compiles line aliases into one per-game table and variant aliases
into a per-line one, and resolves a phrase claimed on both sides by *span overlap*
rather than by ownership. So the collision never raises: it quietly answers with
whichever matched. That is the `SV11` rule one level down, mechanised as far as a
file can see it.

`"optional"` ordinals cannot be written at all — the form offers "obligatoire" and
"aucun", which are the two honest answers (see CLAUDE.md on why the third one split
one SKU across two groups).

## Vendored assets

No CDN — the box may be on a LAN with no egress, and a page that silently loses its
chart is worse than one that never had it. These files are committed under
`web/static/`, pinned:

| File | Version | Source |
|---|---|---|
| `htmx.min.js` | 2.0.4 | `https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js` |
| `chart.umd.js` | 4.4.7 | `https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.js` |
| `inter-latin.woff2` | Inter 4 (`@fontsource-variable/inter` 5.1.0), SIL OFL 1.1 | `https://cdn.jsdelivr.net/npm/@fontsource-variable/inter@5.1.0/files/inter-latin-wght-normal.woff2` |

The font is the site's typeface (2026-11-26, replacing `system-ui`, which was
Roboto on the phone the site is read from). One variable file, latin subset
(French accents and « œ » included), 48 KB, preloaded from `base.html`.
`connexion.html` does not get it — `/static` is behind the gate — and falls
back to `system-ui`, which is fine for a one-button page.

**Templates never write a bare `/static/…` URL**: they call `static("style.css")`,
which renders `/static/style.css?v=<first 10 hex of its SHA-256>`, hashed once at
startup (`app._asset_versions`; the service restarts on every merge). Without it a
phone kept its cached stylesheet after the 2026-11-26 redesign merged — new
templates, old CSS, so the card grid rendered as an unstyled bulleted list.
The one exception is the font: its `<link rel="preload">` must match the
stylesheet's `@font-face url()` exactly or it is downloaded twice, and the CSS
cannot be templated, so both name the bare `/static/inter-latin.woff2`.

Chart.js's `time` scale is deliberately **not** used: it needs a third bundle (a
date adapter). The chart plots epoch milliseconds on a `linear` scale and formats
the ticks by hand, which keeps `web/static/` at two vendored files.

The chart is a **step line** (`stepped: 'after'`), because the data are
change-points: the price held from one observation until the next, and joining two
of them with a slope draws a drift that never happened. Each series ends with a
synthetic point at that listing's `last_seen_at` carrying the last known price —
and only if `last_seen_at` is *after* the last observation, so a listing that
vanished three days ago stops three days ago instead of being drawn as still on
sale.

## Running it as a service

A **user** unit, not a system one: it needs the project venv and the same `$HOME` as
cron, and it must never run as root against a database cron owns.

`~/.config/systemd/user/prix-tcg.service`:

```ini
[Unit]
Description=Prix TCG — site de suivi des prix (lecture seule)
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/Projects/card_scraping
# 127.0.0.1 and not 0.0.0.0: the Funnel proxies to the loopback, so binding
# wider adds no reachability and would leave the LAN a second, ungated way in
# on a host that is now published. See *Hosting it on the public internet*.
ExecStart=%h/Projects/card_scraping/.venv/bin/python -m web --host 127.0.0.1 --port 8321
Restart=on-failure
RestartSec=5
# Read-only at the OS level too, and two directories are named as exceptions.
# `state/` because a read-only WAL connection still has to write the `-shm`
# wal-index to map it — not a contradiction: the application's own
# `file:…?mode=ro` is what actually prevents writes to the *data*. And `data/`
# because `/admin/sets` and `/admin/lignes` write `sets.json` / `products.json`
# there, each through a temp file created in that same directory (`os.replace`
# is only atomic within one filesystem), so a read-only `data/` would 500 the
# registry editors rather than degrade them.
#
# Both lines are declarations of intent more than live guards, and it is worth
# knowing which. Measured on this box (systemd 252, **user** manager, these
# exact settings): `/usr` comes back read-only, so the sandbox is applied — but
# `$HOME` stays writable, so neither `state/` nor `data/` actually needed
# naming. An earlier version of this comment claimed the opposite ("$HOME is
# read-only and every request fails"); that was never reproduced under
# `ProtectSystem=` at all, only against a 555 directory, and it is wrong here.
# The lines stay because the day this runs under a system unit, a newer
# systemd, or a `ProtectHome=`, the failure is a 500 on a screen nobody opens
# daily — and naming the two directories costs nothing.
ProtectSystem=strict
ReadWritePaths=%h/Projects/card_scraping/state
ReadWritePaths=%h/Projects/card_scraping/data
PrivateTmp=true

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now prix-tcg
systemctl --user status prix-tcg
journalctl --user -u prix-tcg -f
loginctl enable-linger "$USER"     # so it survives logout / reboot
```

## Backing up the database

`state/history.db` is the only copy of the price history — it is gitignored, and the
scrapers cannot reconstruct it (they keep the latest snapshot, not the record). What is
irreplaceable is narrower and more valuable than the observations: the four
`*_override` columns, `canonical_locked`, the `merged_into` tombstones and
`dismissed_lines` are a human's curation, recorded nowhere else and not derivable from
any scrape.

```bash
.venv/bin/python -m scraper.history --backup
```

Writes `backups/history-YYYY-MM-DD.db` and prunes copies older than 30 days
(`--keep-days`, `--backup-dir` to override; `--keep-days 0` keeps only today's). The
day is the **box's** local day, not UTC — cron runs on that clock, and under UTC a
backup taken at 00:30 local carries yesterday's name and overwrites yesterday's copy.
Re-running on the same day overwrites that day's file, so it is safe by hand, from
cron, or twice at once: the temp file carries the pid, so concurrent runs cannot
delete each other's work in progress.

`--backup` **falls through** to the other steps rather than returning, so
`--backup --reclassify --remap` does all three, in that order — which is the order you
want, since the last two rewrite every derived column of 11k rows and the backup is
what you would reach for if they went wrong.

Three things it does that the obvious one-liner does not, each of them a way to end up
with a backup that is not one:

- **SQLite's own online-backup API, never `cp`.** The database is in WAL mode, so the
  committed state is spread across `history.db` and its `-wal` sidecar; copying the main
  file alone captures a *torn* database — missing rows, sometimes missing the table —
  and says so to nobody. The backup API takes the same read lock a query does, so it is
  safe against the live file while cron writes every five minutes.
- **The source is opened read-only.** Same `mode=ro` URI as `web/db.py`, for the same
  reason: a backup that can write to what it is backing up is a way to lose data.
- **Temp file, verified, then renamed.** `PRAGMA integrity_check` runs on the finished
  copy before it takes today's name, and any failure deletes the partial file. A
  truncated file sitting at today's name is worse than no backup, because it looks like
  one.

Install it at 04:17, well clear of the `*/5` scrape:

```cron
17 4 * * * cd $HOME/Projects/card_scraping && .venv/bin/python -m scraper.history --backup >/dev/null 2>>logs/cron.err
```

Each backup is converted to `journal_mode=DELETE` before it is renamed into place, so it
is **one self-contained file**: reading it later leaves no `-wal`/`-shm` beside it, which
matters because the pruner only recognises `history-*.db` and would leave orphaned
sidecars behind for ever.

`backups/` is gitignored. To restore: stop the site and the cron, delete
`state/history.db` **and** its `-wal`/`-shm`, copy the dated file into place, then start
both again — the next connection puts it back into WAL mode.

## Redeploying after a merge

The site is a long-lived Python process, but Jinja reads templates from disk on every
request. A merge that changes both therefore leaves the box serving **new templates
against old code** — which is not a subtle degradation: on 2026-08-26 `/admin/verifier`
answered 500 to every request (`UndefinedError: 'line_options' is undefined`) and
`/admin/lignes` 404'd for a day after it shipped, because the process had been running
since before either PR merged.

Nothing in the standard loop had a step for this, so a `.path` unit does it instead —
the workflow cannot forget what it never has to remember:

```ini
# ~/.config/systemd/user/prix-tcg-reload.path
[Unit]
Description=Surveille main et redéploie le site des prix

[Path]
PathChanged=%h/Projects/card_scraping/.git/refs/heads/main
Unit=prix-tcg-reload.service

[Install]
WantedBy=default.target
```

```ini
# ~/.config/systemd/user/prix-tcg-reload.service
[Unit]
Description=Redémarre le site des prix après une mise à jour du code

[Service]
Type=oneshot
ExecStartPre=/bin/sleep 5
ExecStart=/usr/bin/systemctl --user restart prix-tcg.service
```

```bash
systemctl --user daemon-reload
systemctl --user reenable prix-tcg-reload.path
systemctl --user start prix-tcg-reload.path
```

Three choices worth keeping:

- **It watches the ref, not `web/`.** The loop's last step is `git pull --ff-only` on
  main, which rewrites `.git/refs/heads/main`. Watching that fires **once per merge**
  rather than once per changed file, and covers a change anywhere in the tree —
  `data/sets.json` and `config.py` reach the site too.
- **The five-second `ExecStartPre`.** A fast-forward writes the ref and the working tree
  at almost the same moment; restarting instantly could load a half-checked-out tree.
  Serving torn code would be a worse bug than the stale code this fixes.
- **Every commit to main restarts it, not just web ones.** The restart is under a second
  against a read-only LAN site, and the alternative — deciding which paths "count" — is a
  second place the answer lives and the place that silently stops matching.

Restart by hand with `systemctl --user restart prix-tcg`.

## Testing

`tests/test_web.py` builds a small database in `tmp_path` through
`history.connect(...)` — same migrations, same grouping code — and drives a whole
app with `create_app(SimpleNamespace(...))`. Offline: no network, no `state/`, no
secrets, so CI runs it unchanged.

Every row in that fixture is a shape the live catalogue produces and a naive query
gets wrong: a group whose record low is history and whose cheapest current listing
is sold out, a grouped and priced `coming_soon` member that is cheaper than
anything buyable, a group whose only member is a pre-order, a CHF listing whose
*amount* is the smallest number in its group and whose *price* is not, an
unparseable price, an `unknown` availability, a product never observed at all, a
listing not seen in five days, names containing a literal `%`, a literal
backslash and a literal `_`, a merged-away group, and a listing left pointing at
a tombstone.

**The application's clock is injected** (`create_app(config, clock=...)`) and the
tests pass the same instant their fixture is dated from. Staleness is a
comparison against *now*; with the templates reading the wall clock, the
assertions here passed for two days and then began failing on a date rather than
on a change.

`tests/test_insights.py` does the same for Phase 6, and its fixture is built
around the *statistic* rather than around the pages. Each shop in it is a way a
scorecard lies: one above the median on every product and one below it (a sign
error or a mean would show), one pricing in CHF at an *amount* that is the
smallest number in its group and a `price_eur` that is not, one that is the
cheapest number in the whole database and sold out, one that is cheap and has not
been served in five days, one seen 24 h ago (so narrowing the window is visible),
one that is the cheapest shop on the single product it appears on — the whole
reason `MIN_SAMPLE` exists — and three carrying enough products to be *ranked*,
ordered differently by every sort so no two sorts can be confused. Plus a member
with no observation at all, a canonical group with no members at all, a merge, and
a listing left pointing at the tombstone.

The suite is checked by mutation: **41** independent mutations of `web/` were
applied and re-run (the vocabulary of "orderable", the `effective()` ladder
reaching the rendered page, each filter individually deleted, the parameter
binding order, the euro-vs-amount comparisons, the `LIKE` escaping, the id
guards, the clock, the page clamp). **38 are caught.** The three that survive are
equivalent mutants, measured as such:

* removing the explicit `PRAGMA busy_timeout` changes nothing, because
  `sqlite3.connect`'s `timeout=` already issues it (`timeout=5.0` leaves the
  pragma reading 5000);
* removing either `ORDER BY … , id ASC` tie-break changes no observed output,
  because SQLite's sorter happens to be stable — verified at 800 tied rows:
  identical order, and no overlap between consecutive pages. It is not
  *guaranteed* to be, which is why both tie-breaks stay and the test states the
  contract (tied rows come out in id order, and paging over them loses nothing).

Phase 6 was swept the same way: **62** mutations of `web/insights.py`,
`web/sets_editor.py`, the scorecard SQL in `web/queries.py`, and the routes in
`web/admin.py` / `web/app.py` — the orderable filter and the 48 h window each
deleted, the group median taking one middle row instead of two, the deviation's
sign, the tie rule on "le moins cher", ranking on `price_amount` instead of
`price_eur`, the tombstone chain, `MIN_SAMPLE` lowered and the two tables merged,
the minimum's time ordering and its availability rule, every registry validator,
the serialiser's indent / `ensure_ascii` / trailing newline / key order / sort,
the atomic replace and its temp directory, the background thread and its
single-flight guard, and the registry reload after a write. **All 62 are caught.**

Four of them only became catchable after the fixture was fixed, and each says
something: with no shop above `MIN_SAMPLE` the ranked table was *empty*, so every
assertion about sorting was vacuously true; with no listing pointing at a
tombstone the chain was never exercised; the committed registry is pure ASCII and
its alias lists are already sorted, so the round-trip test alone could not see
`ensure_ascii` or a sorted rewrite; and `set_options` is only ever filled by a
review queue that has rows in it.

## Hosting it on the public internet (Tailscale Funnel)

The box is the host. `tailscaled` publishes it as **`https://prix.<tailnet>.ts.net`**
and proxies to the app on the loopback; there is no second machine, no image and no
mirror. (`<tailnet>` stands for the tailnet's DNS name; the real hostname is kept out
of the repo and lives only in the box's `.env`, as `WEB_BASE_URL`.) Retired on 2026-09-01, along with `Dockerfile`, `fly.toml`, `.dockerignore`
and `scripts/deploy-to-fly.sh`.

```
$ tailscale serve status
https://prix.<tailnet>.ts.net (Funnel on)
|-- / proxy http://127.0.0.1:8321
```

**What this arrangement buys, and what it costs.** The site now reads the same
database the fleet writes, so `/admin` is on the only host there is: no more
"curate on the box, read anywhere", no more 24-hour staleness shift in the
"périmée" badge or `/boutiques`' comparison window, and a correction can be made
from a phone on mobile data. It is free, and the fleet was never going to leave
the box anyway (a datacentre IP is how `philibert` and 22 Shopify stores got
blocked — `docs/parallelism-and-throttling.md`). What it costs is that **nothing
watches the box any more**: fly.io was the second thing that would have shown the
site was down. `/sante` is open precisely so an external monitor can poll it.

### Setting it up

The order below is load-bearing. The `.env` gate and the loopback bind must be in
place **before** the Funnel opens, or the whole price database is briefly
published with no authentication at all.

1. **The gate, in the box's `.env`** — `WEB_DISCORD_CLIENT_ID`,
   `WEB_DISCORD_CLIENT_SECRET`, `WEB_SESSION_SECRET`, `WEB_REQUIRE_AUTH=1`,
   `WEB_BASE_URL=https://prix.<tailnet>.ts.net`, and `WEB_ADMIN_DISCORD_IDS`
   with your own Discord id. `WEB_REQUIRE_AUTH=1` makes a missing one of these a
   refusal to start; `WEB_BASE_URL` is what marks the session cookie `Secure`.
   Neither `HISTORY_DB_PATH` nor `WEB_ADMIN_ENABLED` belongs here — see
   *Two settings that are set nowhere* below.
2. **Bind the loopback** — `--host 127.0.0.1` in `prix-tcg.service`, then
   `systemctl --user daemon-reload && systemctl --user restart prix-tcg`.
3. **Let the tailnet do HTTPS** — in the admin console, enable HTTPS
   certificates, and grant the node the `funnel` node attribute in the tailnet
   policy file. Without the attribute `tailscale funnel` refuses; without the
   certificates it starts and serves nothing usable.
4. **Open it** — `tailscale funnel --bg 8321`. This publishes a *public* DNS
   record for the node; it is the step that makes the box reachable from outside
   the tailnet.
5. **Register the redirect URI** — `https://prix.<tailnet>.ts.net/connexion/discord`
   in the Discord application, OAuth2 → Redirects. It must match `WEB_BASE_URL`
   byte for byte or the login fails with an unregistered-redirect error.

### Two ways to think it works when it does not

Both cost an evening during the switch, and neither shows up as an error.

- **Testing from inside the tailnet proves nothing.** MagicDNS resolves
  `prix.<tailnet>.ts.net` to the node's `100.x` address for every device on the
  tailnet, so `curl` from the box — or from a phone that is on the tailnet — takes
  the private path and answers 200 whether or not the Funnel works at all. Test
  from a device that is *off* the tailnet (mobile data with the VPN disabled), or
  ask a public resolver directly: `dig @1.1.1.1 prix.<tailnet>.ts.net` must come
  back with an A record. NOERROR with `ANSWER: 0` means the funnel is not
  published, whatever the local checks say.
- **Discord's two credentials have confusable shapes.** The OAuth2 **client
  secret** is 32 characters; the **bot token** (`DISCORD_BOT_TOKEN`, for the
  status channel) is 72 with two dots. Pasting the bot token into
  `WEB_DISCORD_CLIENT_SECRET` fails in a way that looks like anything but a wrong
  secret: the authorize step succeeds and hands back a `code`, and then the token
  exchange answers `401 Unauthorized` and the callback 502s. If
  `échange OAuth Discord échoué` appears in `journalctl --user -u prix-tcg`, the
  client id is proven good — the authorize step used it — so the secret is the
  only thing left. Reset it in the portal; the bot token is a separate credential
  and the status channel is unaffected.

### Two settings that are set nowhere

`HISTORY_DB_PATH` and `WEB_ADMIN_ENABLED` were the fly.io deployment's, and no
host sets them today. They stay because what they protect against has not gone
away with the host:

| Setting | Why it still exists |
|---|---|
| `WEB_ADMIN_ENABLED` | Off ⇒ the review router is never mounted, so `/admin` is a **404** rather than a 403. That is the only silent-data-loss guard in the project — on a host reading a copy of the database, every correction is destroyed by the next refresh — and it is also what keeps 403 and 404 on `/admin` answering two different questions ("you may not write" vs "the screens are not here"). Unset is **on**: the box is the deployment this was written for. |
| `HISTORY_DB_PATH` | Read by `web/` only. Set on the box it would have the site read one database while cron wrote another, and `--backup` would copy the file the site is *not* reading, with nothing to warn. It exists for a host whose database is not under `STATE_DIR`. |

`tests/test_web_deploy.py` still covers both, because a setting nothing exercises
is a setting that has quietly stopped working by the time it is next needed.

### The registries

`data/sets.json` and `data/products.json` are git-tracked, and `/admin/sets` and
`/admin/lignes` edit them in place on the box. That was a hazard worth warning
about while a second host replaced `/app` on every deploy; with one host it is
simply the workflow it always was on the box — edit from the browser, then commit
the diff by hand.

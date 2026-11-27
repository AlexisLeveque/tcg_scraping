# web/ — notes for working on the price website

_Moved verbatim from the root `CLAUDE.md` (section "The website"); loads whenever Claude works under `web/`._

## The website (`web/`) — reading the history back

The fleet alerts; `web/` is where the record is *read*. FastAPI + Jinja2 + HTMX over
`state/history.db`, on the box at **:8321** (`python -m web`), read from a phone —
over the public funnel URL since 2026-09-01, where it used to be the LAN.
Routes, filters, the systemd **user** unit, vendored assets, measured timings, the
backup command and the redeploy watcher: **`docs/web.md`**. Only what constrains a
change is here.

- **It is a long-lived process serving templates read from disk, so a merge that
  touches both leaves it serving new templates against old code.** That is not a
  degradation but a hard failure — `/admin/verifier` answered 500 to every request for
  a day (`UndefinedError: 'line_options' is undefined`) and `/admin/lignes` 404'd from
  the moment it shipped. A `prix-tcg-reload.path` unit watches
  `.git/refs/heads/main` and restarts the service, so the standard loop needs no deploy
  step and cannot forget one. **Nothing in the repo enforces this** — it is box config,
  documented in `docs/web.md`; if the site ever looks a version behind, check that unit
  before debugging the code.
- **`state/history.db` holds the only copy of the human curation** — the four
  `*_override` columns, `canonical_locked`, the `merged_into` tombstones,
  `dismissed_lines` — and `state/` is gitignored, so nothing else on the box or in git
  has it. `python -m scraper.history --backup` is the copy (SQLite's backup API, never
  `cp`: WAL means a plain copy can be torn); a nightly cron line is in `docs/web.md`.
- **The site runs in one place, and it is the box.** Over the live database, with
  `/admin`, published to the public internet by a **Tailscale Funnel**
  (`https://prix.taile65c14.ts.net` → `127.0.0.1:8321`). It ran on fly.io as well
  until 2026-09-01, over a mirror rebuilt nightly and with the review screens off;
  that host is retired and `Dockerfile`, `fly.toml`, `.dockerignore` and
  `scripts/deploy-to-fly.sh` are gone with it. Consequences worth knowing: there is
  no mirror, so nothing is 24 h stale and the 48 h "périmée" badge means what it
  says; the app is spoken to in plain http on the loopback, so `WEB_BASE_URL` (not
  `request.url.scheme`) is what builds the OAuth redirect URI and marks the cookie
  `Secure`; and **nothing watches the box now** — fly.io was the second host, so
  `/sante` wants an external monitor. The *fleet* was always going to stay here:
  a datacentre IP is how `philibert` and all 22 Shopify stores got blocked
  (`docs/parallelism-and-throttling.md`). Full arrangement, including the two ways
  the switch looks like it worked when it has not: `docs/web.md` →
  *Hosting it on the public internet*.
- **`WEB_ADMIN_ENABLED` and `HISTORY_DB_PATH` are now set by nothing, and stay.**
  They were fly.io's. `WEB_ADMIN_ENABLED=0` leaves the review router unmounted, so
  `/admin` is a **404** and not a 403 — the one silent-data-loss guard in the
  project (a correction written against a copy of the database is destroyed by the
  next refresh), and what keeps those two status codes answering different
  questions. Unset is *on*.

- **The pages cannot write, and every way they can fail is a 503.** Connections are
  `file:…?mode=ro` (`web/db.py`), so a stray `UPDATE` raises instead of touching a
  database cron writes every five minutes. `sqlite3.connect` is lazy, so the guard must
  cover the first *statement* too — a corrupt file, and an unwritable state directory
  (a read-only WAL connection still writes the `-shm` wal-index), both fail there.
  That guard only covers the **open**; a `sqlite3.Error` raised *later* by a query in a
  route (corruption in a page deeper than `sqlite_schema`, a `SQLITE_BUSY` outliving the
  5 s `busy_timeout` during a checkpoint) is caught by an app-wide `sqlite3.Error`
  handler in `web/app.py`. Both halves are needed; either alone leaves a bare 500. Under
  `/api/`, both render the JSON error body instead of the page — a documented endpoint
  whose content type depended on *which* kind of wrong the request was is a `.json()`
  parse error at the other end.
- **The two price columns are different questions over the same members.** Both rank on
  `price_eur`, never `price_amount`. **"Prix mini"** = minimum over members whose
  *latest* observation is orderable (what you can pay today); **"plus bas"** = lowest
  ever recorded, whatever its availability then. A `site`/`dispo` filter narrows both,
  or one row's two columns describe two different shops. Live, `/p/51` (ME05 display
  FR, 28 listings/27 shops) reads **199,00 €** — gamesavenue, in stock — where a naive
  `MIN` over the current rows answers 195,90 €: shop-tcg, *bientôt disponible*, a price
  nobody can pay. "Orderable" is **one** vocabulary with four consumers
  (`queries.ORDERABLE`, derived from `models.ORDERABLE`); widening a single copy is
  exactly how 199 € becomes 195,90 €.
- **Product photographs are hotlinked from the retailers, and nothing is cached.**
  The fleet has always recorded `Product.image_url` (91% of listings; 772 of 809
  groups have one) and until 2026-08-30 nothing read it. Not caching was the fly.io
  mirror's doing — a thumbnail cache is a few hundred megabytes that would have had
  to be baked into a 7 MB image replaced nightly — and with that host retired the
  case is thinner: nothing is fetched, so nothing goes stale, and no reader has
  asked. The one argument the other way is now `ludiworld`'s browser-only 403 below,
  which only a cache would fix.
  Every `<img>` comes from one macro (`web/templates/_image.html`) so `loading="lazy"`,
  `referrerpolicy="no-referrer"` and the fixed `object-fit: contain` box cannot drift
  apart; `contain` and never `cover`, since cropping a display's box and a sealed
  booster to the same square is how two products come to look alike. Shops serve
  **originals** (one live Shopify photo is 2.5 MB against a 100-tile board), so
  `web/images.py` asks Shopify's CDN for a `width=` — 62% of stored URLs, 2.5 MB → 92 KB
  — and rewrites **nothing else**: WooCommerce's `-300x300` variant was verified working
  on one shop and exists only where the theme registered that size, so it is a guess that
  404s into a broken tile. Only the provable case, the same line the orderability gate
  draws. Which of a group's ~9 photographs is shown is `images.pick`: a resizable member
  first (21.4 MB a page → 7.7 MB, median 160 → 15 KB), then the lowest `products.id` —
  deterministic, so the picture moves only when the membership does, never when a price
  does. Choosing on weight is safe because grouping *asserts* these are one product, so
  any member's photo is correct — **and that is what makes a tile which does not match
  its neighbours the first visible tell of a wrong group**, the `coffret`/`case` identity
  failure that until now could only be inferred from a price spread. `/admin/verifier`
  is where that pays: telling a mini-tin from a display from a carton of displays is the
  judgement that screen collects. **A shop can refuse, and the page survives it**: measured,
  `ludiworld` answers a browser 403 text/html on the same URL curl gets a 200 for (Chrome
  then blocks it as an opaque response — 17 of 33 tiles on one queue page), independent of
  the referrer policy and of the burst, so a refused tile falls back to the same empty frame
  a missing one draws, via one capturing listener in `base.html` (image errors do not bubble,
  and the document-level hook also covers HTMX-swapped rows). Full rationale, measurements
  and the CDN warm-up artefact: `docs/web.md` → *Product photographs*.
- **Change-only recording shapes every "current" figure**, so staleness keys on
  `products.last_seen_at` (> 48h — `philibert` runs weekdays 08–18h) and never on
  `observed_at`, with the clock **injected** (`create_app(config, clock=…)`) so no test
  is decided by the wall clock. The record is young — 38 of 11,244 products have more
  than one observation — so "plus bas" ≈ today's price for nearly every group.
- **The whole site is behind one Discord guild-membership check.** `web/auth.py` owns
  it end to end — the OAuth2 code flow (`identify guilds`), the signed session cookie,
  and **one middleware that refuses every path not in `auth.OPEN_PATHS`** (login,
  callback, logout, health, and `/discord/interactions` — see the `/watch` bullet below). Fails *closed*, which is why it is a middleware and not a
  per-route dependency: a path with no route at all is refused too, so a route added
  next month is protected because it is on this app rather than because someone
  remembered. That is the opposite shape from the middleware this file's earlier
  version argued against — one that *adds* protection by matching `/admin` stops
  matching when a route moves; one that *removes* it for four named paths cannot.
  `/static` is gated with everything else, which is why `connexion.html` carries its
  own CSS. Unconfigured (no `WEB_DISCORD_CLIENT_ID`) the app is the open LAN site it
  always was — and `WEB_REQUIRE_AUTH=1` turns that state into a refusal to start, which,
  now that the box itself is the public host, is the only thing standing between a
  mistyped `.env` and a published price database.
  The Discord *server* is the user list: no user table, no invite list, and a member
  removed there loses access within `WEB_SESSION_MAX_AGE_HOURS` (membership is
  re-checked by expiry, never polled per request). Full rationale and the setup steps:
  `docs/web.md` → *Who gets in*.
- **The review screens are still the only thing that writes, and they are quarantined.**
  `/admin` (`web/admin.py`) is an `APIRouter` built with
  `dependencies=[Depends(admin_guard)]` — now a real check that names the Discord
  account (`Admin(name=…, source="discord")`), and the *second* one on the path, since
  the gate already refused an anonymous caller. **The two rungs are different
  questions**: guild membership is permission to *read*, `WEB_ADMIN_DISCORD_IDS` is
  permission to *write*. A member outside that allowlist reads the site and gets 403 on
  `/admin` — 403 and not 404, which stays reserved for a host where the router is not
  mounted at all, so the two knobs are distinguishable from the answer. Empty ⇒ every
  member may write (the LAN arrangement, untouched), but empty **with**
  `WEB_REQUIRE_AUTH=1` and the screens mounted is `AuthMisconfigured` at startup: the
  precondition the hosting switch (`docs/hosting-plan.md` §2) had to land before the box
  itself becomes the public host. Keyed on the Discord id, never the handle — an
  allowlist a rename can join is not one — and `admin_actif` is a function of the
  request for the matching reason: the nav must not offer links that answer 403.
  Two details the first cut got wrong and that generalise. The refusal is
  rendered as the site's **own page** (`interdit.html`) by an app-wide
  `HTTPException` handler, JSON only under `API_PREFIX` — a bookmark to
  `/admin/verifier` is exactly how a reader meets this, and FastAPI's default
  `{"detail": …}` is neither French nor navigable, the same complaint that put
  `_bad_request` there. And `can_write` (what `admin_actif` calls) shares
  `_authorise_write` with the guard but asks for its **quiet** form: logged from
  the shared core, one read-only member browsing filed three "écriture refusée"
  lines per view of `/boutiques` and one everywhere else, so the line that exists
  to say *somebody tried to write* meant *somebody looked at a page*.
  It takes its own read-write connection
  (`web/db.py:connect_write`, which is `history.connect` plus a row factory, and which
  refuses to *create* a missing file), one short transaction per POST. **Every mutation
  is a function in `scraper/history.py`** — `set_overrides`, `attach_canonical`, the
  existing `merge` — never inline SQL in a route, so the rules are unit-testable without
  HTTP. Three screens: `/admin/verifier` (the review queue, ~7 780 rows, paginated 50 at
  a time, with a `motif` chip per reason), `/admin/produit/{id}/rattacher` (attach a
  listing to a group by hand — the only way a `case` or `coffret` is ever grouped, and it
  **locks** the row so `--remap` cannot undo it), and `/admin/fusion` (fold two groups
  into one; the survivor defaults to the side with more observations).
  **Only the four `*_override` columns are human-writable** (`set_code`, `product_type`,
  `language`, and since v4 `product_key`) — a derived column is the
  classifier's answer and stays that way, which is what keeps `--reclassify` safe over a
  curated database. The queue's predicate is written so a human's answer *clears* it:
  `canonical_id IS NULL` clears because the write regroups immediately, the language
  because an override reads as `high` confidence, and `confidence = 'low'` only counts
  while no `set_code_override` **or `product_key_override`** has been written — otherwise a
  row corrected by hand would sit in the queue for ever, since nothing may rewrite that
  derived column. A locked row is out of the queue entirely: a human has ruled on it.
  **A line-identified row is grouped and still queued** (motif `ligne_auto`, 160 rows),
  which is the one place this screen deliberately costs work. Those rows have no set code
  by construction, so their `confidence` is `low` and the second condition holds them; the
  first attempt excused them on `product_key IS NOT NULL` and that retired 165 of 166 the
  moment they were grouped — exactly backwards, since the line matcher is the newest
  derivation here and its mistakes are the invisible kind (a promo card in a coffret's
  price board, and no page ever says so). Confirming the key the machine chose *is* the
  human's yes, and choosing another — or "aucune ligne" — is the only way a wrong
  attribution is ever taken back.
  The `motif` chips follow `canonical_key`'s **own** check order (`is_lot` → language →
  route → set → type), because a chip that names the wrong refusal teaches a curator to
  distrust all of them: a lot with no set code used to read "extension inconnue", so
  supplying the code moved nothing.
- **`/boutiques` is the one page that makes a claim about the world**, so it is written
  to be honest about its sample. Per shop: the median of its per-product deviations from
  the product's median price (in `price_eur`, so a CHF shop is judged on its euros), the
  share of products where it is cheapest, the coverage, and a per-game split. The
  population is defined once, in SQL, in `queries._SCORECARD_CELLS`: grouped, orderable,
  priced, served within 48h (`insights.COMPARABLE_WINDOW` **is** `app.STALE_AFTER` — one
  constant, so a listing badged "périmée" is exactly one that no longer scores its shop),
  one cell per (product, shop) at that shop's cheapest, and ≥2 shops per product. Live
  that is **178 comparable products of 732 populated groups, 737 comparisons, 44 shops** —
  a slice, and the page prints all three numbers above the table. **A shop under
  `insights.MIN_SAMPLE` (10) products is shown but never ranked**, in a second table no
  sort can interleave: `lemaitredejeux` is "cheapest" on 1 of 1 and `vcollect` on 3 of 4,
  and sorting those beside `destocktcg`'s 45% over 40 puts the two shops nobody should
  shop at on top. Computed per request (~66 ms); nothing is materialised, because a rollup
  is a second copy of these rules that goes stale the next time someone merges two groups.
- **`/admin/sets` edits `data/sets.json` from the browser** — the shortest lever there is,
  since 5,415 listings have no set code and most are one registry entry from being
  comparable. All file work is in `web/sets_editor.py` (no `json.dump` in a route, the same
  rule the database writes follow): validation is the *classifier's own* (`_normalise_registry_code`
  must round-trip the code, `_alias_is_safe` refuses "151", an alias another set already
  claims — regional codes included — is refused), the write is temp-file + `fsync` +
  `os.replace` (the fleet re-reads this file every 5 min), and the serialiser reproduces
  the committed file **byte for byte** so one added set is a 12-line, one-hunk diff the
  owner commits by hand. "Reclassifier maintenant" runs `reclassify` + `remap` (1.7 s over
  11k rows) on a **background thread** with its own read-write connection, single-flight;
  it does not fight cron because both already commit in batches of 500.
- **`/admin/lignes` is the other half of that lever, pointed at the other registry.**
  `/admin/sets` lets a human write down a set they already know; this one answers the
  question that comes first — *which line should I add next?* — by mining the ~4,200
  listings that no registry reaches (no set code, no line key, not grouped, and not a
  `single`/`accessory`) for **wording that recurs across shops**. A phrase eighteen
  retailers put in a title is not one shop's house style. Live: **442 candidates at ≥3
  shops covering 2,640 of those listings**, computed per request (~400 ms) and
  materialising nothing — `/boutiques`' reason, sharper here, since a rollup of "what the
  registry is still missing" goes stale the moment someone edits either registry.
  Four rules, each of them a way the naive version failed on this catalogue:
  - **A candidate must clear the vocabulary the project already has.** The first sweep's
    top hits were "one piece" (44 shops), "collection premium" (34) and "mini tin" (27) —
    a game, a shelf label and a *type*. `discovery.NOISE` is built from `config.KEYWORDS`,
    `GAME_KEYWORDS` and every `ProductType` rather than hand-listed, so it cannot drift
    from what the rest of the fleet means by those words. A two-word phrase needs two
    unknown words; three or more need only one, because a real line can be built entirely
    out of packaging nouns (One Piece's **Tin Pack Set** is three of them, at 12 shops).
  - **Every listing votes exactly once**, for the phrase in its own title yielding the
    longest *alias* that is still cross-shop. Ranking phrases directly returned one
    coffret five times over ("mega amphinobi", "amphinobi ex", "premium mega amphinobi"…),
    which is a board nobody can work through. Ranking on the **trimmed** form and not the
    raw window matters too: two equal-width windows slide over the same title and trim to
    three words and four, so picking on raw width was a coin flip that half the time
    dropped a word off the product's name.
  - **The volume is stripped before windowing, and read back off the titles.** "Vol.2" and
    "Volume 2" are different tokens, so windowing first meant two shops naming the same
    line never met. Stripping it makes "tin pack set" a phrase all of them literally
    share — and it belongs nowhere near an alias anyway.
  - **A refused candidate hands its listings back.** A phrase five shops write can still
    collect only two *voters*, because the other three had something more specific to say;
    the leftover is two shops calling two different things by a generic name, and is
    refused. Its listings were merely outbid and usually match a shorter phrase too, so
    refused aliases are struck off and their rows re-vote — **one alias at a time, longest
    first**, because banning a whole round at once starves a short fallback of the very
    rows about to fall into it. Stopping at the first round discarded **492 live listings**
    (a fifth of the board's own coverage) and lost eight real candidates outright,
    `combat rivalite` at 4 shops among them. Only the banned bucket's rows re-vote: an
    assignment that already passed can only gain rows, which is what keeps this at ~400 ms
    rather than 645 ms.
  Trimming is against a **much narrower** `EDGE_NOISE` (the game's own name, shelf and
  language words) and never `NOISE`, because a type word is routinely part of a product's
  name — trimming them left "Tin Pack Set" as "set". What survives is the human's call, in
  an editable box. The bar is then re-applied to the *trimmed* alias, or the board proposes
  its own noise back: "pokemon mini tin 2" passes as a window and trims to "mini tin".
  A candidate carrying a **set-code-shaped token** (`sv5k`, two letters minimum so a shop's
  "V3" is not one) is flagged and pointed at `/admin/sets` rather than hidden: those are the
  JP families this file already records as the known gap, and seeded as a *line* they would
  compete with the set route for the same listings.
  **Seeding a candidate has to take it off the board, and for a long time it did not.**
  The population reads `product_key` out of the *database*, and `record_run` re-derives a
  row only on a title change or a stale `CLASSIFIER_VERSION` — neither of which adding a
  line to `data/products.json` causes, so **no scrape ever picks a new line up** and the
  phrase just written down headed the board again on the next render. Live, 134 listings
  across all nine registry lines were still being mined as candidates, one of them
  *dismissed by hand* to get it off the screen. Two independent fixes, because they answer
  at different speeds: `discovery.candidates(known=…)` drops any listing the registry can
  already name (~4 ms of ~400 ms, and it drops the whole listing — a row about to be keyed
  is leaving, and a vote on the way out inflates a neighbour with support that will not be
  there), and `POST /admin/lignes/creer` **launches the re-derivation itself** with
  `rerun_if_busy=True` — the one case single-flight gets wrong, since `Reclassification`
  loads the registry when it *starts*, so a line seeded a moment later would be dropped
  silently while the page reported success.
  **Refusing a candidate has to persist**, which is what schema v5's `dismissed_lines` is
  for: a character name or an accessory brand has no other exit, and would head page one
  for ever. Keyed on the phrase, not on a row — a candidate is recomputed every request and
  has none — and reversible from `/admin/lignes/ignorees`, for the reason `merge`
  tombstones instead of deleting.
  **Both forms on a card swap the card, not the page**, the idiom `admin/_ligne.html`
  already uses: every action was a 303 that recomputed 442 candidates and returned the
  reader to the top of a long list. A refusal swaps the card *back with its form* — typing
  a rejected id is the normal outcome — and `method`/`action` stay, so a browser with
  JavaScript off still redirects. The card's id is **`discovery.make_handle(token)`, never
  the token**: a token is `game~alias` and an alias always carries spaces, so
  `id="cand-one_piece~tin pack set"` is invalid HTML5 *and* parses as a CSS selector that
  matches nothing — silently, so htmx issued no request and every button was inert in every
  browser while a test asserting the id string stayed green. `_ligne.html` gets away with
  `row.id` only because that is an integer. Anything else that targets one of these cards
  goes through the same digest, and `tests/test_discovery.py` resolves every `hx-target`
  as a real selector.
- **`web/products_editor.py` writes `data/products.json`**, on `sets_editor`'s exact terms
  (no `json.dump` in a route, temp-file + `fsync` + `os.replace`, file mode preserved,
  byte-identical serialisation so one added line is a one-hunk diff). Two rules are its
  own. The payload is **recompiled through `products.load_registry` before it replaces a
  file that works** — a broken *set* registry costs the site its pretty names, while a
  broken *product* registry makes the runner record every product with no `product_key`
  and un-groups the lot. And an alias already claimed by another line **or by any
  variant** is refused: `load_registry` flattens both into one per-game table and resolves
  a collision by span overlap rather than by ownership, so it does not raise — it quietly
  answers with whichever matched. `"optional"` ordinals cannot be written at all.
- **Every read of a canonical id follows the tombstone chain**, and **nothing may be
  invisible**: `/p/<merged-away>` 302s to the keeper, a listing left pointing at a
  tombstone still appears under it, and the 7,735 ungrouped rows get their own
  **"non classés"** board — with dropdowns from *its own* population, since
  `coffret` (and its six kinds)/`single`/`accessory`/`merch`/`other` are the types that keep a row out of
  `canonical_products`.
- **`POST /discord/interactions` (`web/watch.py`) is the one open path that writes**, and it
  writes `state/watch.db` only — never `history.db`. It is open because Discord's servers
  carry no session; every body is verified against `DISCORD_APP_PUBLIC_KEY` (Ed25519,
  PyNaCl) *before* it is parsed, a bad signature is a 401, and an interaction from any guild
  but `WEB_DISCORD_GUILD_ID` is refused. Unset key ⇒ the router is not mounted (404). Discord
  drops an answer later than **3 s**, so nothing slow runs inline: the Cardmarket catalogue
  (~95k products) is loaded and indexed at startup on a thread (`MarketCache`, re-listed at
  most every 10 min) and a new member's channel is created on a background thread after the
  reply. Mutations are functions in `scraper/watch.py`, the admin rule. `docs/watch.md`.

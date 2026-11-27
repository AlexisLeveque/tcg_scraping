"""Project configuration.

Edit this file to enable/disable sites, tweak keywords, or choose which change
events fire. Secrets (the Discord webhook) live in ``.env``, never here.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from scraper.events import EventType
from scraper.models import Game
from scraper.watchlist import load_watchlist

# Load .env from this file's directory, so it works regardless of the working
# directory (e.g. when run from cron with cwd=/home/alex).
load_dotenv(Path(__file__).parent / ".env")

# --- sites -----------------------------------------------------------------
# Names must match each scraper's `name` attribute. `python run.py --list`
# shows every registered scraper and which are enabled here.
#
# Every Shopify site here was disabled 2026-07-28 (Shopify's edge 429ing this
# box's IP across *all* stores at once) and RE-ENABLED 2026-07-29 after a full
# dry run over all 39 registered sites. Of the 21 Shopify stores, 20 returned
# complete catalogues with no 429 anywhere; the one holdout, `onepiece-cards`,
# was our own bug rather than a block — it called `self.http.get_json` directly
# and so fetched without the Chrome TLS fingerprint. Fixed the same day, and CI
# now fails on that bypass (tests/test_throttle_groups.py).
#
# (catscollectibles fetched fine too but stays disabled for the unrelated
# shipping reason noted further down.)
#
# That run is also the controlled experiment the contaminated probing of
# 2026-07-28 never produced: same IP, same seconds, twenty stores through
# curl_cffi got 200 while the one on plain urllib3 got 429. The browser TLS
# handshake is doing the work, not the wait.
#
# If 429s come back, the lever is THROTTLE_GROUP_DELAY["shopify"] (2.0s), and the
# thing NOT to do is probe: every diagnostic sweep degrades the next reading, so
# read the cron logs over a few runs instead. See CLAUDE.md → "Parallel runs".
SITES: list[str] = [
    "ultrajeux",
    "lacryptedujeu",
    "plazatcg",
    "pokuji",
    "mgsshop",
    "kyzuna",
    "ludisphere",
    "ludiworld",
    "outpost",
    "givet",
    "derivegeek",
    "japondemande",
    "ecardstore",
    "gentlemen_du_jeu",
    "vegastore",
    "gamesavenue",
    "masterset",
    "konobacards",
    "hitndrop",
    "tcgspeed",
    "tradingcardsxxx",
    "curiouspop",
    "all4play",
    "allofgeek",
    "figuyatta",
    "blazingtail",
    "pika_boutique",
    "hasardludique",
    "destocktcg",
    "troll2jeux",
    # dracaugames was paused 2026-09-14 → 2026-10-31: its ME05.5 pre-orders
    # flapped sold-out ↔ available as the allocation dripped back, firing the
    # same four back_in_stock alerts roughly hourly. If that recurs on a new
    # pre-order, the same pause is the lever.
    "dracaugames",
    "displayz",
    "vcollect",
    "hikaru",
    "relictcg",
    "pokemonshop",
    "poke_geek",
    "monpokestore",
    "sortileges",
    "shop-tcg",
    "royaltcg",
    "parkage",
    "boostrclub",
    "onepiece-cards",
    # fuji-store was paused 2026-09-20 → 2026-10-31: its PHP origin was down
    # for weeks. Back since, but its Store API path now answers 403, so it
    # comes in through `rest_route` (sites/fuji_store.py) and on a
    # SITE_MIN_INTERVAL band, a sixth of the ~2,600 requests/day it used to
    # cost this shared host.
    "fuji-store",
    "kairyu",
    "kiracartes",
    # play-in is JS-rendered: its scraper drives a headless Chromium (Playwright)
    # instead of plain requests — the ONLY such site. The cron box must have the
    # browser installed (.venv/bin/pip install playwright && .venv/bin/python -m
    # playwright install --with-deps chromium); if it's absent the scraper logs a
    # warning and yields nothing — which, once the site has state, the runner
    # now fails as an empty catalogue. See specs/play-in.md.
    # "play-in" PAUSED 2026-10-03 → re-try ~2026-10-10. Since 2026-09-30 ~10:00
    # UTC every navigation gets Cloudflare's interactive Turnstile ("Un
    # instant…" / "Vérifiez que vous êtes humain", logs/play-in-fail-*.html)
    # instead of the catalogue; the last product seen in history.db is
    # 2026-09-30T09:58 UTC. Not a site change (no new URL or markup — the page
    # is never served). The scraper now raises "challenge Cloudflare" on it
    # rather than reporting a green 0. Getting past the Turnstile with a
    # hardened browser is in scope (CLAUDE.md → "Scraping philosophy") and is
    # the rework to try before simply waiting it out. Re-tried 2026-10-31: still
    # challenged, and bundled Chromium headed under Xvfb with webdriver hidden
    # was refused too (no cf_clearance after 25 s). Next rung: real Chrome.
    # Paused because each run spent 6 Chromium navigations (3 attempts × 2
    # games) every 5 minutes against the challenge, which if the block is on
    # the box's IP is the very traffic that keeps it up. Re-try with ONE
    # `run.py --site play-in --dry-run`: still a challenge → leave it paused;
    # products back → uncomment (state is kept; that is the whole re-enable).
    # philibert sits behind Akamai Bot Manager and has been IP-blocked twice
    # (2026-07-05, 2026-07-27) by too flat a cadence, so it is NOT fetched every
    # run. Two knobs below hold it back: SITE_MIN_INTERVAL (a randomized ~25–35
    # min gap — fewer requests, irregular spacing) and SITE_ACTIVE_HOURS (Mon–Fri
    # 08–18h only). See scraper/runner.py and specs/philibert.md.
    "philibert",
    "masteryeti",
    # "catscollectibles" disabled 2026-07-20: the shop only ships to the UK, the
    # US and Canada — nothing it lists is orderable from France, so every alert
    # was noise. Scraper + spec + tests are kept in case delivery ever changes.
    "pokemoms",
    "lectorshop",
    "eldartcg",
    "kurostar",
    "laguildedescartes",
    "cardsity",
    "sakuro",
    "japanresell",
    "lebordelmagique",
    "lemantcg",
    "gmcardsandtoys",
    "lantredepo",
    # "uchotaku" disabled 2026-11-24: since 2026-11-23 22:00 the shop's own
    # "ucho-bot-shield" plugin answers 404 rest_no_route on the Store API
    # products listing (hashcash still passes). Paused while a cheaper route
    # is investigated; re-enable needs a silent --no-notify reseed first.
    "ukiritcg",
    "lerepairedelexie",
    "nexthobby",
    "pokemagique",
    "fantasysphere",
    "lecercledujeu",
    # lecoindesbarons was paused 2026-09-17 → 2026-10-31 for a Cloudflare
    # challenge; `impersonate = "chrome"` passes it (see its docstring).
    "lecoindesbarons",
    "lemaitredejeux",
    "ironshop",
    "2nains",
    "snooop",
    "badaboom",
    "cardlabtcg",
    "cardframes",
    "lerepaireducollectionneur",
    "nippontcg",
    # "bullesdepions" disabled 2026-11-09: in-store sales only, no online
    # ordering — nothing it lists is orderable, so every alert was noise.
    # Scraper + spec + tests are kept in case it opens online orders.
    # "hakucards" disabled 2026-11-15: since 2026-11-14 ~10:00 Shopify's edge
    # refuses the TLS handshake for hakucards.fr (DNS still points at Shopify,
    # plain curl fails the same way) — no live store claims the domain any
    # more, right after a stretch behind the password gate. Not a fingerprint
    # problem, so no rung of the bypass ladder reaches it. Scraper + spec +
    # tests kept; re-enable with a silent `--no-notify` reseed if it returns.
    # "minotaurejeux" disabled 2026-11-09: same reason as bullesdepions —
    # in-store sales only, no online ordering. Scraper + spec + tests kept.
    "thal_tcg",
    "pokecop",
    "lesdesgivres",
    "ludotrotter",
    "ludifolie",
    "variantes",
    "pokemoncarte",
    "lerepairedudragon",
    "lerepairetcg",
    "antretemps",
    "luxcards",
]

# --- what to track ---------------------------------------------------------
KEYWORDS: list[str] = ["one piece", "pokemon"]
EXCLUDE_KEYWORDS: list[str] = ["event", "evenement", "tournoi"]

# Sealed "card" products (displays, boosters, ETBs, coffrets, decks…) versus
# everything else (singles, sleeves, playmats, accessories, plushes…).
# Deliberately BROAD and accent-insensitive — see scraper.filters.is_card_product.
# No longer used for Discord routing (all products now route by game), but kept
# as a reusable "is this a sealed product?" predicate (see tests/test_filters.py).
CARD_KEYWORDS: list[str] = [
    # English
    "display", "booster", "box", "etb", "elite trainer", "bundle", "tin",
    "blister", "collection", "deck", "pack", "carton", "premium",
    "upc", "ultra premium", "build deck", "starter",
    # French / generic
    "coffret", "boite", "presentoir", "tri-pack", "tripack", "demarrage",
]

GAME_KEYWORDS: dict[Game, list[str]] = {
    Game.POKEMON: ["pokemon", "pokémon"],
    Game.ONE_PIECE: ["one piece", "one-piece"],
}

# --- deal detection --------------------------------------------------------
# Per-booster price at/below which a multi-pack item is flagged as a great deal
# (🔥 in the alert). Keyed by currency; items in a currency with no entry are
# never flagged. No FX conversion — each item is judged in its own currency.
# USD is lower than the EUR/CHF figure on purpose: US retail boosters are
# cheaper at MSRP, so 6.4 there would flag ordinary pricing as a great deal.
GREAT_DEAL_THRESHOLD: dict[str, float] = {"EUR": 6.4, "CHF": 6.4, "USD": 5.0}

# Implausibility floor: a per-booster price *below* this is treated as a false
# positive (a real booster never sells this cheap — it means the pack count was
# over-derived, e.g. a bundle mis-parsed as a carton) and is NOT flagged 🔥. The
# per-booster line still renders so the miscalc is visible; only the great-deal
# flag/green embed is withheld. Keyed by currency; a currency with no entry has
# no floor. No FX conversion.
GREAT_DEAL_MIN: dict[str, float] = {"EUR": 3.0, "CHF": 3.0, "USD": 3.0}

# Fallback booster counts when the product name carries no explicit number
# (many Pokémon displays are just "Display - Pokémon - <set> FR"). Each rule is
# (game, [type keywords matched in name/category], booster count); first match
# wins. Price/booster from these is shown as an estimate ("≈ est.") in alerts.
DEAL_PACK_DEFAULTS: list[tuple[Game, list[str], int]] = [
    # Half displays must precede "display" — first match wins, and a half
    # display's name also contains "display" (same bargain as mini tin / tin
    # below). Kairyu sells them: at a full display's count they read as half
    # their real per-booster price, which is what a 🔥 flag is computed from.
    # Both games and both spellings, to stay in step with the curated-channel
    # half-display rule (scraper/deal_alert.py `_PARTIAL_QUALIFIERS`), which is
    # keyed by type and so is game- and language-agnostic.
    # Note this table matches keywords anywhere in the text, so unlike the
    # deal_alert rule it can't tell "Demi Display" from a full display that
    # merely mentions one; that costs an estimate, never a false alert.
    (Game.POKEMON,   ["demi display", "demi-display", "half display"], 18),
    (Game.ONE_PIECE, ["demi display", "demi-display", "half display"], 12),
    (Game.POKEMON,   ["display", "presentoir", "boite de boosters", "booster box"], 36),
    (Game.ONE_PIECE, ["display", "presentoir", "boite de boosters", "booster box"], 24),
    (Game.POKEMON,   ["etb", "elite trainer"], 9),
    # Tins (Pokémon). "mini tin" must precede "tin" — first match wins, and a
    # mini tin's name also contains "tin". Counts are typical, not exact (tin
    # contents vary), so they surface as estimates ("≈ est.").
    (Game.POKEMON,   ["mini tin"], 2),
    (Game.POKEMON,   ["tin"], 4),
]

# --- curated deal channels -------------------------------------------------
# Two extra Discord channels (one per game) that surface ONLY the products the
# owner actively wants to buy. A product is routed here — in ADDITION to its
# normal per-game card channel — when it is orderable (preorder / in stock),
# French, and matches a rule below. Each rule is (product-type, max price) where
# the type is one of: "display", "etb", "upc", "booster6" (a 6-booster pack),
# "duopack" (a 2-booster pack); a ``None`` max price means "at any price".
# Prices are compared 1:1 across EUR and CHF (no FX). See scraper/deal_alert.py.
DEAL_ALERT_RULES: dict[Game, list[tuple[str, float | None]]] = {
    Game.POKEMON: [
        ("display", 210.0),
        ("etb", 65.0),
        ("upc", 160.0),
        ("booster6", 37.0),
    ],
    Game.ONE_PIECE: [
        ("display", 160.0),
        ("duopack", 12.0),
    ],
}

# Which change events trigger a notification.
ENABLED_EVENTS: set[EventType] = {
    EventType.NEW,
    EventType.PRICE_APPEARED,
    EventType.PRICE_CHANGED,
    EventType.PREORDER_OPEN,
    EventType.RELEASED,
    EventType.BACK_IN_STOCK,
}

# Should a price that did *not* drop still trigger a PRICE_CHANGED alert? No by
# default: the product was already alerted at the lower price, so a rise adds
# nothing to act on, and a same-amount reformat ("29,90 €" -> "29.90 €") is pure
# noise. Only provable non-drops (both prices parse, same currency) are suppressed
# — anything ambiguous still alerts. Price drops always alert.
NOTIFY_PRICE_INCREASE = False

# Don't notify for products you provably can't act on — coming-soon or
# out-of-stock. Such an alert is noise: you can't buy it, so there's nothing to do
# (the same philosophy as suppressing price increases — had the price been right,
# you'd already have ordered). Like that policy, only the *provable* case is
# suppressed: UNKNOWN (availability the scraper couldn't parse) is ambiguous, so it
# still alerts rather than silently going dark. Applied as a notification policy in
# runner.py, so it gates *every* channel; detection/state still tracks the product,
# so the moment it becomes orderable (PREORDER_OPEN / RELEASED / BACK_IN_STOCK)
# fires normally. --dry-run is exempt (the dev loop shows every product). Set to
# False to alert regardless of availability.
NOTIFY_ONLY_ORDERABLE = True

# --- HTTP behaviour --------------------------------------------------------
REQUEST_TIMEOUT = 15      # seconds per request
RETRIES = 3               # retry attempts on 5xx (429 is never retried — see http.py)
RATE_LIMIT_DELAY = 1.0    # seconds between requests to the SAME host (be polite)

# Sites sharing a hosting provider share that provider's *per-IP* limit, so a
# per-host gap doesn't bound what the provider sees: 8 workers on 8 Shopify
# stores read as one client bursting, and the edge 429s every store at once
# (which is exactly what broke the run when parallelism landed). A scraper sets
# `throttle_group = "shopify"` and every site in the group queues behind one
# clock at the delay below.
#
# The old 1.0s was the *ceiling* of what used to work, not a measured-safe rate.
# Measured from the pre-parallel logs, the 18 enabled Shopify sites make ~70
# requests per run, and the serial run spread them across a 157–336s wall (187s
# median): an average of ~0.37 req/s, touching 1 req/s only in short per-site
# bursts. The group instead sustained a true 1.0 req/s for ~70 consecutive
# seconds — materially heavier than the configuration that ran for weeks without
# a 429. 2.0s (~0.5 req/s) is comfortably under that historical average; the
# Shopify budget becomes ~140s of the run, still well inside the 5-min cron
# window and paid in parallel with every non-Shopify site. Watch that number as
# Shopify sites are added, since the group is serial by construction.
#
# Do NOT read this as the fix for a 429 outbreak. Measured 2026-07-28, three
# 20-store sweeps at 1.0s / 3.0s / 2.0s spacing scored 7 / 4 / 1 successes — the
# score tracked the *order the sweeps ran in*, not the spacing, i.e. a long-window
# cumulative counter that slowing down within a run does not outrun. The value
# here reduces our sustained pressure, which is worth doing on its own terms; if
# 429s appear anyway, stop probing and let the IP idle rather than tuning this.
THROTTLE_GROUP_DELAY: dict[str, float] = {
    "shopify": 2.0,
}

# --- concurrency -----------------------------------------------------------
# How many sites the runner scrapes at once (threads; the work is network wait).
# The run used to cost the *sum* of every site's fetching, which grew with each
# new site toward the 5-min cron window; in parallel it costs roughly the
# slowest single site. Retailers see no extra pressure — RATE_LIMIT_DELAY above
# is enforced per host, so a site's own pages are still fetched one per second;
# only the pointless wait between *different* retailers goes away. Kept well
# below the site count so we don't open 35 connections in one burst. Set to 1 to
# restore the fully serial run.
MAX_CONCURRENT_SITES = 8

# --- per-site throttling ---------------------------------------------------
# Most sites are fetched on every ~5-min run. A site listed here is instead
# fetched only once its last saved run is older than a gap drawn fresh each run
# from its (low, high) seconds band — cutting its request volume AND spacing its
# fetches irregularly, so a bot-manager can't lock onto a fixed period. Sites
# absent from this table are never throttled (unchanged behaviour). See
# scraper.runner._throttled.
#   philibert: sits behind Akamai Bot Manager. Blocked 2026-07-05, re-enabled
#   2026-07-24 at ~25–40 min, blocked AGAIN 2026-07-27 23:59 (last good fetch
#   23:24), then held to ~3–6h while the ban decayed — which it did: the site
#   has been answering 200 again since. Tightened 2026-08-05 to ~25–35 min so a
#   pre-order is caught in useful time, but ONLY inside the working-hours window
#   below (see SITE_ACTIVE_HOURS) — the two together are what keeps this under
#   the cadence that got blocked, NOT the interval on its own.
#
#   The arithmetic is the whole argument. The blocked configuration was ~32 min
#   around the clock: ~45 fetches/day × 4 requests = ~180 requests/day, ~1260 a
#   week. Mon–Fri 08–18h at ~30 min is 20 fetches/day × 4 = 80 requests/day and
#   ~400 a week — under a third of what earned the block, and it concentrates
#   them in the hours a pre-order actually drops. Nights and weekends, when an
#   alert is least actionable anyway, cost zero requests.
#
#   Be clear about what this back-off can and cannot do. The 2026-07-27 block was
#   *IP-level*, not a fingerprint check: curl, requests AND headless Chromium
#   were all refused, including the bare homepage, and curl_cffi with a perfect
#   Chrome fingerprint too. So no client-side change reaches this site when it
#   decides to refuse us; spacing only lowers the odds of earning that decision
#   again. If 403s return, the lever is this band (widen it) and the window
#   (narrow it) — nothing on the client side will help.
#   pokecop: an Amazon invitation stays open for days, so it needs no 5-min
#   reaction — hourly is plenty (owner, 2026-09-27). One request a run either
#   way; this just takes it from ~288 to ~24 a day.
#   fuji-store: 9 uncached Store API requests a run on a *shared* o2switch host,
#   ~2,600/day before the 2026-09 outage, and that API path has answered 403
#   since. Reached through `rest_route` now, so this band is what stops the way
#   back in from being the same load: ~430/day. Do not narrow it.
#   lecoindesbarons: a Cloudflare challenge followed a day of origin read
#   timeouts (2026-09-16) on a small shop. Only two requests a run, but passing
#   the challenge must not mean returning at full speed; ~115/day against ~576.
#   sakuro / cardsity (and luxcards / japanresell, which land with theirs):
#   Shopify shops whose products.json exposes NO pre-order signal, so all they
#   can alert is a restock or a new listing — the least time-critical events.
#   Every Shopify request queues on one shared group clock (2 s), and with ~37
#   Shopify sites that queue, not the slowest site, now sets the run's wall
#   time: the 2026-11 exhibitor batch pushed runs to 5m10–6m10, so cron skipped
#   every other tick fleet-wide. 10–15 min here frees those shops' requests on
#   two runs out of three (owner, 2026-11-23). Not a fix for a site under
#   pressure — a budget for a queue they share with everyone else.
SITE_MIN_INTERVAL: dict[str, tuple[int, int]] = {
    "philibert": (1500, 2100),
    "fuji-store": (1500, 2100),
    "lecoindesbarons": (600, 900),
    "pokecop": (3300, 3900),
    "sakuro": (600, 900),
    "cardsity": (600, 900),
    "luxcards": (600, 900),
    "japanresell": (600, 900),
}

# --- per-site active hours -------------------------------------------------
# A site listed here is fetched ONLY inside its window; outside it the site is
# skipped whole, exactly like a throttled one (no fetch, no report, no attempt
# recorded, so the clock isn't advanced and the first run back inside the window
# fetches immediately). Sites absent from this table run at every hour, as
# before. Each entry is (weekdays, start_hour, end_hour) where weekdays are
# Python's Monday=0…Sunday=6 and the hour range is half-open — (8, 18) means
# 08:00–17:59, so the last fetch of the day lands just before 18:00.
#
# Times are the SCRAPER BOX's local time (Europe/Paris), which is also what cron
# schedules against — one clock, no conversion to get wrong. Note this means DST
# shifts the window with the wall clock, which is the intent: "working hours".
#
# This exists to spend a site's request budget where it's worth something. It is
# NOT a general power-saving knob: a site with no bot-manager problem should stay
# on the 5-min cadence, since a pre-order that opens at 22:00 is still a
# pre-order. See scraper.runner._outside_active_hours.
SITE_ACTIVE_HOURS: dict[str, tuple[set[int], int, int]] = {
    # Mon–Fri, 08:00–18:00. Paired with the ~25–35 min band above.
    "philibert": ({0, 1, 2, 3, 4}, 8, 18),
}

# --- paths -----------------------------------------------------------------
BASE_DIR = Path(__file__).parent
STATE_DIR = BASE_DIR / "state"
LOG_DIR = BASE_DIR / "logs"

# --- currency / FX ---------------------------------------------------------
# A few shops price in CHF or USD. Anything that ranks or compares prices across
# sites has to speak one currency, and that currency is EUR, so the runner
# refreshes a small table of exchange rates once per run (serially, before
# dispatch — see scraper/fx.py and the "shared mutable state" rule in CLAUDE.md).
#
# Rates come from the ECB via frankfurter.app: free, no API key, updated once per
# business day. That cadence is why the TTL is long — a 12h-old reference rate is
# as good as a fresh one, and it keeps this to ~2 requests a day across ~288 runs.
#
# Note the *internal* convention is EUR per one unit of the currency (CHF 1.06 =>
# 100 CHF is 106 EUR), which is the inverse of what the API returns; fx.py does
# that inversion once, on ingest.
# The cache file itself is state/.fx.json; its name lives in scraper/fx.py
# (CACHE_FILENAME) and the path is derived from STATE_DIR at call time, the
# same way .attempts.json and .timings.json work.
FX_TTL_HOURS = 12

# Last-resort constants, used ONLY when no cache has ever been written *and* the
# fetch fails (a first run on a box with no network, say). Once any fetch has
# succeeded, a stale cache always wins over these — real rates from last week beat
# hardcoded ones from whenever this line was last edited. Approximate on purpose:
# they exist so a conversion returns *a* number instead of None, not to be
# accurate. EUR per unit.
FX_FALLBACK_RATES: dict[str, float] = {"CHF": 1.06, "USD": 0.86}

# --- price history ---------------------------------------------------------
# Every price/availability *change* is appended to a small SQLite database
# (state/history.db) at the end of each site's run, so the fleet accrues the
# history that state/<site>.json throws away. Write-only for now: nothing reads
# it, and a failure there is logged and never fails a scrape.
#
# Only the on/off switch lives here. The filename is a constant in
# scraper/history.py (DB_FILENAME) and the path is derived from STATE_DIR at
# call time — the same rule as .fx.json / .attempts.json, so a test that
# redirects STATE_DIR moves the database with it instead of writing into the
# real state dir behind its back.
HISTORY_ENABLED = True

# --- product classification ------------------------------------------------
# The set registry scraper/classify.py works from: which sets exist, how each is
# spelled ("ME05" / "ME5" / "ME 05"), and what it is called in each language
# ("Nuit Noire" = "Black Night" = ME05). Half the catalogue's titles carry no set
# code at all, so the name lists are what attribute those.
#
# Unlike watchlist.json this IS tracked in git: it is reference data about the
# games, not live data the box owns, and a new set is added a few times a year by
# editing it. After editing, re-derive the existing rows with
# `.venv/bin/python -m scraper.history --reclassify` — the recorder only
# re-classifies a product whose title changed or whose classifier version moved.
SETS_REGISTRY_PATH = BASE_DIR / "data" / "sets.json"

# The second registry: standalone product *lines* that belong to no expansion —
# One Piece's Illustration Box and Premium Card Collection, Pokémon's Collection
# Illustration Premiers Partenaires. sets.json cannot hold these (there is no
# set), and their identity is the volume rather than the code, so they get their
# own file and their own matcher (scraper/products.py). Tracked in git for the
# same reason sets.json is, and re-derived the same way after an edit
# (`--reclassify --remap`).
PRODUCTS_REGISTRY_PATH = BASE_DIR / "data" / "products.json"

# --- website access control -------------------------------------------------
# The price website (web/) used to be LAN-only and unauthenticated. Public, it
# is gated by Discord: a reader completes an OAuth2 code flow and is let in only
# if they are a member of WEB_DISCORD_GUILD_ID. There is no user list here — the
# Discord server IS the user list, and it is the one that stays maintained.
#
# Unset client id/secret = no gate at all, which is what keeps `python -m web`
# usable on the box. That default is safe on the LAN and catastrophic in public,
# so a public deployment ALSO sets WEB_REQUIRE_AUTH=1: with it on, a missing
# secret is a refusal to start (web.auth.AuthMisconfigured) instead of a site
# anyone can read. Everything here is read from .env; the gate itself never
# calls os.getenv (see web/auth.py).
#
# One-off setup: https://discord.com/developers/applications -> your app ->
#   OAuth2 -> copy Client ID, Reset Secret, and add the redirect
#   <WEB_BASE_URL>/connexion/discord to the Redirects list. No bot, no intents,
#   no new invite: the scopes are `identify guilds`, which read nothing else.
WEB_DISCORD_CLIENT_ID = os.getenv("WEB_DISCORD_CLIENT_ID") or None
WEB_DISCORD_CLIENT_SECRET = os.getenv("WEB_DISCORD_CLIENT_SECRET") or None

# The owner's server. A real default rather than a required setting: there is
# exactly one right answer for this box, and an empty env var must not fall back
# to "any server" — web.auth.GUILD_ID holds the same value for that reason.
WEB_DISCORD_GUILD_ID = os.getenv("WEB_DISCORD_GUILD_ID") or "423632582572376064"

# Signs the session cookie. Generate one with
# `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Without it the
# app mints an ephemeral key and every restart logs everyone out, which is why
# WEB_REQUIRE_AUTH demands it.
WEB_SESSION_SECRET = os.getenv("WEB_SESSION_SECRET") or None

# How long a session lasts before Discord is asked again. This is also how long
# it takes for someone removed from the server to lose access, so it is a
# staleness budget rather than a convenience knob.
WEB_SESSION_MAX_AGE_HOURS = int(os.getenv("WEB_SESSION_MAX_AGE_HOURS", "168"))

# The public origin, e.g. https://prix-tcg.fly.dev — used to build the OAuth
# redirect URI, which has to match the one registered with Discord byte for
# byte. Set it: behind a proxy the app only ever sees plain http, so a URI
# derived from the request would be an http:// one Discord refuses. It is also
# what marks the session cookie Secure, which is why WEB_REQUIRE_AUTH demands
# it — without it everything still works while the cookie goes out unprotected.
WEB_BASE_URL = os.getenv("WEB_BASE_URL") or None

# The safety catch described above. Any of 1/true/yes/on turns it on.
WEB_REQUIRE_AUTH = os.getenv("WEB_REQUIRE_AUTH", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# Who may WRITE, once the gate is on. Membership of the Discord server answers
# "may this account read the site"; this answers "may it change something", and
# they stopped being the same question the day the review screens went public:
# they rewrite curation that state/history.db holds the only copy of.
#
# Comma-separated Discord user IDs — the snowflake, never the handle. An id is
# permanent; a handle is whatever its owner last chose, so an allowlist keyed on
# one is an allowlist that can be taken over by a rename. Get yours from Discord
# with Developer Mode on: right-click your own name -> "Copier l'identifiant".
#
# Empty = every member of the server may write, which is what the box on the LAN
# has always done and what keeps `python -m web` and the tests unchanged. That
# default is right there and wrong on a public host, so WEB_REQUIRE_AUTH=1 with
# the review screens mounted and this list empty is a refusal to start
# (web.auth.AuthMisconfigured) — the same shape as a missing session secret, for
# the same reason: half-configured is the dangerous state.
WEB_ADMIN_DISCORD_IDS = tuple(
    part.strip()
    for part in os.getenv("WEB_ADMIN_DISCORD_IDS", "").split(",")
    if part.strip()
)

# --- website deployment -----------------------------------------------------
# Where the history database is, when it is not under STATE_DIR.
#
# **Read by web/ only** — scraper/history.py and the runner still derive their
# path from STATE_DIR, deliberately, and this stays unset on the box: a value
# here would have the website read one database while cron wrote another, and
# `--backup` would copy the file the site is *not* reading. Nothing would warn.
# It is for a host that has no fleet and serves a copy of the database from
# somewhere else — the fly.io mirror was that host, until 2026-09-01.
HISTORY_DB_PATH = os.getenv("HISTORY_DB_PATH") or None

# Where the collection database lives (docs/collection.md). Unset — which is
# every deployment — it sits **beside HISTORY_DB_PATH**, and that derivation is
# the point rather than a shortcut: the collection reads prices by attaching the
# history database read-only, and one SQL statement spans the two. A pair drawn
# from two different directories would value a portfolio against prices nothing
# else on the site came from, and nothing would say so.
#
# Read by web/ only, like the setting above. `python -m scraper.collection`
# derives its own path from STATE_DIR.
COLLECTION_DB_PATH = os.getenv("COLLECTION_DB_PATH") or None

# Whether the review screens exist at all. On a host whose database is a copy of
# the box's, they must NOT: a correction written there is silently destroyed by
# the next refresh, and `state/history.db` on the box holds the only copy of the
# curation. Off ⇒ the router is never mounted (so /admin is a 404, not a 403)
# and the nav does not offer links to it. See docs/web.md.
#
# No deployment sets this today — the fly.io mirror did, and was retired on
# 2026-09-01. It stays for the failure it prevents, which is the only silent
# data loss in the project, and because 403 and 404 on /admin answer two
# different questions only while this exists.
#
# An **allowlist of on-values**, not a denylist of off-values, and the direction
# matters: an empty value or a typo ("0ff", "disabled") has to leave the screens
# closed rather than quietly open them on a host that cannot keep a write.
# Unset is still on — the box is the deployment this was written for.
WEB_ADMIN_ENABLED = os.getenv("WEB_ADMIN_ENABLED", "1").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# --- watchlist -------------------------------------------------------------
# Specific one-off items to hunt for by name, ADDITIVE to the type-based
# DEAL_ALERT_RULES above. Edit watchlist.json (one JSON object per line:
# keyword + optional game / max_price / language) to add an item — a match is
# routed to its game's curated deal channel, alongside the deal_alert rules.
# See scraper/watchlist.py.
# NOT tracked in git (see .gitignore): this is live, frequently-edited data, and
# the Discord status channel writes to it whenever a keyword is added there.
# Keeping it out of the repo means the cron box can own it outright instead of
# conflicting with every `git pull`. watchlist.example.json documents the shape.
WATCHLIST_FILE = BASE_DIR / "watchlist.json"
WATCHLIST = load_watchlist(WATCHLIST_FILE)

# --- logging ---------------------------------------------------------------
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")  # override via .env for debugging
LOG_MAX_BYTES = 1_000_000   # rotate the log file at ~1 MB
LOG_BACKUP_COUNT = 5        # keep this many rotated files

# --- secrets (from .env) ---------------------------------------------------
# Two per-game Discord channels. Every product is routed by game, regardless of
# type: Pokémon (and anything with no clear game) → DISCORD_WEBHOOK_POKEMON,
# One Piece → DISCORD_WEBHOOK_ONE_PIECE. For backward compatibility the Pokémon
# channel falls back to the legacy DISCORD_WEBHOOK if its game-specific var is
# unset. A channel whose webhook is unset is skipped with a warning (the other
# still works).
DISCORD_WEBHOOK_POKEMON: str | None = os.environ.get(
    "DISCORD_WEBHOOK_POKEMON"
) or os.environ.get("DISCORD_WEBHOOK")
DISCORD_WEBHOOK_ONE_PIECE: str | None = os.environ.get("DISCORD_WEBHOOK_ONE_PIECE")
# Two curated "deal" channels (one per game): a matching product (see
# DEAL_ALERT_RULES) is ALSO posted here. Optional — an unset webhook is skipped.
DISCORD_WEBHOOK_POKEMON_DEALS: str | None = os.environ.get(
    "DISCORD_WEBHOOK_POKEMON_DEALS"
)
DISCORD_WEBHOOK_ONE_PIECE_DEALS: str | None = os.environ.get(
    "DISCORD_WEBHOOK_ONE_PIECE_DEALS"
)
# Amazon "invitation" channel: the invite-only Amazon listings (the
# "Demander une invitation" button) picked up by the invitation-watcher sites
# below go HERE and nowhere else — they are not shop listings, so they are kept
# out of the per-game and deal channels. Optional: unset skips the channel (the
# console still shows them).
DISCORD_WEBHOOK_AMAZON_INVITES: str | None = os.environ.get(
    "DISCORD_WEBHOOK_AMAZON_INVITES"
)
AMAZON_INVITE_SITES: frozenset[str] = frozenset({"pokecop"})
# Operational alarm channel: when a site's scrape errors (or the whole run
# crashes) an alert is posted here — separate from the product channels above.
# Optional: if unset, alarms are logged only. See scraper/alarm.py.
DISCORD_WEBHOOK_ALARM: str | None = os.environ.get("DISCORD_WEBHOOK_ALARM")
# Re-alert a persistent failure at most once per this many hours. Keeps a
# stuck site from flooding the alarm channel across the ~288 runs/day; a change
# of error message mid-outage does not reset it (same outage, same alarm).
ALARM_THROTTLE_HOURS: float = 6.0
# Debounce: a site must have been failing *continuously* — no successful run in
# between — for this long before it alarms. Sites blip constantly (a timeout, a
# 5xx, a WAF that sulks for an hour) and come back on their own; at "2 failed
# runs in a row" (~10 min) that noise still reached the alarm channel for
# outages nobody needed to act on. A site down for 6 hours straight is one that
# will not fix itself. The status board still shows it red from the first
# failure. Set to 0 to alarm on the first failure.
ALARM_MIN_FAILING_HOURS: float = 6.0

# --- status / transparency channel -----------------------------------------
# One channel holding exactly two permanently-edited messages: the per-site
# status board, and the list of keywords being tracked. Unlike every other
# Discord integration here this needs a real BOT (not a webhook), because a
# webhook is write-only: reading the keywords you type and deleting them
# afterwards both require a bot token. See scraper/discord_bot.py for the
# one-off setup, and scraper/status.py for what it posts.
# Both unset ⇒ the feature is entirely off (no API calls, no behaviour change).
DISCORD_BOT_TOKEN: str | None = os.environ.get("DISCORD_BOT_TOKEN")
DISCORD_STATUS_CHANNEL_ID: str | None = os.environ.get("DISCORD_STATUS_CHANNEL_ID")

# --- price watch (/watch, per-member price channels) -------------------------
# Members type /watch in Discord; each gets a #prix-<name> channel where the
# Cardmarket price of their products is posted once a day, right after
# `python -m scraper.cardmarket` archives a new price guide. See docs/watch.md.
# The slash commands are served by the website (POST /discord/interactions):
# DISCORD_APP_PUBLIC_KEY is the bot application's public key (printed by
# `python -m scraper.watch --register-commands`); unset ⇒ the route is not
# mounted. Channels are created and posted with DISCORD_BOT_TOKEN, which needs
# the *Manage Channels* permission on top of the status channel's.
DISCORD_APP_PUBLIC_KEY: str | None = os.environ.get("DISCORD_APP_PUBLIC_KEY")
# Optional: the category new member channels are created under.
DISCORD_WATCH_CATEGORY_ID: str | None = os.environ.get("DISCORD_WATCH_CATEGORY_ID") or None
WATCH_MAX_PRODUCTS = 25

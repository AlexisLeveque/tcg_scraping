# Price watch channels (`/watch`)

Any member of the Discord server can follow the **Cardmarket price** of products. The
first `/watch` creates a channel for that member (`#prix-<name>`, public for now), and
every day, as soon as the new Cardmarket price guide is archived, the channel gets **one
message** with a compact card per product. It is the first consumer of the daily
Cardmarket archive (`scraper/cardmarket.py`, `docs/cardmarket-history.md`).

## Commands

| Command | What it does |
|---|---|
| `/watch produit:<…>` | Adds a product (max **50** per member, `config.WATCH_MAX_PRODUCTS`). The field autocompletes on Cardmarket's own (English) names, sealed and singles; each suggestion reads `name · set (singles) · trend price · #idProduct`. A Cardmarket id (`860562` or `#860562`) works too. Replies privately with today's card. |
| `/unwatch produit:<…>` | Removes one; autocompletes on the member's own list. |
| `/watchlist` | Private list of what the member follows, with today's trend price. |

Replies are ephemeral (only the caller sees them); the member's channel is the public output.

## The daily card

```
📈 Prix Cardmarket du 27/11/2026 — 3 produits suivis
┃ Ascended Heroes Booster Bundle            (link: Cardmarket search)
┃ Pokémon · Booster
┃ Tendance 65,82 € · 24 h ▲ +0,8 % · 7 j ▲ +1,4 %
┃ Plus bas 59,00 € · Prix moyen 63,10 €
┃ Cardmarket #860578
```

- **Tendance** is Cardmarket's `trend`; **24 h / 7 j** compare it with the archived price
  guides of exactly one and seven days before (blank when that day is not archived). The
  card's colour follows the 24 h move (green up, red down, grey flat/unknown).
- **Moy. 30 j** is `avg30` — but Cardmarket publishes `avg7`/`avg30` **for singles only**
  (all 6,034 sealed rows carry `null`, measured 2026-11-27), so a sealed card shows
  **Prix moyen** (`avg`, the current average sale price) in that slot instead.
- Cardmarket's price guide is **language-agnostic**: one figure per product across all
  languages and conditions, so a FR display and an EN display are the same product here.
- The link is a Cardmarket **search** for the name: the archive carries no product slug,
  and Cardmarket's product URLs are slugs, so a search is the only link that is right by
  construction.
- More than 10 products split across several messages (Discord's limit of 10 embeds), spaced 1.2 s apart to stay under the per-channel rate limit (a 429 is never retried). `/watchlist` uses two cards past 25 products, names escaped and shortened to fit Discord's 6,000-character total.

## How it runs

- **Commands** — Discord calls `POST /discord/interactions` on the website
  (`web/watch.py`), the one long-lived process with a public URL (Tailscale Funnel). The
  path is in `auth.OPEN_PATHS`; it is authenticated by Discord's Ed25519 signature
  (`DISCORD_APP_PUBLIC_KEY`, PyNaCl), refuses any guild but `WEB_DISCORD_GUILD_ID`, and must
  refuses a signed timestamp more than 5 min off (replay), and must answer within 3 s — hence
  the catalogue warm-up at startup (~1.6 s to load ~95k products and build the search
  index), the reload of a new day on a background thread while the old catalogue keeps
  answering, and the channel created on a background thread.
- **Daily post** — `watch.run_daily()` runs at the end of every `python -m scraper.cardmarket`
  (the archive's existing cron line, every 3 h at :41), so there is no new cron line. A
  member is posted once per **price day** (`last_posted_day`); when every member already has
  the newest archived day, a run costs a directory listing and one SQLite read — the
  catalogue is not loaded. When the Pokémon and One Piece files land in different runs, a member
  watching both waits for both (a feed more than a day behind no longer holds the post).
  First post for a new member: the next archive run (≤ 3 h). Nobody watching ⇒ no file read,
  no API call.
- **Channel lifecycle** — created on the first `/watch` (with a welcome message), under
  `DISCORD_WATCH_CATEGORY_ID` if set. Both the website and the cron can create one, so
  creation is **claimed in the database first** (`channel_id = 'pending:<epoch>'` by a
  conditional UPDATE; a claim older than 10 min is abandoned and may be retaken) — never two
  channels for one member. A channel that answers **404** to a post was deleted and is
  recreated; a **403** is a permission problem on a channel that still exists, so it is a
  plain failure retried next run (recreating would inherit the same refusal, every run). A
  member with an empty list keeps their channel and simply gets no post.

## Record

`state/watch.db` (SQLite, WAL): `members` (Discord id, display name, guild, channel,
`last_posted_day`) and `watches` (member, `idProduct`, added-at). Human-entered and
gitignored like `history.db`: back it up with `python -m scraper.watch --backup` (same
verified SQLite-backup routine, `backups/watch-*.db`). `python -m scraper.watch` lists who
watches what; `--post` runs the daily post by hand.
A nightly line beside the two existing backup lines (owner's crontab, not in the repo):

```
27 4 * * * cd /home/alex/Projects/card_scraping && .venv/bin/python -m scraper.watch --backup >/dev/null 2>>logs/cron.err
```

## One-off setup

1. Give the bot the **Manage Channels** permission (on top of the status channel's).
2. `.venv/bin/python -m scraper.watch --register-commands` — registers the three guild
   commands (bulk overwrite, idempotent) and prints `DISCORD_APP_PUBLIC_KEY=…` and the
   Interactions Endpoint URL.
3. Put the key in `.env`, restart the website (`systemctl --user restart prix-tcg`), then
   paste the URL into the developer portal → *General Information* → *Interactions
   Endpoint URL*. Discord sends a signed PING and a bad-signature probe when saving; both
   must pass, so the site has to be up with the key first.
4. Optional: `DISCORD_WATCH_CATEGORY_ID` to group the channels under a category.

## Known limits

- **Names are Cardmarket's, in English.** "Destinées de Paldea" finds nothing; "Paldean
  Fates" does. Nothing maps the website's own products (`history.db`) to Cardmarket ids
  yet.
- **Singles with the same name** (several printings of one card) are told apart only by
  the set name — recovered from the set's own sealed products ("Phantom Forces Booster" ⇒
  "Phantom Forces"), which names 53k of 76k Pokémon singles — plus the trend price and the
  id in the suggestion.
- No product image: the archive has no image URL.

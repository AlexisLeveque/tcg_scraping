"""Per-member Cardmarket price channels: ``/watch`` and the daily post.

Any member of the Discord server can ``/watch`` a Cardmarket product (sealed or
single). The first watch creates a channel for that member (``#prix-<name>``,
public for now), and every day, when :mod:`scraper.cardmarket` archives a new
price guide, the member's channel gets **one message** with a compact card per
watched product: its name (linked to Cardmarket), the low price with the trend's
24h / 7-day / 30-day change, and the trend and average in small print.

Three halves, deliberately split along the project's usual seam:

* **The record** is ``state/watch.db`` (SQLite): who watches what, the member's
  channel, and the last price day posted to it. It is human-entered data, so it
  gets the same ``--backup`` as ``history.db`` and ``collection.db``. Every
  mutation is a function here, never SQL in a route.
* **The market** is read straight from the raw archive
  (``state/cardmarket/<day>/*.json.xz``) — the newest product lists for names,
  the newest price guide per game for prices, and the price guides of exactly
  one, seven and thirty days earlier for the changes. Nothing is parsed into a table:
  the archive is the record, and this is just one more reader of it.
* **The two writers** are the slash commands (:mod:`web.watch`, served by the
  website because it is the one process with a public URL) and the daily post
  (:func:`run_daily`, called at the end of ``python -m scraper.cardmarket`` so it
  rides the archive's own cron line and posts as soon as a new day lands).

The post is idempotent per (member, price day): ``last_posted_day`` is written
once a member's message went out, so the archive's runs every 3 h cost nothing
until the next file arrives. See ``docs/watch.md``.
"""

from __future__ import annotations

import logging
import re
import lzma
import sqlite3
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import cardmarket

logger = logging.getLogger(__name__)

DB_FILENAME = "watch.db"
BACKUP_PREFIX = "watch"

#: Fallback cap on products per member, for callers without a config (tests,
#: a bare ``add_watch``). **The knob is ``config.WATCH_MAX_PRODUCTS``** — what
#: the slash commands enforce (50 since 2026-11-28, was 25).
MAX_PER_MEMBER = 50
#: Seconds between a member's messages: Discord allows ~5 posts per 5 s per
#: channel and a 429 is never retried, so 50 products (5 messages) sent
#: back-to-back could silently lose the last cards of the day.
MESSAGE_PAUSE = 1.2
#: Discord's hard limit of embeds per message.
EMBEDS_PER_MESSAGE = 10
#: Discord's hard limit of autocomplete choices.
MAX_CHOICES = 25

#: Cardmarket's own URL segment per game.
CM_GAME_PATH = {"pokemon": "Pokemon", "one_piece": "OnePiece"}

COLOR_UP = 0x2ECC71
COLOR_DOWN = 0xE74C3C
COLOR_FLAT = 0x95A5A6

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    user_id         TEXT PRIMARY KEY,
    username        TEXT NOT NULL,
    guild_id        TEXT NOT NULL,
    channel_id      TEXT,
    last_posted_day TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watches (
    user_id    TEXT NOT NULL REFERENCES members(user_id),
    id_product INTEGER NOT NULL,
    added_at   TEXT NOT NULL,
    PRIMARY KEY (user_id, id_product)
);
"""

COMMANDS = [
    {
        "name": "watch",
        "type": 1,
        "description": "Suivre le prix Cardmarket d'un produit (posté chaque jour dans ton salon)",
        "options": [
            {
                "type": 3,
                "name": "produit",
                "description": "Nom anglais du produit, comme sur Cardmarket (ou son numéro)",
                "required": True,
                "autocomplete": True,
            }
        ],
    },
    {
        "name": "unwatch",
        "type": 1,
        "description": "Ne plus suivre un produit",
        "options": [
            {
                "type": 3,
                "name": "produit",
                "description": "Le produit à retirer de ta liste",
                "required": True,
                "autocomplete": True,
            }
        ],
    },
    {
        "name": "watchlist",
        "type": 1,
        "description": "Voir les produits que tu suis et leur prix du jour",
    },
]


# --- the record --------------------------------------------------------------


def db_path(state_dir) -> Path:
    return Path(state_dir) / DB_FILENAME


def connect(path) -> sqlite3.Connection:
    """Open (creating if needed) the watch database. Both writers are short
    transactions on different processes, so WAL + a busy timeout is enough."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(SCHEMA)
    return conn


def _iso_now(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def add_watch(
    conn,
    *,
    user_id: str,
    username: str,
    guild_id: str,
    id_product: int,
    now: datetime | None = None,
    limit: int = MAX_PER_MEMBER,
) -> str:
    """Add one product to a member's list (registering the member on first use).

    Returns ``"added"``, ``"already"`` or ``"full"``."""
    stamp = _iso_now(now)
    with conn:
        conn.execute(
            "INSERT INTO members (user_id, username, guild_id, created_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET username = excluded.username, "
            "guild_id = excluded.guild_id",
            (user_id, username, guild_id, stamp),
        )
        if conn.execute(
            "SELECT 1 FROM watches WHERE user_id = ? AND id_product = ?",
            (user_id, int(id_product)),
        ).fetchone():
            return "already"
        (count,) = conn.execute(
            "SELECT COUNT(*) FROM watches WHERE user_id = ?", (user_id,)
        ).fetchone()
        if count >= limit:
            return "full"
        conn.execute(
            "INSERT INTO watches (user_id, id_product, added_at) VALUES (?, ?, ?)",
            (user_id, int(id_product), stamp),
        )
    return "added"


def remove_watch(conn, *, user_id: str, id_product: int) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM watches WHERE user_id = ? AND id_product = ?",
            (user_id, int(id_product)),
        )
    return cur.rowcount > 0


def watched(conn, user_id: str) -> list[int]:
    """A member's products, in the order they were added."""
    rows = conn.execute(
        "SELECT id_product FROM watches WHERE user_id = ? ORDER BY added_at, rowid",
        (user_id,),
    ).fetchall()
    return [int(r[0]) for r in rows]


def get_member(conn, user_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM members WHERE user_id = ?", (user_id,)).fetchone()


def members_with_watches(conn) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM members WHERE user_id IN (SELECT user_id FROM watches) "
        "ORDER BY created_at, user_id"
    ).fetchall()


def set_channel(conn, user_id: str, channel_id: str | None) -> None:
    with conn:
        conn.execute(
            "UPDATE members SET channel_id = ? WHERE user_id = ?", (channel_id, user_id)
        )


def mark_posted(conn, user_id: str, day: date) -> None:
    with conn:
        conn.execute(
            "UPDATE members SET last_posted_day = ? WHERE user_id = ?",
            (day.isoformat(), user_id),
        )


# --- the market --------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    id: int
    name: str
    game: str            # "pokemon" / "one_piece"
    category: str        # Cardmarket's categoryName
    expansion: str | None
    single: bool
    added: str = ""      # Cardmarket's dateAdded, for "newest first"


@dataclass(frozen=True)
class Price:
    low: float | None
    avg: float | None
    trend: float | None
    avg7: float | None
    avg30: float | None


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def normalise(text: str) -> str:
    """Lowercase, accents off, punctuation to spaces: what search compares."""
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


_EXPANSION_SUFFIXES = (" Booster Box", " Booster Display", " Display", " Booster")


def expansion_names(nonsingles: list[dict]) -> dict[int, str]:
    """Name the expansions after their own sealed products.

    The product lists carry only a numeric ``idExpansion``; a single named
    "Charizard ex [Brave Wing | Explosive Vortex]" exists in several printings,
    so the set is what tells them apart. Cardmarket sells "Phantom Forces
    Booster" under the same ``idExpansion`` as the set's cards, so the booster's
    name minus its suffix *is* the set's name. Measured 2026-11-27: this names
    53k of 76k Pokémon singles; the rest (promos, energies, decks) go unnamed.
    """
    by_exp: dict[int, list[str]] = {}
    for p in nonsingles:
        exp = p.get("idExpansion")
        name = p.get("name")
        if isinstance(exp, int) and isinstance(name, str):
            by_exp.setdefault(exp, []).append(name)
    out: dict[int, str] = {}
    for exp, names in by_exp.items():
        for suffix in _EXPANSION_SUFFIXES:
            found = [n[: -len(suffix)].strip() for n in names if n.endswith(suffix)]
            found = [n for n in found if n]
            if found:
                out[exp] = min(found, key=len)
                break
    return out


@dataclass
class Market:
    """The newest catalogue and price guides the archive holds."""

    items: dict[int, Item]
    prices: dict[int, Price]
    price_days: dict[str, date]  # game -> the day of the price guide in use
    _index: list[tuple[str, Item]] | None = field(default=None, repr=False)

    @property
    def day(self) -> date | None:
        return max(self.price_days.values()) if self.price_days else None

    def item(self, id_product: int) -> Item | None:
        return self.items.get(int(id_product))

    def price(self, id_product: int) -> Price | None:
        return self.prices.get(int(id_product))

    def _haystack(self) -> list[tuple[str, Item]]:
        if self._index is None:
            self._index = [
                (" " + normalise(f"{it.name} {it.expansion or ''}"), it)
                for it in self.items.values()
            ]
        return self._index

    def search(
        self, query: str, *, among: set[int] | None = None, limit: int = MAX_CHOICES
    ) -> list[Item]:
        """Products matching every word of ``query`` (accents and case ignored).

        Sealed products rank before singles, then names *starting* with the first
        word, then shorter names. A bare number is also tried as an id. An empty
        query lists the newest sealed products (or, with ``among``, all of them).
        """
        tokens = normalise(query).split()
        if among is not None:
            pool = [(h, it) for h, it in self._haystack() if it.id in among]
        else:
            pool = self._haystack()

        if not tokens:
            items = [it for _, it in pool if among is not None or not it.single]
            items.sort(key=lambda it: (it.added, it.id), reverse=True)
            return items[:limit]

        exact: list[Item] = []
        q = (query or "").strip().lstrip("#")
        if q.isdigit():
            hit = self.items.get(int(q))
            if hit and (among is None or hit.id in among):
                exact.append(hit)

        first = " " + tokens[0]
        hits = [
            (it.single, not h.startswith(first), len(it.name), it.id, it)
            for h, it in pool
            if all(t in h for t in tokens) and it not in exact
        ]
        hits.sort(key=lambda t: t[:4])
        return (exact + [t[4] for t in hits])[:limit]


#: What reading one archived file can raise: missing, not JSON, or a damaged
#: ``.xz`` (``LZMAError`` / ``EOFError`` on a truncated stream).
_READ_ERRORS = (OSError, ValueError, lzma.LZMAError, EOFError)


def _latest(state_dir, name: str) -> tuple[date, dict] | None:
    day = cardmarket.latest_day(state_dir, name)
    if day is None:
        return None
    try:
        return day, cardmarket.read_snapshot(cardmarket.snapshot_path(state_dir, day, name))
    except _READ_ERRORS as exc:
        logger.warning("watch: cannot read %s/%s: %s", day, name, exc)
        return None


def _parse_prices(rows) -> dict[int, Price]:
    out: dict[int, Price] = {}
    for r in rows or ():
        pid = r.get("idProduct") if isinstance(r, dict) else None
        if not isinstance(pid, int):
            continue
        out[pid] = Price(
            low=_num(r.get("low")),
            avg=_num(r.get("avg")),
            trend=_num(r.get("trend")),
            avg7=_num(r.get("avg7")),
            avg30=_num(r.get("avg30")),
        )
    return out


def load_market(state_dir, *, games: dict[str, int] | None = None) -> Market | None:
    """Build the market from the archive's newest files, or ``None`` when no
    price guide has ever been archived."""
    games = cardmarket.GAMES if games is None else games
    items: dict[int, Item] = {}
    prices: dict[int, Price] = {}
    price_days: dict[str, date] = {}
    for game, gid in games.items():
        nonsingles = _latest(state_dir, f"products_nonsingles_{gid}")
        singles = _latest(state_dir, f"products_singles_{gid}")
        ns_rows = nonsingles[1].get("products", []) if nonsingles else []
        expansions = expansion_names(ns_rows)
        for rows, single in ((ns_rows, False), (singles[1].get("products", []) if singles else [], True)):
            for p in rows:
                pid, name = p.get("idProduct"), p.get("name")
                if not isinstance(pid, int) or not isinstance(name, str):
                    continue
                exp = p.get("idExpansion")
                items[pid] = Item(
                    id=pid,
                    name=name,
                    game=game,
                    category=str(p.get("categoryName") or ""),
                    expansion=expansions.get(exp) if isinstance(exp, int) else None,
                    single=single,
                    added=str(p.get("dateAdded") or ""),
                )
        guide = _latest(state_dir, f"price_guide_{gid}")
        if guide:
            price_days[game] = guide[0]
            prices.update(_parse_prices(guide[1].get("priceGuides")))
    if not price_days:
        return None
    return Market(items=items, prices=prices, price_days=price_days)


def trends_on(state_dir, game_id: int, day: date) -> dict[int, float] | None:
    """Every product's trend price on exactly ``day``, or ``None`` if that day's
    price guide is not in the archive."""
    path = cardmarket.snapshot_path(state_dir, day, f"price_guide_{game_id}")
    if not path.exists():
        return None
    try:
        rows = cardmarket.read_snapshot(path).get("priceGuides", [])
    except _READ_ERRORS as exc:
        logger.warning("watch: cannot read %s: %s", path, exc)
        return None
    return {pid: p.trend for pid, p in _parse_prices(rows).items() if p.trend is not None}


# --- the cards ---------------------------------------------------------------


def format_eur(value: float | None) -> str:
    """``52.9`` → ``"52,90 €"`` — the website's format (narrow no-break space)."""
    if value is None:
        return "—"
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " €"


def pct_change(now: float | None, before: float | None) -> float | None:
    if now is None or before is None or before <= 0:
        return None
    return (now - before) / before * 100


def format_change(pct: float | None) -> str:
    """``+1,9%`` / ``−1,9%`` / ``0,0%`` — a plain sign: arrows were noise,
    and Discord cannot colour an embed's text the way the owner wanted
    (coloured dots and an ANSI block were both tried, 2026-11-28)."""
    if pct is None:
        return "—"
    rounded = round(pct, 1)
    if rounded > 0:
        return f"+{rounded:.1f}%".replace(".", ",")
    if rounded < 0:
        return f"−{abs(rounded):.1f}%".replace(".", ",")
    return "0,0%"


def cardmarket_url(item: Item) -> str:
    """The product's Cardmarket page. The archive has no slug, but Cardmarket
    resolves ``Products?idProduct=`` to the product itself (checked by the
    owner in a browser, 2026-11-28) — exact even where several printings
    share one name, which a name search could not tell apart."""
    game = CM_GAME_PATH.get(item.game, "Pokemon")
    return f"https://www.cardmarket.com/fr/{game}/Products?idProduct={item.id}"


def build_card(
    id_product: int,
    item: Item | None,
    price: Price | None,
    *,
    trend_1d: float | None = None,
    gap_days: int = 1,
    trend_7d: float | None = None,
    trend_30d: float | None = None,
    changes: bool = True,
) -> dict:
    """One product's embed, in at most three lines (owner, 2026-11-28: the
    field grid made 50 products a wall). Description only — a title, fields
    or a footer each cost a line and Discord's bigger padding:

    1. the name, bold, linked to the product on Cardmarket — nothing else
       (game, type, set and id were judged noise);
    2. the lowest price, bold, then the trend's short-term (``24h``, or
       ``48h`` / ``3j``… after a skipped day), 7j and 30j change;
    3. in small grey subtext: the trend and the average.

    ``trend_1d`` is the previous price guide's trend, ``gap_days`` old: 1
    normally, more when Cardmarket skipped a day (none dated 2026-11-28), and
    the label says so rather than leave the short-term move, and the colour
    bar that follows it, blank. A figure Cardmarket does not have is left out
    rather than printed as a dash. ``changes=False`` drops the changes (the
    instant reply to ``/watch``, where there is nothing to compare yet)."""
    trend = price.trend if price else None
    ch1 = pct_change(trend, trend_1d)
    if ch1 is not None and round(ch1, 1) > 0:
        color = COLOR_UP
    elif ch1 is not None and round(ch1, 1) < 0:
        color = COLOR_DOWN
    else:
        color = COLOR_FLAT

    # A single's ``[attacks]`` would close the masked link early: parentheses.
    raw = item.name.replace("[", "(").replace("]", ")") if item else f"Produit Cardmarket #{id_product}"
    name = short_escaped(raw, NAME_CHARS)
    lines = [f"**[{name}]({cardmarket_url(item)})**" if item is not None else f"**{name}**"]

    main, small = [], []
    if price is not None:
        if price.low is not None:
            main.append(f"**{format_eur(price.low)}**")
        if changes:
            moves = []
            for label, before in ((gap_label(gap_days), trend_1d), ("7j", trend_7d), ("30j", trend_30d)):
                pct = pct_change(trend, before)
                if pct is not None:
                    moves.append(f"{label}: {format_change(pct)}")
            if moves:
                main.append(" — ".join(moves))
        if trend is not None:
            small.append(f"Tendance {format_eur(trend)}")
        # Cardmarket publishes avg7/avg30 for singles only — measured
        # 2026-11-27, all 6,034 sealed rows carry None — so a sealed card
        # shows the plain average sale price instead.
        if price.avg30 is not None:
            small.append(f"Moy. 30 j {format_eur(price.avg30)}")
        elif price.avg is not None:
            small.append(f"Moy. {format_eur(price.avg)}")
    if main:
        lines.append(" · ".join(main))
    elif not small:
        lines.append("Pas de prix Cardmarket aujourd'hui")
    if item is None:
        # Dropped from Cardmarket's product lists: say so, or a nameless
        # "#id" card with prices reads as a glitch.
        small.insert(0, "Absent du catalogue Cardmarket")
    if small:
        lines.append("-# " + " · ".join(small))
    return {"description": "\n".join(lines), "color": color}


def gap_label(days: int) -> str:
    """``24h`` / ``48h``, then ``3j``… — "144h" beside "7j" would read as a glitch."""
    return f"{24 * days}h" if days <= 2 else f"{days}j"


#: Longest product name a card prints, so a card stays three lines on a
#: phone (the longest Cardmarket names run past 120 characters).
NAME_CHARS = 90


def short_escaped(text: str, limit: int) -> str:
    """``text`` markdown-escaped and cut to ``limit`` characters (``…``
    included), never between a backslash and the character it escapes."""
    full = escape_markdown(text)
    if len(full) <= limit:
        return full
    out, size = [], 0
    for ch in text:
        piece = escape_markdown(ch)
        if size + len(piece) > limit - 1:
            break
        out.append(piece)
        size += len(piece)
    return "".join(out) + "…"


def build_messages(day: date, cards: list[dict]) -> list[dict]:
    """The day's post: one message, or several of ten cards when the list is long."""
    chunks = [cards[i: i + EMBEDS_PER_MESSAGE] for i in range(0, len(cards), EMBEDS_PER_MESSAGE)]
    n = len(cards)
    head = (
        f"📈 **Prix Cardmarket du {day.strftime('%d/%m/%Y')}** — "
        f"{n} produit{'s' if n > 1 else ''} suivi{'s' if n > 1 else ''}"
    )
    out = []
    for i, chunk in enumerate(chunks, 1):
        content = head + (f" ({i}/{len(chunks)})" if len(chunks) > 1 else "")
        out.append({"content": content, "embeds": chunk})
    return out


def choice_label(item: Item, price: Price | None) -> str:
    """An autocomplete line, at most 100 characters (Discord's limit). The
    price and the id are what tell apart two printings with the same name."""
    tail = []
    if item.single and item.expansion:
        tail.append(item.expansion)
    tail.append(format_eur(price.trend) if price and price.trend is not None else "sans prix")
    tail.append(f"#{item.id}")
    suffix = " · " + " · ".join(tail)
    room = 100 - len(suffix)
    name = item.name if len(item.name) <= room else item.name[: max(room - 1, 1)] + "…"
    return (name + suffix)[:100]


# --- channels and the daily post ---------------------------------------------


_MARKDOWN = re.compile(r"([\\*_~`|>])")


def escape_markdown(text: str) -> str:
    """Backslash-escape Discord markdown, so a name with ``*`` or ``_`` cannot
    open a bold or italic run that swallows the rest of a card."""
    return _MARKDOWN.sub(r"\\\1", text)


def channel_name(username: str, user_id: str) -> str:
    slug = normalise(username).replace(" ", "-")[:80]
    return f"prix-{slug or user_id}"


def welcome_text(user_id: str) -> str:
    return (
        f"👋 Salon de prix de <@{user_id}>. Chaque jour, quand Cardmarket publie "
        "ses prix, les produits suivis sont postés ici.\n"
        "`/watch` pour ajouter un produit · `/unwatch` pour en retirer · "
        "`/watchlist` pour voir la liste."
    )


#: ``channel_id`` while a channel is being created: ``pending:<epoch>``. A
#: claim older than :data:`CLAIM_TTL` was left by a process that died midway
#: and may be taken over.
PENDING = "pending:"
CLAIM_TTL = 600


def channel_of(member) -> str | None:
    """The member's real channel id — ``None`` while none exists *or* while
    one is being created."""
    cid = member["channel_id"] if member is not None else None
    return None if not cid or cid.startswith(PENDING) else cid


def _claim(conn, user_id: str, now: float) -> bool:
    """Atomically take the right to create ``user_id``'s channel.

    Two processes create channels — the website (first ``/watch``) and the
    cardmarket cron (a member with none yet) — so the decision cannot rest on
    a row read earlier: both would see NULL and both would create one. The
    conditional UPDATE is the lock; whoever changes the row owns the creation.
    """
    with conn:
        cur = conn.execute(
            "UPDATE members SET channel_id = ? WHERE user_id = ? AND ("
            "  channel_id IS NULL OR (channel_id LIKE 'pending:%' "
            "  AND CAST(substr(channel_id, 9) AS REAL) < ?))",
            (f"{PENDING}{now:.0f}", user_id, now - CLAIM_TTL),
        )
    return cur.rowcount == 1


def ensure_channel(
    conn, bot, member, *, category_id: str | None = None, now: float | None = None
) -> str | None:
    """The member's channel, created (with a welcome message) if they have none.
    ``None`` when it could not be created or another process is creating it;
    the next daily run tries again."""
    existing = channel_of(member)
    if existing:
        return existing
    if bot is None:
        return None
    user_id, username = member["user_id"], member["username"]
    if not _claim(conn, user_id, time.time() if now is None else now):
        return channel_of(get_member(conn, user_id))
    channel_id = None
    try:
        channel_id = bot.create_channel(
            member["guild_id"],
            name=channel_name(username, user_id),
            topic=(
                f"Prix Cardmarket quotidiens des produits suivis par {username}. "
                "/watch pour en ajouter, /unwatch pour en retirer."
            ),
            parent_id=category_id,
        )
    finally:
        # Release the claim either way: the new id, or NULL for a retry.
        set_channel(conn, user_id, channel_id or None)
    if not channel_id:
        logger.warning("watch: could not create a channel for %s", username)
        return None
    bot.post_message(channel_id, content=welcome_text(user_id))
    logger.info("watch: created channel %s for %s", channel_id, username)
    return channel_id


def member_day(market: Market, ids: list[int]) -> date | None:
    """The price day a member's post is for.

    The two games' price guides can land in different archive runs, so a post
    waits until every game the member watches has the new day — otherwise the
    first file of the day would post, and the second would find the day already
    done. A game more than a day behind is a broken feed (it alarms on its own);
    it does not get to hold everyone's post back.
    """
    games = {market.items[i].game for i in ids if i in market.items}
    days = [market.price_days[g] for g in games if g in market.price_days]
    if not days:
        days = list(market.price_days.values())
    if not days:
        return None
    lo, hi = min(days), max(days)
    return hi if (hi - lo).days > 1 else lo


@dataclass
class DispatchReport:
    posted: list[str] = field(default_factory=list)    # display names
    up_to_date: int = 0
    failed: dict[str, str] = field(default_factory=dict)  # user id -> reason


class _Trends:
    """Previous-guide, day-7 and day-30 trend lookups, loaded once per (game, day) per run."""

    def __init__(self, state_dir, market: Market, games: dict[str, int]):
        self.state_dir = state_dir
        self.market = market
        self.games = games
        self._cache: dict[tuple[str, date], dict[int, float] | None] = {}

    def _on(self, game: str, day: date) -> dict[int, float] | None:
        key = (game, day)
        if key not in self._cache:
            gid = self.games.get(game)
            self._cache[key] = trends_on(self.state_dir, gid, day) if gid else None
        return self._cache[key]

    def before(self, item: Item | None, days: int) -> float | None:
        if item is None or item.game not in self.market.price_days:
            return None
        table = self._on(item.game, self.market.price_days[item.game] - timedelta(days=days))
        return table.get(item.id) if table else None

    def previous(self, item: Item | None) -> tuple[float | None, int]:
        """The trend in the newest archived guide before today's, and how many
        days back it is. Cardmarket sometimes skips a day (no guide dated
        2026-11-28), so day-1 alone would leave the short-term move blank.
        Looks back at most :data:`MAX_GAP_DAYS`, short of the 7-day figure,
        and per product: one with no trend in a guide falls back past it.

        Only an *absent* day is skipped. A guide that is there but unreadable
        (truncated ``.xz``) stops the search — falling back over it would pass
        a damaged archive off as Cardmarket skipping a day."""
        if item is None or item.game not in self.market.price_days:
            return None, 1
        today = self.market.price_days[item.game]
        gid = self.games.get(item.game)
        for gap in range(1, MAX_GAP_DAYS + 1):
            day = today - timedelta(days=gap)
            table = self._on(item.game, day)
            if table is None:
                if gid and cardmarket.snapshot_path(self.state_dir, day, f"price_guide_{gid}").exists():
                    return None, 1
                continue
            if item.id in table:
                return table[item.id], gap
        return None, 1


#: How far back the short-term change looks for a guide when Cardmarket skipped
#: days — under 7, so it never repeats the 7-day figure.
MAX_GAP_DAYS = 6


def member_cards(market: Market, ids: list[int], trends: _Trends) -> list[dict]:
    cards = []
    for pid in ids:
        item = market.item(pid)
        previous, gap = trends.previous(item)
        cards.append(
            build_card(
                pid,
                item,
                market.price(pid),
                trend_1d=previous,
                gap_days=gap,
                trend_7d=trends.before(item, 7),
                trend_30d=trends.before(item, 30),
            )
        )
    return cards


def dispatch_daily(
    conn,
    market: Market,
    bot,
    *,
    state_dir,
    category_id: str | None = None,
    games: dict[str, int] | None = None,
    sleep=time.sleep,
) -> DispatchReport:
    """Post today's cards to every member who has not had this price day yet."""
    games = cardmarket.GAMES if games is None else games
    trends = _Trends(state_dir, market, games)
    report = DispatchReport()

    for member in members_with_watches(conn):
        user_id, username = member["user_id"], member["username"]
        ids = watched(conn, user_id)
        day = member_day(market, ids)
        if day is None:
            continue
        if member["last_posted_day"] and member["last_posted_day"] >= day.isoformat():
            report.up_to_date += 1
            continue

        messages = build_messages(day, member_cards(market, ids, trends))
        outcome = _post_all(conn, bot, member, messages, category_id=category_id, sleep=sleep)
        if outcome == "ok":
            mark_posted(conn, user_id, day)
            report.posted.append(username)
            logger.info("watch: posted %d product(s) for %s (%s)", len(ids), username, day)
        else:
            report.failed[user_id] = outcome
            logger.warning("watch: post for %s failed (%s)", username, outcome)
    return report


def _post_all(conn, bot, member, messages, *, category_id, sleep=time.sleep) -> str:
    """Post a member's messages; ``"ok"`` once the first one is out.

    A channel that answers 404 to the first message was deleted: forget it,
    create a new one, and retry once. Follow-up messages are spaced by
    :data:`MESSAGE_PAUSE` to stay under the per-channel rate limit. After the first
    message is out the day counts as posted even if a later chunk fails —
    re-posting tomorrow beats posting the first ten cards twice today.
    """
    for attempt in (1, 2):
        channel_id = ensure_channel(conn, bot, member, category_id=category_id)
        if not channel_id:
            return "no channel"
        outcome, _ = bot.post_message(channel_id, **messages[0])
        if outcome == "missing" and attempt == 1:
            set_channel(conn, member["user_id"], None)
            member = get_member(conn, member["user_id"])
            continue
        if outcome != "ok":
            return outcome
        for extra in messages[1:]:
            sleep(MESSAGE_PAUSE)
            more, _ = bot.post_message(channel_id, **extra)
            if more != "ok":
                logger.warning(
                    "watch: a follow-up message for %s failed (%s)", member["username"], more
                )
        return "ok"
    return "missing"


def run_daily(config, *, state_dir=None, bot=None) -> DispatchReport | None:
    """The cron entry point (end of ``python -m scraper.cardmarket``). Costs
    nothing — no file read, no API call — until someone has watched something."""
    state_dir = Path(state_dir or config.STATE_DIR)
    path = db_path(state_dir)
    if not path.exists():
        return None
    if bot is None:
        token = getattr(config, "DISCORD_BOT_TOKEN", None)
        if not token:
            logger.warning("watch: DISCORD_BOT_TOKEN unset — daily price posts skipped")
            return None
        from .discord_bot import DiscordBot

        bot = DiscordBot(token)
    with closing(connect(path)) as conn:
        members = members_with_watches(conn)
        if not members:
            return None
        # A member's post day is never newer than the newest price guide, so
        # when everyone has had that day the catalogue need not be loaded
        # (~95k products, ~1.6 s) — the archive's other runs of the day cost
        # one directory listing and one SQLite read.
        newest = [
            cardmarket.latest_day(state_dir, f"price_guide_{gid}")
            for gid in cardmarket.GAMES.values()
        ]
        newest = max((d for d in newest if d), default=None)
        if newest is not None and all(
            m["last_posted_day"] and m["last_posted_day"] >= newest.isoformat() for m in members
        ):
            return DispatchReport(up_to_date=len(members))
        market = load_market(state_dir)
        if market is None:
            logger.warning("watch: no price guide archived yet — nothing to post")
            return None
        report = dispatch_daily(
            conn,
            market,
            bot,
            state_dir=state_dir,
            category_id=getattr(config, "DISCORD_WATCH_CATEGORY_ID", None),
        )
    logger.info(
        "watch: %d posted, %d up to date, %d failed",
        len(report.posted), report.up_to_date, len(report.failed),
    )
    return report


# --- CLI ---------------------------------------------------------------------


def main(argv=None) -> int:
    """``python -m scraper.watch [--register-commands | --post | --backup]``.

    With no argument it lists who watches what.
    """
    import argparse
    import sys

    import config

    from . import history
    from .log import setup_logging

    parser = argparse.ArgumentParser(description="Per-member Cardmarket price channels.")
    parser.add_argument("--register-commands", action="store_true",
                        help="register /watch, /unwatch, /watchlist in the Discord server")
    parser.add_argument("--post", action="store_true",
                        help="post the daily cards now (what the cardmarket cron does)")
    parser.add_argument("--backup", action="store_true",
                        help="write a dated copy into backups/ and prune old ones")
    args = parser.parse_args(argv)
    setup_logging(
        config.LOG_DIR,
        level=config.LOG_LEVEL,
        max_bytes=config.LOG_MAX_BYTES,
        backup_count=config.LOG_BACKUP_COUNT,
        console=sys.stderr.isatty(),
        filename="cardmarket.log",
    )
    path = db_path(config.STATE_DIR)

    if args.register_commands:
        from .discord_bot import DiscordBot

        token = getattr(config, "DISCORD_BOT_TOKEN", None)
        guild = getattr(config, "WEB_DISCORD_GUILD_ID", None)
        if not token or not guild:
            print("DISCORD_BOT_TOKEN et WEB_DISCORD_GUILD_ID sont nécessaires")
            return 1
        bot = DiscordBot(token)
        app = bot.application()
        if not app:
            print("impossible de lire l'application du bot (jeton invalide ?)")
            return 1
        done = bot.put_guild_commands(app["id"], guild, COMMANDS)
        if done is None:
            print("l'enregistrement des commandes a échoué (voir logs/cardmarket.log)")
            return 1
        base = (getattr(config, "WEB_BASE_URL", None) or "https://<site>").rstrip("/")
        print(f"{len(done)} commande(s) enregistrée(s) sur le serveur {guild}.")
        print(f"DISCORD_APP_PUBLIC_KEY={app.get('verify_key', '?')}")
        print(f"Interactions Endpoint URL : {base}/discord/interactions")
        return 0

    if args.post:
        report = run_daily(config)
        if report is None:
            print("rien à poster")
            return 0
        print(f"{len(report.posted)} posté(s), {report.up_to_date} à jour, "
              f"{len(report.failed)} échec(s) {report.failed or ''}")
        return 1 if report.failed else 0

    if args.backup:
        if not path.exists():
            print(f"rien à sauvegarder : {path} n'existe pas")
            return 1
        result = history.backup(path, Path(config.BASE_DIR) / "backups", prefix=BACKUP_PREFIX)
        print(f"copie : {result.path} ({result.size / 1024:.0f} Kio)")
        return 0

    if not path.exists():
        print("personne ne suit de produit pour l'instant")
        return 0
    with closing(connect(path)) as conn:
        for m in conn.execute("SELECT * FROM members ORDER BY created_at"):
            ids = watched(conn, m["user_id"])
            print(f"{m['username']} ({m['user_id']}) salon={m['channel_id'] or '—'} "
                  f"dernier envoi={m['last_posted_day'] or '—'} : {ids}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

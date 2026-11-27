"""``POST /discord/interactions``: the ``/watch`` slash commands.

The website serves these because it is the one long-lived process on the box
with a public URL (the Tailscale Funnel), and Discord delivers slash commands
by calling a URL. Everything the commands *do* lives in :mod:`scraper.watch`;
this file is the HTTP edge:

* **Authentication is the signature, not the session.** The path is in
  :data:`web.auth.OPEN_PATHS` because Discord's servers have no cookie; every
  body is checked against ``DISCORD_APP_PUBLIC_KEY`` (Ed25519, PyNaCl) before a
  byte of it is parsed, and a bad signature is a 401. Discord itself probes
  that refusal when the URL is saved in the developer portal.
* **Three seconds.** Discord drops an interaction not answered in 3 s, so
  nothing slow happens inline: the Cardmarket catalogue (~95k products, ~1.6 s
  to load and index) is kept warm in :class:`MarketCache`, and creating a new
  member's channel runs on a background thread after the reply has gone.
* **Only the configured server.** An interaction from any other guild (or a DM)
  is refused, so the bot being added elsewhere cannot fill this box's database.

Replies are *ephemeral* (only the caller sees them); the public output is the
member's channel. See ``docs/watch.md``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from scraper import cardmarket, watch

from .auth import DISCORD_INTERACTIONS_PATH, GUILD_ID

logger = logging.getLogger(__name__)

# Discord's interaction and response types.
PING = 1
APPLICATION_COMMAND = 2
AUTOCOMPLETE = 4
PONG = 1
CHANNEL_MESSAGE = 4
AUTOCOMPLETE_RESULT = 8
EPHEMERAL = 64

#: How far a request's signed timestamp may be from now, in seconds.
MAX_SKEW = 300


def verify(verify_key, signature: str, timestamp: str, body: bytes) -> bool:
    """Discord's request signature: Ed25519 over ``timestamp + body``."""
    from nacl.exceptions import BadSignatureError

    try:
        verify_key.verify(timestamp.encode() + body, bytes.fromhex(signature))
    except (BadSignatureError, ValueError, TypeError):
        return False
    return True


class MarketCache:
    """The newest :class:`scraper.watch.Market`, reloaded when the archive
    gains a newer file. The archive is re-listed at most every ``check_every``
    seconds, so a keystroke costs a dictionary lookup, not a directory scan.

    Only the **first** load runs inline (and at startup it runs on the warm-up
    thread). A reload after a new day lands runs on a background thread while
    the previous market keeps answering: ~1.6 s inside a member's request,
    with every other request queued behind the lock, is a Discord timeout. A
    load that raises (a damaged ``.xz``) keeps the previous market and is
    retried at the next check rather than switching ``/watch`` off.
    """

    def __init__(self, state_dir, *, check_every: float = 600, loader=None,
                 clock=time.monotonic, spawn=None):
        self.state_dir = Path(state_dir)
        self.check_every = check_every
        self.loader = loader or watch.load_market
        self.clock = clock
        self.spawn = spawn or _spawn
        self._lock = threading.Lock()
        self._market: watch.Market | None = None
        self._signature: tuple | None = None
        self._checked: float | None = None
        self._reloading = False

    def _current_signature(self) -> tuple:
        return tuple(
            cardmarket.latest_day(self.state_dir, src.name) for src in cardmarket.sources()
        )

    def _load(self, signature: tuple) -> None:
        try:
            market = self.loader(self.state_dir)
            if market is not None:
                market.search("")  # build the search index now, not on a keystroke
        except Exception:  # noqa: BLE001
            logger.exception("watch: loading the Cardmarket catalogue failed")
            with self._lock:
                self._reloading = False
                if self._market is None:
                    self._checked = None  # nothing to serve: retry on the next request
            return
        with self._lock:
            self._market, self._signature = market, signature
            self._reloading = False

    def get(self) -> watch.Market | None:
        with self._lock:
            now = self.clock()
            if self._checked is not None and now - self._checked < self.check_every:
                return self._market
            self._checked = now
            if self._reloading:
                return self._market
            signature = self._current_signature()
            if self._market is not None and signature == self._signature:
                return self._market
            self._reloading = True
            serving = self._market
        # Outside the lock: the load takes the lock to publish its result.
        if serving is not None:
            self.spawn(lambda: self._load(signature))
            return serving
        self._load(signature)  # nothing to serve meanwhile: load inline
        with self._lock:
            return self._market


def _spawn(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True, name="watch-channel").start()


@dataclass
class WatchContext:
    verify_key: object
    state_dir: Path
    market: MarketCache
    bot: object | None
    guild_id: str
    category_id: str | None = None
    limit: int = watch.MAX_PER_MEMBER
    spawn: Callable[[Callable[[], None]], None] = _spawn
    clock: Callable[[], float] = time.time
    _creating: set = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def db(self) -> Path:
        return watch.db_path(self.state_dir)


def from_config(config) -> WatchContext | None:
    """The context, or ``None`` (route not mounted) without a public key."""
    key = getattr(config, "DISCORD_APP_PUBLIC_KEY", None)
    state_dir = getattr(config, "STATE_DIR", None)
    if not key or not state_dir:
        return None
    from nacl.signing import VerifyKey

    try:
        verify_key = VerifyKey(bytes.fromhex(key.strip()))
    except Exception:  # noqa: BLE001 - a bad key must not stop the site
        logger.error("DISCORD_APP_PUBLIC_KEY is not a valid Ed25519 key — /watch disabled")
        return None
    token = getattr(config, "DISCORD_BOT_TOKEN", None)
    bot = None
    if token:
        from scraper.discord_bot import DiscordBot

        bot = DiscordBot(token)
    else:
        logger.warning("DISCORD_BOT_TOKEN unset — /watch cannot create channels")
    return WatchContext(
        verify_key=verify_key,
        state_dir=Path(state_dir),
        market=MarketCache(state_dir),
        bot=bot,
        guild_id=str(getattr(config, "WEB_DISCORD_GUILD_ID", None) or GUILD_ID),
        category_id=getattr(config, "DISCORD_WATCH_CATEGORY_ID", None) or None,
        limit=int(getattr(config, "WATCH_MAX_PRODUCTS", watch.MAX_PER_MEMBER)),
    )


def build_router(ctx: WatchContext) -> APIRouter:
    router = APIRouter()

    @router.post(DISCORD_INTERACTIONS_PATH)
    async def interactions(request: Request):
        body = await request.body()
        signature = request.headers.get("X-Signature-Ed25519", "")
        timestamp = request.headers.get("X-Signature-Timestamp", "")
        if not verify(ctx.verify_key, signature, timestamp, body):
            return Response("invalid request signature", status_code=401)
        # A captured body stays validly signed for ever; only its timestamp
        # ages. Refusing an old one is what stops a replayed /unwatch.
        try:
            age = abs(ctx.clock() - int(timestamp))
        except ValueError:
            age = None
        if age is None or age > MAX_SKEW:
            return Response("stale request timestamp", status_code=401)
        try:
            payload = json.loads(body)
        except ValueError:
            return Response("bad request", status_code=400)
        if not isinstance(payload, dict):
            return Response("bad request", status_code=400)
        return JSONResponse(await run_in_threadpool(handle, payload, ctx))

    return router


# --- the commands ------------------------------------------------------------


def reply(content: str, *, embeds: list[dict] | None = None) -> dict:
    data: dict = {"flags": EPHEMERAL, "allowed_mentions": {"parse": []}}
    if content:
        data["content"] = content
    if embeds:
        data["embeds"] = embeds
    return {"type": CHANNEL_MESSAGE, "data": data}


def choices(items: list[dict]) -> dict:
    return {"type": AUTOCOMPLETE_RESULT, "data": {"choices": items[: watch.MAX_CHOICES]}}


def _option(data: dict, name: str) -> str:
    for opt in data.get("options") or ():
        if isinstance(opt, dict) and opt.get("name") == name:
            return str(opt.get("value") or "")
    return ""


def handle(payload: dict, ctx: WatchContext) -> dict:
    """Answer one (already authenticated) interaction. Never raises: a failure
    is logged and answered, so the member sees a message rather than Discord's
    "the application did not respond"."""
    kind = payload.get("type")
    if kind == PING:
        return {"type": PONG}
    try:
        return _handle(payload, ctx, kind)
    except Exception:  # noqa: BLE001
        logger.exception("watch: interaction failed")
        if kind == AUTOCOMPLETE:
            return choices([])
        return reply("😕 Une erreur est survenue, réessaie dans un instant.")


def _handle(payload: dict, ctx: WatchContext, kind) -> dict:
    if str(payload.get("guild_id") or "") != ctx.guild_id:
        if kind == AUTOCOMPLETE:
            return choices([])
        return reply("Ces commandes ne fonctionnent que sur le serveur Discord du projet.")
    user = (payload.get("member") or {}).get("user") or {}
    user_id = str(user.get("id") or "")
    if not user_id:
        return reply("Membre introuvable.")
    username = str(user.get("global_name") or user.get("username") or user_id)
    data = payload.get("data") or {}
    command = data.get("name")
    value = _option(data, "produit")

    if kind == AUTOCOMPLETE:
        return _autocomplete(ctx, command, value, user_id)
    if kind == APPLICATION_COMMAND:
        if command == "watch":
            return _watch(ctx, user_id, username, value)
        if command == "unwatch":
            return _unwatch(ctx, user_id, value)
        if command == "watchlist":
            return _watchlist(ctx, user_id)
    return reply("Commande inconnue.")


def _watched_ids(ctx: WatchContext, user_id: str) -> list[int]:
    if not ctx.db.exists():
        return []
    with closing(watch.connect(ctx.db)) as conn:
        return watch.watched(conn, user_id)


def _name(market: watch.Market | None, pid: int) -> str:
    item = market.item(pid) if market else None
    return item.name if item else f"produit #{pid}"


def _autocomplete(ctx: WatchContext, command: str, value: str, user_id: str) -> dict:
    market = ctx.market.get()
    if command == "unwatch":
        # Newest watch first: with up to 50 products and 25 suggestions, an
        # empty field shows the latest half and typing reaches the rest.
        ids = list(reversed(_watched_ids(ctx, user_id)))
        typed = (value or "").strip().lstrip("#")
        out = []
        # A product Cardmarket dropped (or any, while the catalogue is still
        # loading) must stay removable — listed first, so the cut cannot drop it.
        for pid in ids:
            if (market is None or market.item(pid) is None) and (not typed or typed in str(pid)):
                out.append({"name": f"Produit inconnu #{pid}" if market else f"#{pid}",
                            "value": str(pid)})
        if market is not None:
            found = market.search(value, among=set(ids), limit=len(ids) or 1)
            if not watch.normalise(value):
                rank = {pid: i for i, pid in enumerate(ids)}
                found.sort(key=lambda it: rank.get(it.id, 0))
            out += [
                {"name": watch.choice_label(it, market.price(it.id)), "value": str(it.id)}
                for it in found
            ]
        return choices(out)
    if market is None:
        return choices([])
    return choices(
        [
            {"name": watch.choice_label(it, market.price(it.id)), "value": str(it.id)}
            for it in market.search(value)
        ]
    )


def _resolve(market: watch.Market, value: str, among: set[int] | None = None) -> int | str:
    """The product a typed value names, or a French error message.

    Picking from the autocomplete list sends the id; typing and pressing enter
    sends the text, which is accepted only when it names one product."""
    raw = (value or "").strip()
    digits = raw.lstrip("#")
    if digits.isdigit():
        pid = int(digits)
        if among is not None:
            return pid if pid in among else f"Tu ne suis pas le produit #{pid}."
        if market.item(pid) is not None or market.price(pid) is not None:
            return pid
        return f"Aucun produit Cardmarket ne porte le numéro {pid}."
    if not raw:
        return "Indique un produit."
    found = market.search(raw, among=among, limit=2)
    if not found:
        return (
            f"Aucun produit ne correspond à « {raw} ». Les noms sont ceux de "
            "Cardmarket, en anglais : choisis dans la liste proposée en tapant."
        )
    if len(found) == 1 or (
        watch.normalise(found[0].name) == watch.normalise(raw)
        and watch.normalise(found[1].name) != watch.normalise(raw)
    ):
        return found[0].id
    return f"Plusieurs produits correspondent à « {raw} » : choisis-en un dans la liste proposée."


def _create_channel_later(ctx: WatchContext, user_id: str) -> None:
    """Create the member's channel after the reply (it is two Discord calls,
    which do not fit inside the 3 s budget reliably). Single-flight per member,
    so two quick ``/watch`` cannot create two channels."""
    if ctx.bot is None:
        return
    with ctx._lock:
        if user_id in ctx._creating:
            return
        ctx._creating.add(user_id)

    def work() -> None:
        try:
            with closing(watch.connect(ctx.db)) as conn:
                member = watch.get_member(conn, user_id)
                if member is not None:
                    watch.ensure_channel(conn, ctx.bot, member, category_id=ctx.category_id)
        except Exception:  # noqa: BLE001
            logger.exception("watch: channel creation failed for %s", user_id)
        finally:
            with ctx._lock:
                ctx._creating.discard(user_id)

    ctx.spawn(work)


def _watch(ctx: WatchContext, user_id: str, username: str, value: str) -> dict:
    market = ctx.market.get()
    if market is None:
        return reply("Les prix Cardmarket ne sont pas encore disponibles, réessaie plus tard.")
    pid = _resolve(market, value)
    if isinstance(pid, str):
        return reply(pid)

    with closing(watch.connect(ctx.db)) as conn:
        outcome = watch.add_watch(
            conn, user_id=user_id, username=username, guild_id=ctx.guild_id,
            id_product=pid, limit=ctx.limit,
        )
        member = watch.get_member(conn, user_id)
        count = len(watch.watched(conn, user_id))
    if outcome == "full":
        return reply(
            f"Ta liste est pleine ({ctx.limit} produits). Retires-en un avec `/unwatch`."
        )

    channel = watch.channel_of(member)
    if channel:
        where = f"Les prix sont postés chaque jour dans <#{channel}>."
    elif ctx.bot is not None:
        _create_channel_later(ctx, user_id)
        where = (
            f"Ton salon **#{watch.channel_name(username, user_id)}** est en cours de "
            "création ; les prix y seront postés chaque jour."
        )
    else:
        where = "Ton salon sera créé au prochain envoi des prix."

    item = market.item(pid)
    card = watch.build_card(pid, item, market.price(pid), changes=False)
    name = _name(market, pid)
    if outcome == "already":
        return reply(f"Tu suis déjà **{name}**. {where}", embeds=[card])
    return reply(
        f"✅ **{name}** ajouté à ta liste ({count}/{ctx.limit}). {where}", embeds=[card]
    )


def _unwatch(ctx: WatchContext, user_id: str, value: str) -> dict:
    ids = _watched_ids(ctx, user_id)
    if not ids:
        return reply("Tu ne suis aucun produit.")
    market = ctx.market.get()
    if market is None:
        digits = (value or "").strip().lstrip("#")
        pid: int | str = int(digits) if digits.isdigit() and int(digits) in ids else (
            "Choisis le produit dans la liste proposée."
        )
    else:
        pid = _resolve(market, value, among=set(ids))
    if isinstance(pid, str):
        return reply(pid)
    with closing(watch.connect(ctx.db)) as conn:
        watch.remove_watch(conn, user_id=user_id, id_product=pid)
        left = len(watch.watched(conn, user_id))
    return reply(f"🗑️ **{_name(market, pid)}** retiré de ta liste ({left} restant{'s' if left > 1 else ''}).")


def _watchlist(ctx: WatchContext, user_id: str) -> dict:
    ids = _watched_ids(ctx, user_id)
    if not ids:
        return reply("Tu ne suis aucun produit. Ajoutes-en un avec `/watch`.")
    market = ctx.market.get()
    lines = []
    for pid in ids:
        price = market.price(pid) if market else None
        trend = watch.format_eur(price.trend if price else None)
        lines.append(f"• **{_short_escaped(_name(market, pid))}** — {trend} · #{pid}")
    with closing(watch.connect(ctx.db)) as conn:
        member = watch.get_member(conn, user_id)
    channel = watch.channel_of(member)
    # Several cards of WATCHLIST_LINES lines: one card's text stops at 4,096
    # characters and a message's cards at 6,000 together, so 50 full-length
    # names in one card would be cut off. Names are shortened for the same sum.
    chunks = [lines[i: i + WATCHLIST_LINES] for i in range(0, len(lines), WATCHLIST_LINES)]
    footer = f"\n\nEnvois quotidiens dans <#{channel}>." if channel else ""
    title = f"Tes produits suivis ({len(ids)}/{ctx.limit})"
    # A guard, not the layout: should the cap be raised past what the constants
    # were sized for, each card is clamped to its share of the 6,000 rather
    # than the reply being refused outright ("interaction failed").
    budget = min(4096, (6000 - len(title)) // len(chunks))
    embeds = []
    for i, chunk in enumerate(chunks):
        tail = footer if i == len(chunks) - 1 else ""
        text = "\n".join(chunk)
        if len(text) + len(tail) > budget:
            text = text[: budget - len(tail) - 1] + "…"
        embeds.append({"description": text + tail, "color": watch.COLOR_FLAT})
    embeds[0]["title"] = title
    return reply("", embeds=embeds)


#: ``/watchlist`` layout: lines per card, and the longest name shown in full —
#: measured *after* markdown escaping, which can double a name. 50 lines of a
#: 60-character name plus ~32 of price and id stay under Discord's 6,000.
WATCHLIST_LINES = 25
WATCHLIST_NAME_CHARS = 60


def _short_escaped(name: str) -> str:
    """``name`` markdown-escaped and cut to :data:`WATCHLIST_NAME_CHARS`
    characters, never between a backslash and the character it escapes."""
    out, size = [], 0
    for ch in name:
        piece = watch.escape_markdown(ch)
        if size + len(piece) > WATCHLIST_NAME_CHARS - 1 and size + len(piece) < len(
            watch.escape_markdown(name)
        ):
            return "".join(out) + "…"
        out.append(piece)
        size += len(piece)
    return "".join(out)

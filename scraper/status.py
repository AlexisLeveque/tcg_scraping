"""The transparency channel: a live status board plus the tracked-keyword list.

This is the *always-on* counterpart to :mod:`scraper.alarm`. The alarm channel
speaks only when something breaks and is deliberately quiet otherwise; this one
answers "what is being scraped right now, and what am I looking for?" at any
moment, without reading a log.

It maintains exactly **two** messages in one channel, edited in place forever
rather than re-posted:

1. **Site status** — every registered scraper, 🟢 healthy / 🔒 closed by its
   owner / 🔴 failing / ⚪ disabled, with what it found on the last run and how
   long ago that was.
2. **Tracked keywords** — the general keyword gate, the exclusions, and the
   by-name watchlist that feeds the curated deal channels.

Typing a keyword into the channel adds it to message 2 and deletes what you
typed (see :mod:`scraper.control`), so the channel always settles back to those
two messages.

Two design choices keep this cheap enough to run 288×/day:

* **Relative timestamps are rendered by Discord**, not by us (``<t:epoch:R>``).
  The client shows "il y a 3 minutes" and keeps counting on its own, so a
  healthy site produces byte-identical text run after run.
* **We only PATCH when that text actually changed.** A steady-state run makes
  exactly one API call (reading the channel) and zero writes.

Best-effort throughout: any failure is logged and swallowed, and state is only
advanced for work that actually succeeded, so the next run retries.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from .control import Command, CommandError, apply_command, parse_command
from .deal_alert import COUNT_TYPES
from .deals import format_price
from .discord_bot import DiscordBot
from .models import Game
from .watchlist import WatchRule, save_watchlist

logger = logging.getLogger(__name__)

_STATE_FILE = ".status.json"

BLUE = 0x3498DB
GREEN = 0x2ECC71
RED = 0xE74C3C

GAME_LABELS: dict[Game, str] = {
    Game.POKEMON: "Pokémon",
    Game.ONE_PIECE: "One Piece",
}


# --- per-site status state -------------------------------------------------

def update_state(
    state: dict,
    reports: list,
    enabled: list[str],
    *,
    closed: Iterable[str] = (),
    now: datetime | None = None,
) -> dict:
    """Fold this run's per-site reports into the persisted status state.

    Pure (returns a new dict) so it can be tested without touching disk or
    Discord. ``reports`` are :class:`scraper.runner.SiteReport`s.

    ``closed`` names the sites that raised
    :class:`~scraper.base.SiteClosed` this run. The site answered and said it is
    shut, which ends any outage on record, so the failure fields are cleared —
    without this a failure just before a closure stays red until the shop
    reopens. ``fetched``/``tracked`` and ``last_success`` are kept: a closed run
    saw no catalogue, so it says nothing about them. Any real report replaces the
    whole entry, which is what drops the closed marker again.
    """
    now = now or datetime.now(timezone.utc)
    sites = dict(state.get("sites") or {})

    for report in reports:
        prev = sites.get(report.site) or {}
        ok = report.error is None
        entry = {
            "ok": ok,
            "last_run": now.isoformat(),
            "fetched": report.fetched,
            "tracked": report.tracked,
            "events": report.events,
            # Keep the last *successful* run's timestamp across a failure, so a
            # broken site can show how long it's been down rather than resetting
            # its clock every run.
            "last_success": now.isoformat() if ok else prev.get("last_success"),
            "last_error": None if ok else report.error,
            "consecutive_failures": 0 if ok else int(prev.get("consecutive_failures") or 0) + 1,
        }
        if not ok:
            entry["failing_since"] = prev.get("failing_since") or now.isoformat()
            # One timeout does not reopen a shop: if it is still shut next run,
            # the board should not claim it only just closed.
            if prev.get("closed_since"):
                entry["closed_since"] = prev["closed_since"]
        sites[report.site] = entry

    for site in closed:
        prev = sites.get(site) or {}
        entry = {
            **prev,
            "ok": True,
            "closed": True,
            # Stable across runs, so a shut shop costs the board no edit.
            "closed_since": prev.get("closed_since") or now.isoformat(),
            "last_error": None,
            "consecutive_failures": 0,
        }
        entry.pop("failing_since", None)
        sites[site] = entry

    return {**state, "sites": sites, "enabled": list(enabled)}


# --- rendering -------------------------------------------------------------

def _ts(iso: str | None) -> str:
    """Discord relative-timestamp markup, rendered client-side.

    Using ``<t:epoch:R>`` instead of formatting "il y a 3 min" ourselves is what
    lets a healthy site render identical text on every run — so the dashboard
    needs no edit at all while nothing changes, yet still reads as live.
    """
    if not iso:
        return "jamais"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return "?"
    if not dt.tzinfo:
        dt = dt.replace(tzinfo=timezone.utc)
    return f"<t:{int(dt.timestamp())}:R>"


def render_sites_embed(state: dict, registered: list[str], enabled: list[str]) -> dict:
    """Build the site-status embed from persisted state.

    Sites appear in three groups: failing first (that's what you open the channel
    for), then healthy, then registered-but-disabled. Within each group they are
    ordered alphabetically by name, so a site is easy to find at a glance.
    """
    sites = state.get("sites") or {}
    enabled_set = set(enabled)

    failing, healthy = [], []
    for name in sorted(enabled):
        entry = sites.get(name)
        if not entry:
            healthy.append(f"⚪ **{name}** — pas encore exécuté")
            continue
        if entry.get("closed"):
            healthy.append(
                f"🔒 **{name}** — boutique fermée {_ts(entry.get('closed_since'))}"
            )
        elif entry.get("ok"):
            healthy.append(
                f"🟢 **{name}** — {entry.get('fetched', 0)} vus / "
                f"{entry.get('tracked', 0)} suivis · {_ts(entry.get('last_run'))}"
            )
        else:
            error = (entry.get("last_error") or "").strip().replace("`", "'")
            failing.append(
                f"🔴 **{name}** — {entry.get('consecutive_failures', 0)} échec(s) "
                f"d'affilée, depuis {_ts(entry.get('failing_since'))}\n"
                f"　└ dernier succès : {_ts(entry.get('last_success'))}\n"
                f"　└ `{error[:180] or 'erreur inconnue'}`"
            )

    disabled = [f"⚫ **{n}** — désactivé" for n in sorted(registered) if n not in enabled_set]

    lines: list[str] = []
    if failing:
        lines.append("__**En échec**__")
        lines.extend(failing)
        lines.append("")
    if healthy:
        lines.append("__**Opérationnels**__")
        lines.extend(healthy)
    if disabled:
        lines.append("")
        lines.append("__**Désactivés**__")
        lines.extend(disabled)

    ok_count = sum(1 for n in enabled if (sites.get(n) or {}).get("ok"))
    total = len(enabled)
    color = GREEN if failing == [] and total else RED if failing else BLUE

    return {
        "title": f"📡 État des sites — {ok_count}/{total} opérationnels",
        "description": "\n".join(lines)[:4096] or "Aucun site configuré.",
        "color": color,
        "footer": {"text": "Mis à jour automatiquement à chaque run (~5 min)"},
    }


# French labels for the deal-rule product types (config.DEAL_ALERT_RULES keys).
TYPE_LABELS: dict[str, str] = {
    "display": "Display",
    "etb": "Coffret dresseur d'élite (ETB)",
    "upc": "Ultra Premium Collection (UPC)",
    "booster6": "Bundle 6 boosters",
    "duopack": "Double pack (2 boosters)",
}


def _boosters_for(
    game: Game,
    kind: str,
    pack_defaults: list[tuple[Game, list[str], int]],
) -> int | None:
    """Booster count for a deal-rule type, so a cap can be shown per booster.

    Fixed-size types carry their count in the rule name itself; the rest are
    looked up in ``DEAL_PACK_DEFAULTS`` by game + type keyword, which is the
    same table the per-booster line in an alert uses. Returns ``None`` when the
    type has no meaningful count (a UPC is one sealed box, not a pack).
    """
    fixed = COUNT_TYPES.get(kind)
    if fixed is not None:
        return fixed
    for rule_game, keywords, count in pack_defaults:
        if rule_game is game and kind in keywords:
            return count
    return None


def _cap(amount: float) -> str:
    """Format a rule's max price with a French decimal comma ("65,5 €").

    Trailing zeros are dropped (``:g``) to match how the watchlist rules above
    render their own caps; the per-booster figures beside them go through
    :func:`scraper.deals.format_price` instead, so they read exactly like the
    price/booster line in an alert.
    """
    return f"{f'{amount:g}'.replace('.', ',')} €"


def _deal_rule_lines(
    deal_rules: dict[Game, list[tuple[str, float | None]]],
    pack_defaults: list[tuple[Game, list[str], int]],
) -> list[str]:
    """Render the type-based curated-deal rules, one block per game.

    Each cap is shown with its per-booster equivalent, because that is what makes
    the rules comparable to each other and to the 🔥 threshold — a 210 € cap on a
    36-booster display and a 160 € cap on a 24-booster one look similar as round
    numbers but are 5,83 € and 6,67 € per booster.
    """
    lines: list[str] = []
    for game, rules in deal_rules.items():
        if not rules:
            continue
        lines.append(f"**{GAME_LABELS.get(game, game.value)}**")
        for kind, max_price in rules:
            label = TYPE_LABELS.get(kind, kind)
            if max_price is None:
                lines.append(f"• {label} — _à tout prix_")
                continue
            count = _boosters_for(game, kind, pack_defaults)
            per = (
                f" _({format_price(max_price / count, 'EUR')}/booster)_"
                if count
                else ""
            )
            lines.append(f"• {label} — < {_cap(max_price)}{per}")
    return lines


def _rule_line(rule: WatchRule) -> str:
    bits = []
    if rule.game:
        bits.append(GAME_LABELS.get(rule.game, rule.game.value))
    if rule.max_price is not None:
        bits.append(f"< {rule.max_price:g}")
    if rule.language == "fr":
        bits.append("🇫🇷 FR")
    suffix = f" — {' · '.join(bits)}" if bits else ""
    return f"• `{rule.keyword}`{suffix}"


def render_keywords_embed(
    keywords: list[str],
    excluded: list[str],
    rules: list[WatchRule],
    deal_rules: dict[Game, list[tuple[str, float | None]]] | None = None,
    pack_defaults: list[tuple[Game, list[str], int]] | None = None,
    thresholds: dict[str, float] | None = None,
) -> dict:
    """Build the tracked-keyword embed, including the how-to for editing it.

    The deal-rule arguments are optional: passing none simply omits that section,
    so the embed still renders against a config that predates them.
    """
    lines = [
        "__**Mots-clés suivis**__ (tout produit qui en contient un est pisté)",
        " · ".join(f"`{k}`" for k in keywords) or "—",
        "",
        "__**Mots-clés exclus**__",
        " · ".join(f"`{k}`" for k in excluded) or "—",
        "",
        f"__**Liste de surveillance**__ ({len(rules)}) → salons 🔥 bons plans",
    ]
    if rules:
        lines.extend(_rule_line(r) for r in rules)
    else:
        lines.append("_(vide)_")

    if deal_rules:
        lines.extend(["", "__**Règles d'alerte dans Hot deals**__ (produits FR commandables bon prix)"])
        lines.extend(_deal_rule_lines(deal_rules, pack_defaults or []))

    lines.extend(
        [
            "",
            "**Pour ajouter** : écrivez le mot-clé dans ce salon.",
            "```dracaufeu ex",
            "coffret dresseur d'elite, max 65",
            "illustration box, one piece, fr```",
            "Options après une virgule : `max 65` · `pokemon` / `one piece` · `fr`.",
            "**Pour retirer** : `-dracaufeu ex`",
            "_Votre message est supprimé une fois pris en compte "
            "(❌ = incompris, il reste affiché)._",
        ]
    )
    return {
        "title": "🔎 Ce qui est recherché",
        "description": "\n".join(lines)[:4096],
        "color": BLUE,
        "footer": {"text": "Modifiable directement depuis ce salon"},
    }


# --- channel sync ----------------------------------------------------------

def _handle_commands(
    bot: DiscordBot,
    channel_id: str,
    messages: list[dict],
    rules: list[WatchRule],
) -> tuple[list[WatchRule], bool, str | None]:
    """Apply the owner's messages to ``rules``.

    Returns ``(rules, changed, cursor)`` where ``cursor`` is the id of the last
    message we successfully dealt with. A message that fails to parse gets a ❌
    and is left in place — deleting it would hide the typo, and the whole point
    of this channel is that what you see is what's configured.
    """
    changed = False
    cursor: str | None = None

    for msg in messages:
        msg_id = msg.get("id")
        # Skip our own dashboard messages and anything from another bot/webhook.
        if (msg.get("author") or {}).get("bot"):
            cursor = msg_id
            continue
        content = (msg.get("content") or "").strip()
        if not content:
            # An attachment-only post (a screenshot of a product, say) isn't a
            # command; leave it alone rather than guessing.
            cursor = msg_id
            continue

        try:
            command: Command = parse_command(content)
            rules = apply_command(rules, command)
        except CommandError as exc:
            logger.info("Status channel: ignoring %r — %s", content, exc)
            bot.add_reaction(channel_id, msg_id, "❌")
            cursor = msg_id
            continue

        changed = True
        logger.info(
            "Status channel: %s watchlist keyword %r",
            "removed" if command.action == "remove" else "added",
            command.rule.keyword,
        )
        # Advance the cursor whether or not the delete succeeds. The command's
        # effect is persisted below either way, so re-reading this message next
        # run would re-apply it — and that is NOT harmless: if the owner has
        # since re-added a keyword this message removed, replaying it would undo
        # their change. A message we couldn't delete simply stays visible.
        if not bot.delete_message(channel_id, msg_id):
            logger.warning(
                "Could not delete message %s (missing 'Manage Messages'?) — "
                "it stays in the channel but has been applied",
                msg_id,
            )
        cursor = msg_id

    return rules, changed, cursor


def _sync_message(
    bot: DiscordBot,
    channel_id: str,
    state: dict,
    key: str,
    embed: dict,
) -> None:
    """Create-or-edit one of the two managed messages, skipping no-op edits."""
    messages = dict(state.get("messages") or {})
    rendered = dict(state.get("rendered") or {})
    body = json.dumps(embed, sort_keys=True, ensure_ascii=False)
    message_id = messages.get(key)

    if message_id:
        if rendered.get(key) == body:
            return  # nothing changed — no API call at all
        result = bot.edit_message(channel_id, message_id, embeds=[embed])
        if result == "ok":
            rendered[key] = body
        elif result == "missing":
            # Genuinely gone (deleted by hand) — drop the id so it is recreated
            # on the next run.
            logger.warning("Status message %r no longer exists — will recreate", key)
            messages.pop(key, None)
            rendered.pop(key, None)
        else:
            # Transient (rate limit, network, 5xx). KEEP the id: recreating here
            # would leave the still-existing message orphaned and stale, and the
            # channel would grow a new dashboard on every such blip.
            logger.warning("Status message %r could not be edited — retrying next run", key)
    else:
        new_id = bot.create_message(channel_id, embeds=[embed])
        if new_id:
            messages[key] = new_id
            rendered[key] = body

    state["messages"] = messages
    state["rendered"] = rendered


def sync(
    reports: list,
    config,
    *,
    closed: Iterable[str] = (),
    bot: DiscordBot | None = None,
) -> None:
    """Read the channel, apply any keyword commands, refresh both messages.

    Called once per run from the CLI. Never raises: the caller wraps it too, but
    a status-channel problem must never cost us a product alert.
    """
    token = getattr(config, "DISCORD_BOT_TOKEN", None)
    channel_id = getattr(config, "DISCORD_STATUS_CHANNEL_ID", None)
    if not token or not channel_id:
        return

    bot = bot or DiscordBot(token)
    state = _load(config.STATE_DIR)

    from .registry import all_scrapers  # local: avoids importing sites at module load

    registered = sorted(all_scrapers())
    enabled = list(config.SITES)
    state = update_state(state, reports, enabled, closed=closed)

    # 1. Read what the owner typed since last run and apply it.
    rules = list(config.WATCHLIST)
    messages = bot.fetch_messages(channel_id, after=state.get("cursor"))
    if messages is None:
        # Couldn't read the channel: leave the cursor untouched so nothing is
        # skipped, and still refresh the dashboards below.
        logger.debug("Status channel unreadable this run — dashboards only")
    elif not state.get("bootstrapped"):
        # FIRST EVER SYNC. There is no cursor yet, so the fetch just returned
        # whatever history the channel already had — conversation, notes,
        # anything. Executing that as commands would delete the owner's messages
        # and turn each line into a watchlist keyword. Adopt the channel as-is
        # instead: remember where we came in, and only act on what's typed from
        # now on.
        if messages:
            state["cursor"] = messages[-1]["id"]
            logger.info(
                "Status channel: first sync — ignoring %d pre-existing message(s)",
                len(messages),
            )
        state["bootstrapped"] = True
    else:
        rules, changed, cursor = _handle_commands(bot, channel_id, messages, rules)
        if cursor:
            state["cursor"] = cursor
        if changed:
            save_watchlist(config.WATCHLIST_FILE, rules)

    # 2. Refresh both dashboards (order matters: keywords stays the last message,
    #    directly above where the owner types).
    _sync_message(
        bot, channel_id, state, "sites",
        render_sites_embed(state, registered, enabled),
    )
    _sync_message(
        bot, channel_id, state, "keywords",
        render_keywords_embed(
            config.KEYWORDS,
            config.EXCLUDE_KEYWORDS,
            rules,
            getattr(config, "DEAL_ALERT_RULES", None),
            getattr(config, "DEAL_PACK_DEFAULTS", None),
            getattr(config, "GREAT_DEAL_THRESHOLD", None),
        ),
    )

    _save(config.STATE_DIR, state)


# --- state persistence -----------------------------------------------------

def _load(state_dir: Path) -> dict:
    path = Path(state_dir) / _STATE_FILE
    if not path.exists():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        # Same stance as the alarm state: a corrupt file isn't worth failing a
        # run over. Worst case we re-post the two messages once.
        logger.warning("Status state at %s unreadable — starting fresh", path)
        return {}


def _save(state_dir: Path, state: dict) -> None:
    path = Path(state_dir) / _STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace is atomic
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("Could not write status state %s: %s", path, exc)

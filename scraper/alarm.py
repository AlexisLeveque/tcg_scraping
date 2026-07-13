"""Operational alarms: alert a dedicated Discord channel when the *scraper
itself* breaks — a site's ``fetch()`` raises, or the whole run crashes — as
opposed to the product alerts other channels carry.

Two things make this safe to run under the 5-min cron:

* **Best-effort.** Sending an alarm never raises: a failed webhook is logged
  and swallowed, so the alarm path can't turn a working run into a failed one.
* **Throttled.** A persistently-broken site (e.g. an IP-level block that 403s
  every run) would otherwise alarm 288×/day. We remember each site's last
  alarm in ``state/.alarms.json`` and re-alert the *same* error at most once
  per ``throttle_hours``; a *new* or *changed* error alarms immediately, and a
  site that starts succeeding again sends a one-off "rétabli" notice.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .notify.discord import send_embeds

logger = logging.getLogger(__name__)

RED = 0xE74C3C    # site failure / crash
GREEN = 0x2ECC71  # recovery

USERNAME = "TCG Watch • Alarme"
_STATE_FILE = ".alarms.json"

# Tokens that vary run-to-run within the *same* failure (timeout seconds, ports,
# retry counts, URLs carrying a nonce). Stripped before comparing two error
# messages so a message that only differs in these still counts as one error —
# otherwise the throttle never engages and the site alarms every run.
_VOLATILE = re.compile(r"https?://\S+|\d+")


def _signature(msg: str) -> str:
    """Stable throttle key for an error message: drop volatile tokens, collapse
    whitespace, and cap length. Two messages with the same signature are the
    'same error' for throttling; a different signature alarms immediately."""
    return " ".join(_VOLATILE.sub("", msg).split())[:200]


def post(
    webhook_url: str | None,
    *,
    title: str,
    description: str = "",
    color: int = RED,
    fields: list[dict] | None = None,
) -> bool:
    """Send one alarm embed. Best-effort: returns True on success, else logs
    and returns False — it never raises, so callers can't be broken by it."""
    if not webhook_url:
        return False
    embed: dict = {
        "title": title[:256],
        "description": description[:4096],
        "color": color,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if fields:
        embed["fields"] = fields
    try:
        send_embeds(webhook_url, USERNAME, [embed])
        return True
    except Exception:
        logger.exception("Failed to send alarm to Discord")
        return False


def dispatch(
    errors: dict[str, str],
    ran_sites: list[str],
    webhook_url: str | None,
    state_dir: Path,
    *,
    throttle_hours: float,
) -> None:
    """Emit throttled failure alarms for ``errors`` and recovery notices for
    sites that were failing but ran cleanly this time.

    ``errors`` maps site name -> message (from ``RunResult.errors``);
    ``ran_sites`` is every site actually attempted this run (needed to tell a
    recovery apart from a site that simply wasn't run)."""
    if not webhook_url:
        return

    tracked = _load(state_dir)
    now = datetime.now(timezone.utc)
    window = timedelta(hours=throttle_hours)

    for site, msg in errors.items():
        prev = tracked.get(site)
        sig = _signature(msg)
        if prev and prev.get("signature") == sig:
            last = _parse(prev.get("last_alerted"))
            if last is not None and now - last < window:
                continue  # same error, still inside the throttle window
            first_seen = prev.get("first_seen") or now.isoformat()
        else:
            first_seen = now.isoformat()  # new site, or its error changed

        since = _parse(first_seen) or now
        sent = post(
            webhook_url,
            title=f"🚨 {site} en échec",
            description=f"```{msg[:1500]}```",
            color=RED,
            fields=[
                {"name": "Site", "value": site, "inline": True},
                {"name": "Depuis", "value": _fmt(since), "inline": True},
            ],
        )
        # Only record the alarm as delivered if it actually went out. A failed
        # send (Discord/network down) must NOT start the throttle window, or the
        # site would stay silent for `throttle_hours` — exactly when we needed
        # the alert. Leaving `tracked` untouched retries on the next run.
        if sent:
            tracked[site] = {
                "error": msg,
                "signature": sig,
                "first_seen": first_seen,
                "last_alerted": now.isoformat(),
            }

    # Recovery: a tracked site that ran this time and no longer errors. Forget
    # it only once the "rétabli" notice is delivered, so a failed send retries
    # instead of dropping the recovery silently.
    ran = set(ran_sites)
    for site in list(tracked):
        if site in ran and site not in errors:
            since = _parse(tracked[site].get("first_seen"))
            sent = post(
                webhook_url,
                title=f"✅ {site} rétabli",
                description=f"Le scraping de **{site}** fonctionne à nouveau.",
                color=GREEN,
                fields=(
                    [{"name": "En échec depuis", "value": _fmt(since), "inline": True}]
                    if since
                    else None
                ),
            )
            if sent:
                tracked.pop(site)

    _save(state_dir, tracked)


# --- helpers ---------------------------------------------------------------

def _fmt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _load(state_dir: Path) -> dict[str, dict]:
    path = Path(state_dir) / _STATE_FILE
    if not path.exists():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        # Corrupt/unreadable alarm state is not worth failing over — start
        # fresh (worst case: one duplicate alarm after the reset).
        logger.warning("Alarm state at %s unreadable — starting fresh", path)
        return {}


def _save(state_dir: Path, tracked: dict[str, dict]) -> None:
    path = Path(state_dir) / _STATE_FILE
    tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace is atomic
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tracked, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)

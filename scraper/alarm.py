"""Operational alarms: alert a dedicated Discord channel when the *scraper
itself* breaks — a site's ``fetch()`` raises, or the whole run crashes — as
opposed to the product alerts other channels carry.

Three things make this safe to run under the 5-min cron:

* **Best-effort.** Sending an alarm never raises: a failed webhook is logged
  and swallowed, so the alarm path can't turn a working run into a failed one.
* **Debounced.** Retailer sites blip constantly (a timeout, a 5xx, a slow
  CDN, a WAF that sulks for an hour) and recover on their own. A site must
  have been failing *continuously* for ``min_failing_hours`` before it alarms
  at all — measured in time, not runs, so a site fetched every 30 min or only
  in office hours is held to the same bar as a 5-min one. A streak that ends
  before that is forgotten silently when the next run succeeds, with no
  "rétabli" either: nobody was told it was down.
* **Throttled.** A persistently-broken site (e.g. an IP-level block that 403s
  every run) would otherwise alarm 288×/day. We remember each site's last
  alarm in ``state/.alarms.json`` and re-alert at most once per
  ``throttle_hours`` *per outage* — a change of error message mid-outage
  (timeout one run, 503 the next) is the same outage, not a new one. A site
  that starts succeeding again sends a one-off "rétabli" notice — but only if
  it had actually alarmed.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .notify.discord import send_embeds

logger = logging.getLogger(__name__)

RED = 0xE74C3C    # site failure / crash
GREEN = 0x2ECC71  # recovery

USERNAME = "TCG Watch • Alarme"
_STATE_FILE = ".alarms.json"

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
    min_failing_hours: float = 0.0,
    now: datetime | None = None,
) -> None:
    """Emit debounced+throttled failure alarms for ``errors`` and recovery
    notices for sites that were failing but ran cleanly this time.

    ``errors`` maps site name -> message (from ``RunResult.errors``);
    ``ran_sites`` is every site actually attempted this run (needed to tell a
    recovery apart from a site that simply wasn't run).

    ``min_failing_hours`` is how long a site must have been failing without a
    single successful run in between before it alarms (0 = alarm on the first
    failure). The streak is about the *site*, not the message: two different
    errors back to back are still one outage."""
    if not webhook_url:
        return

    tracked = _load(state_dir)
    now = now or datetime.now(timezone.utc)
    window = timedelta(hours=throttle_hours)
    threshold = timedelta(hours=max(0.0, min_failing_hours))

    for site, msg in errors.items():
        prev = tracked.get(site) or {}
        # A streak is only "continuous" while failures keep being observed. A
        # previous failure older than the debounce itself (box off, cron paused,
        # a site outside its active hours) proves nothing about the time in
        # between, so it starts a fresh outage rather than letting two isolated
        # blips days apart add up to "down for 6 hours".
        last_failed = _parse(prev.get("last_failed"))
        if last_failed is not None and threshold and now - last_failed > threshold:
            prev = {}
        failures = int(prev.get("failures") or 0) + 1
        first_seen = prev.get("first_seen") or now.isoformat()
        last_alerted = prev.get("last_alerted")

        entry = {
            "error": msg,
            "first_seen": first_seen,
            "last_failed": now.isoformat(),
            "failures": failures,
            "last_alerted": last_alerted,
        }
        # Persist the streak before deciding — that's what makes the debounce
        # work at all, and a run that stays below the threshold records nothing
        # else.
        tracked[site] = entry

        since = _parse(first_seen) or now
        if now - since < threshold:
            continue  # not (yet) a real outage — it may well come back alone

        last = _parse(last_alerted)
        if last is not None and now - last < window:
            continue  # already alarmed about this outage, inside the window

        sent = post(
            webhook_url,
            title=f"🚨 {site} en échec",
            description=f"```{msg[:1500]}```",
            color=RED,
            fields=[
                {"name": "Site", "value": site, "inline": True},
                {"name": "Depuis", "value": _fmt(since), "inline": True},
                {"name": "Échecs consécutifs", "value": str(failures), "inline": True},
            ],
        )
        # Only record the alarm as delivered if it actually went out. A failed
        # send (Discord/network down) must NOT start the throttle window, or the
        # site would stay silent for `throttle_hours` — exactly when we needed
        # the alert. The streak is still kept, so the next run retries.
        if sent:
            entry["last_alerted"] = now.isoformat()

    # Recovery: a tracked site that ran this time and no longer errors. A site
    # we never alarmed about (a blip that stayed under the threshold) is just
    # forgotten — announcing a recovery nobody was told about would be noise.
    # When a notice *is* due, forget the site only once it's delivered, so a
    # failed send retries instead of dropping the recovery silently.
    ran = set(ran_sites)
    for site in list(tracked):
        if site not in ran or site in errors:
            continue
        if not tracked[site].get("last_alerted"):
            tracked.pop(site)
            continue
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

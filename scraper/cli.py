"""Command-line entrypoint.

  python run.py                      run all enabled sites, notify, save state
  python run.py --site ultrajeux     run just one site
  python run.py --list               list registered scrapers
  python run.py --dry-run            scrape + print events, no state, no Discord
  python run.py --no-notify          run + save state, but console-only
"""

from __future__ import annotations

import argparse
import logging
import sys

import config
from . import alarm, status
from .deal_alert import is_deal_alert
from .deals import is_implausible_deal
from .models import Game
from .log import setup_logging
from .notify import ConsoleNotifier, DiscordNotifier
from .registry import all_scrapers
from .runner import run
from .watchlist import is_watch_match

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TCG release/pre-order scraper")
    parser.add_argument(
        "--site", action="append", dest="sites",
        help="Run only this site (repeatable). Default: all enabled in config.",
    )
    parser.add_argument(
        "--list", action="store_true", help="List registered scrapers and exit.",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Scrape and print events without writing state or sending Discord.",
    )
    parser.add_argument(
        "--no-notify", action="store_true",
        help="Save state but only print to console (no Discord).",
    )
    args = parser.parse_args(argv)

    setup_logging(
        config.LOG_DIR,
        level=config.LOG_LEVEL,
        max_bytes=config.LOG_MAX_BYTES,
        backup_count=config.LOG_BACKUP_COUNT,
        # Only echo logs to the terminal interactively; under cron (no TTY) the
        # rotating file is the log of record, avoiding duplicate lines in the
        # cron redirect file.
        console=sys.stderr.isatty(),
    )

    if args.list:
        scrapers = all_scrapers()
        if not scrapers:
            print("No scrapers registered.")
            return 0
        print("Registered scrapers:")
        for name, cls in sorted(scrapers.items()):
            enabled = "✓" if name in config.SITES else " "
            print(f"  [{enabled}] {name:<16} {cls.base_url}")
        return 0

    notifiers = [ConsoleNotifier()]
    # Alarms go to a dedicated channel and follow the same gate as the product
    # webhooks: Discord is on only for a real, notifying run (not --dry-run /
    # --no-notify).
    alarm_webhook = None
    if not args.dry_run and not args.no_notify:
        alarm_webhook = config.DISCORD_WEBHOOK_ALARM

        def is_invite(e) -> bool:
            # Amazon invitation listings go to their own channel only.
            return e.product.site in config.AMAZON_INVITE_SITES

        # Two per-game channels: every product is routed by game, regardless of
        # whether it's a sealed "card" product or something else (singles,
        # accessories…). The Pokémon channel also catches products with no clear
        # game.
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_ONE_PIECE,
                username="TCG Watch • One Piece",
                event_filter=lambda e: e.product.game is Game.ONE_PIECE
                and not is_invite(e),
            )
        )
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_POKEMON,
                username="TCG Watch • Pokémon",
                event_filter=lambda e: e.product.game is not Game.ONE_PIECE
                and not is_invite(e),
            )
        )
        # Two curated deal channels: matching products are ALSO posted here (on
        # top of the per-game channels above). A product qualifies via the
        # type-based rules (config.DEAL_ALERT_RULES) OR a by-name watchlist entry
        # (config.WATCHLIST / watchlist.json) — but an implausibly-cheap "deal"
        # (per-booster price below the floor, i.e. too good to be true) is kept
        # out, the same suspicion that withholds the 🔥 flag.
        # These two post one message per product (per_product): this is the
        # channel you react to from a push notification, and the product name
        # only reaches the lock screen when no grouping header precedes the card.
        # The per-game channels above stay grouped — they're scanned, not reacted
        # to, and are far too high-volume for a message each.
        # For the same reason they *stream* (streaming=True): each site's matches
        # are sent the moment that site finishes, not after the run's slowest
        # site — the per-game digests still go out once, at the end.
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_POKEMON_DEALS,
                username="TCG Watch • Pokémon 🔥 Bons plans",
                per_product=True,
                streaming=True,
                event_filter=lambda e: e.product.game is Game.POKEMON
                and not is_invite(e)
                and not is_implausible_deal(e.product)
                and (
                    is_deal_alert(e.product, config.DEAL_ALERT_RULES)
                    or is_watch_match(e.product, config.WATCHLIST)
                ),
            )
        )
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_ONE_PIECE_DEALS,
                username="TCG Watch • One Piece 🔥 Bons plans",
                per_product=True,
                streaming=True,
                event_filter=lambda e: e.product.game is Game.ONE_PIECE
                and not is_invite(e)
                and not is_implausible_deal(e.product)
                and (
                    is_deal_alert(e.product, config.DEAL_ALERT_RULES)
                    or is_watch_match(e.product, config.WATCHLIST)
                ),
            )
        )

        # Amazon invitation channel: the invite-only Amazon listings, and only
        # those (every channel above excludes them). One message per product —
        # an invitation window is acted on from the push notification, like
        # the deal channels — and it streams like them, for the same reason.
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_AMAZON_INVITES,
                username="TCG Watch • Invitations Amazon",
                per_product=True,
                streaming=True,
                event_filter=is_invite,
            )
        )

    try:
        result = run(
            config,
            sites=args.sites,
            notifiers=notifiers,
            dry_run=args.dry_run,
            alarm_webhook=alarm_webhook,
        )
    except Exception as exc:
        # A crash outside the per-site guard (setup, notifier loop, …) would
        # otherwise die silently under cron. Alarm on it, then re-raise.
        logger.exception("Run crashed")
        alarm.post(
            alarm_webhook,
            title="💥 Run planté",
            description=f"Le run s'est arrêté sur une exception :\n```{str(exc)[:1500]}```",
        )
        raise

    # Transparency channel: refresh the site-status board and the keyword list,
    # and pick up any keyword the owner typed there. Gated like the webhooks
    # (real notifying runs only) and fully self-contained — a status-channel
    # failure must never cost a product alert, so it can't propagate.
    if not args.dry_run and not args.no_notify:
        try:
            status.sync(result.reports, config, closed=result.closed)
        except Exception:
            logger.exception("Status channel sync failed")

    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

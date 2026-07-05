"""Command-line entrypoint.

  python run.py                      run all enabled sites, notify, save state
  python run.py --site ultrajeux     run just one site
  python run.py --list               list registered scrapers
  python run.py --dry-run            scrape + print events, no state, no Discord
  python run.py --no-notify          run + save state, but console-only
"""

from __future__ import annotations

import argparse
import sys

import config
from .deal_alert import is_deal_alert
from .filters import is_card_product
from .models import Game
from .log import setup_logging
from .notify import ConsoleNotifier, DiscordNotifier
from .registry import all_scrapers
from .runner import run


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
    if not args.dry_run and not args.no_notify:
        # Three channels: card products (displays, boosters, ETBs…) split by
        # game, and every non-card product (singles, accessories…) to "other",
        # regardless of game.
        def is_card(event):
            return is_card_product(event.product, config.CARD_KEYWORDS)

        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_OTHER,
                username="TCG Watch • Autres",
                event_filter=lambda e: not is_card(e),
            )
        )
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_ONE_PIECE,
                username="TCG Watch • One Piece",
                event_filter=lambda e: is_card(e) and e.product.game is Game.ONE_PIECE,
            )
        )
        # Pokémon channel also catches card products with no clear game.
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_POKEMON,
                username="TCG Watch • Pokémon",
                event_filter=lambda e: is_card(e) and e.product.game is not Game.ONE_PIECE,
            )
        )
        # Two curated deal channels: matching products are ALSO posted here (on
        # top of the per-game channels above). See config.DEAL_ALERT_RULES.
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_POKEMON_DEALS,
                username="TCG Watch • Pokémon 🔥 Bons plans",
                event_filter=lambda e: e.product.game is Game.POKEMON
                and is_deal_alert(e.product, config.DEAL_ALERT_RULES),
            )
        )
        notifiers.append(
            DiscordNotifier(
                config.DISCORD_WEBHOOK_ONE_PIECE_DEALS,
                username="TCG Watch • One Piece 🔥 Bons plans",
                event_filter=lambda e: e.product.game is Game.ONE_PIECE
                and is_deal_alert(e.product, config.DEAL_ALERT_RULES),
            )
        )

    result = run(
        config,
        sites=args.sites,
        notifiers=notifiers,
        dry_run=args.dry_run,
    )
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

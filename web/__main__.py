"""``python -m web`` — serve the site on port 8321.

Bound to ``0.0.0.0`` by default because the point is to read it from a phone,
and an unconfigured run on a laptop should just work. Whether that is safe
depends on one thing: with the Discord gate configured
(``WEB_DISCORD_CLIENT_ID`` & co., see :mod:`web.auth`) every path but the login
is behind a guild-membership check; without it the site is open and belongs
behind the LAN or the VPN and nowhere else. ``--host 127.0.0.1`` when in doubt.
A public deployment also sets ``WEB_REQUIRE_AUTH=1``, which makes the
unconfigured case a refusal to start rather than something to notice later.

**The box does not use this default.** ``prix-tcg.service`` passes
``--host 127.0.0.1`` because the Tailscale Funnel proxies to the loopback, so
binding wider would add no reachability and leave the LAN a second, ungated way
in to a host that is now published. See ``docs/web.md``.

Single worker, no reload: the box already runs a 5-minute cron of 55 scrapers,
and a read-only SQLite reader is not what needs scaling. See ``docs/web.md`` for
the systemd **user** unit that keeps this running.

**The app's own log lines go to stderr**, which the unit hands to the journal.
Until 2026-11-28 nothing configured the root logger, so only uvicorn's lines and
Python's last-resort WARNING handler ever got out: every ``logger.info`` in
``web/`` (each Discord sign-in, each admin merge or registry edit) was dropped,
and "how many people have signed in?" had no answer. stderr rather than a file
under ``logs/``: the journal already collects it (persistent on the box, back to
2026-08-23 at the time of writing) and rotates it, and the unit's sandbox names
no ``logs/`` exception (``docs/web.md`` → the unit). Only the app's own loggers
(``web``, ``scraper``) follow ``--log-level``; every other library stays at
WARNING, so a sign-in is one line and not four httpx request traces. Counting
the people who signed in, over what the journal still holds::

    journalctl --user -u prix-tcg -o cat | grep -o 'connexion de .* ([0-9]*)$' \
        | grep -o '([0-9]*)$' | sort -u | wc -l
"""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

import config
from .app import create_app

DEFAULT_PORT = 8321

_FORMAT = "%(levelname)s %(name)s: %(message)s"  # the journal adds the time

#: The loggers ``--log-level`` applies to. Everything else is held at WARNING.
APP_LOGGERS = ("web", "scraper")


def configure_logging(level: str) -> None:
    """Send the app's log records to stderr at ``level``.

    Uvicorn's own loggers do not propagate to the root, so this adds the app's
    lines without doubling uvicorn's. The root stays at WARNING so third-party
    libraries (httpx logs every request at INFO) do not ride along. Idempotent:
    a second call finds its own handler (marked) and adds no other.
    """
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    for name in APP_LOGGERS:
        logging.getLogger(name).setLevel(level.upper())
    if not any(getattr(h, "_prix_tcg", False) for h in root.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(_FORMAT))
        handler._prix_tcg = True
        root.addHandler(handler)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m web", description="Site de suivi des prix (lecture seule)"
    )
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--log-level", default="info",
        help="niveau uvicorn (critical/error/warning/info/debug)",
    )
    args = parser.parse_args(argv)

    configure_logging(args.log_level)
    uvicorn.run(create_app(config), host=args.host, port=args.port,
                log_level=args.log_level)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

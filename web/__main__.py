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
"""

from __future__ import annotations

import argparse

import uvicorn

import config
from .app import create_app

DEFAULT_PORT = 8321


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

    uvicorn.run(create_app(config), host=args.host, port=args.port,
                log_level=args.log_level)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

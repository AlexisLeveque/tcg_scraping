"""``python -m web`` — serve the site on port 8321.

Bound to ``0.0.0.0`` by default because the point is to read it from a phone on
the LAN; there is no authentication yet (Phase 5 adds the seam), so this belongs
behind the LAN or the VPN and nowhere else. ``--host 127.0.0.1`` when in doubt.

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

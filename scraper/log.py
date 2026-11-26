"""Central logging setup: a rotating persistent file + console output.

Call :func:`setup_logging` once at startup (the CLI does this). Everywhere else,
just do ``logger = logging.getLogger(__name__)`` and log normally — messages
propagate to the handlers configured here.

The persistent file (``logs/scraper.log``) rotates so it never grows unbounded,
which matters because the scraper runs frequently from cron.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_configured = False


def setup_logging(
    log_dir: Path,
    *,
    level: str = "INFO",
    max_bytes: int = 1_000_000,
    backup_count: int = 5,
    console: bool = True,
    filename: str = "scraper.log",
) -> logging.Logger:
    """Configure the root logger with a rotating file handler (+ console).

    Idempotent: safe to call more than once; only the first call installs handlers.
    ``filename`` exists for a *second process* (the daily Cardmarket archiver):
    RotatingFileHandler is not safe across processes, so each one rotates its own.
    Returns the ``scraper`` logger for convenience.
    """
    global _configured
    if _configured:
        return logging.getLogger("scraper")

    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(_FORMAT, _DATEFMT)
    root = logging.getLogger()
    root.setLevel(level)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / filename,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)

    _configured = True
    return logging.getLogger("scraper")

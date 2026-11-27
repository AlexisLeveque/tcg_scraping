"""Daily archive of Cardmarket's public price guide — the start of our own history.

Cardmarket publishes, once a day, a free JSON price guide per game on a public
S3 bucket: every product's ``avg`` / ``low`` / ``trend`` and its 1/7/30-day
averages, in EUR, keyed on Cardmarket's ``idProduct``. It also publishes the
product catalogue (singles and non-singles) that gives those ids a name, an
expansion and a category. What it does **not** publish is history: each file
overwrites yesterday's, so a day not archived here is a day nobody can get back
from Cardmarket. That asymmetry is the whole design:

* **The raw file is the record.** Each snapshot is kept *byte for byte*, xz-
  compressed, under ``state/cardmarket/<YYYY-MM-DD>/<file>.json.xz``. Nothing is
  parsed into a table yet — a loader can be written (and rewritten) at leisure
  from the archive, whereas a lossy schema chosen today would cost data for
  ever. Measured 2026-11-26: the six files are 35 MB raw and **2.3 MB** as xz,
  so a year of daily snapshots is ~0.8 GB. Disk is not the constraint, so there
  is no weekly down-sampling: thinning can always be done later, un-thinning
  never.
* **The day comes from the file, not from the clock.** ``createdAt`` names the
  snapshot, so a run that fetches the same file twice files it once, and a run
  that fetches before Cardmarket's daily refresh (~09:00 Paris) simply finds
  yesterday's day already archived. A day's file, once written, is never
  replaced.
* **A conditional GET makes retries free.** The S3 ``ETag`` is remembered, so
  the second, third and fourth run of a day each cost one ``304`` per file. That
  is what makes it safe to run several times a day, and several runs a day is
  what lets a failure be noticed and retried before the snapshot is lost.
* **Nothing unvalidated is archived.** A body must parse as JSON and carry a
  ``createdAt`` and a non-empty list of rows — an error page or a truncated
  download must never become a "snapshot" that a later loader trusts.
* **Silence is a failure.** A file that keeps answering with an old
  ``createdAt`` would never raise on its own, so a price guide older than
  :data:`MAX_STALE_DAYS` is reported as an error, and errors go to the alarm
  channel (debounced, like a broken site).

Offline-testable the way :mod:`scraper.fx` is: no ``config`` import outside
:func:`main`, and the network call is injectable (``fetch=``).
"""

from __future__ import annotations

import json
import logging
import lzma
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

BASE_URL = "https://downloads.s3.cardmarket.com/productCatalog/"

# Cardmarket's idGame. Verified 2026-11-26 against the product lists: game 6
# opens with "Phantom Forces Booster" / "Weedle [Multiply]", game 18 with
# "Romance Dawn Booster" / "Roronoa Zoro (OP01-001)".
GAMES: dict[str, int] = {"pokemon": 6, "one_piece": 18}

ARCHIVE_DIRNAME = "cardmarket"
ETAGS_FILENAME = ".etags.json"
SUFFIX = ".json.xz"

# A price guide this many days older than today is a broken feed, not a quiet
# day: Cardmarket refreshes it every morning.
MAX_STALE_DAYS = 2

# 35 MB in one go: generous, since a timeout just means the next run retries.
DEFAULT_TIMEOUT = 120


@dataclass(frozen=True)
class Source:
    """One published file: where it lives and which key holds its rows."""

    name: str       # the archive's filename stem, e.g. "price_guide_6"
    url: str
    rows_key: str   # "priceGuides" or "products"
    kind: str       # "price_guide" or "products"


def sources(games: dict[str, int] | None = None) -> list[Source]:
    """Every file to archive, price guides first (they are what history is)."""
    games = GAMES if games is None else games
    out: list[Source] = []
    for game_id in games.values():
        name = f"price_guide_{game_id}"
        out.append(Source(name, f"{BASE_URL}priceGuide/{name}.json", "priceGuides", "price_guide"))
    for game_id in games.values():
        for part in ("singles", "nonsingles"):
            name = f"products_{part}_{game_id}"
            out.append(Source(name, f"{BASE_URL}productList/{name}.json", "products", "products"))
    return out


class SnapshotError(ValueError):
    """A body that must not be archived (not JSON, no createdAt, no rows)."""


@dataclass
class Report:
    archived: list[str] = field(default_factory=list)   # "2026-11-26/price_guide_6"
    unchanged: list[str] = field(default_factory=list)  # 304, or the day already held
    errors: dict[str, str] = field(default_factory=dict)


def archive_dir(state_dir) -> Path:
    return Path(state_dir) / ARCHIVE_DIRNAME


def parse_snapshot(body: bytes, rows_key: str) -> tuple[dict, date]:
    """Validate a downloaded body and return ``(payload, snapshot_day)``.

    The day is ``createdAt``'s own calendar date, in the offset Cardmarket wrote
    it in (Paris), so the box's timezone never moves a snapshot across midnight.
    """
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"not JSON ({exc})") from None
    if not isinstance(payload, dict):
        raise SnapshotError("top level is not an object")
    rows = payload.get(rows_key)
    if not isinstance(rows, list) or not rows:
        raise SnapshotError(f"no rows under {rows_key!r}")
    created = payload.get("createdAt")
    try:
        created_at = datetime.strptime(str(created), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        # Tolerate a future shape (fractions, "Z") rather than refusing every
        # day until a code fix: a refused day is a lost day.
        try:
            created_at = datetime.fromisoformat(str(created))
        except ValueError:
            raise SnapshotError(f"unreadable createdAt {created!r}") from None
    return payload, created_at.date()


def snapshot_path(state_dir, day: date, name: str) -> Path:
    return archive_dir(state_dir) / day.isoformat() / f"{name}{SUFFIX}"


def read_snapshot(path) -> dict:
    """Load one archived snapshot back (for loaders and ad-hoc analysis)."""
    with lzma.open(path, "rb") as f:
        return json.load(f)


def _write_atomic(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(lzma.compress(body, preset=6))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def store(state_dir, source_name: str, rows_key: str, body: bytes) -> tuple[date, bool]:
    """Validate ``body`` and file it under its ``createdAt`` day.

    Returns ``(day, written)``; ``written`` is False when that day is already
    held — the first copy of a day wins and is never replaced.
    """
    _, day = parse_snapshot(body, rows_key)
    path = snapshot_path(state_dir, day, source_name)
    if path.exists():
        # First copy wins — but a *different* body for a held day (a same-day
        # re-publish) is said out loud rather than dropped in silence.
        try:
            same = lzma.decompress(path.read_bytes()) == body
        except (OSError, lzma.LZMAError):
            same = False
        if not same:
            logger.warning(
                "cardmarket: %s for %s already held; a different body was not kept",
                source_name, day.isoformat(),
            )
        return day, False
    _write_atomic(path, body)
    return day, True


def _load_etags(state_dir) -> dict[str, str]:
    try:
        data = json.loads((archive_dir(state_dir) / ETAGS_FILENAME).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save_etags(state_dir, etags: dict[str, str]) -> None:
    path = archive_dir(state_dir) / ETAGS_FILENAME
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(etags, indent=2, sort_keys=True), "utf-8")
        os.replace(tmp, path)
    except OSError:
        # Losing it costs one full download next run, never a snapshot.
        logger.warning("Could not write %s", path, exc_info=True)


def _default_fetch(url: str, etag: str | None) -> tuple[int, bytes, str | None]:
    """Conditional GET. Returns ``(status, body, etag)``; raises on transport
    errors and on any status other than 200/304.

    Plain ``requests``, not ``scraper.http`` — :mod:`scraper.fx`'s precedent: a
    public CDN file fetched a handful of times a day is not a retailer, needs no
    per-host pacing or browser fingerprint, and its retry is the next cron run."""
    import requests

    headers = {"Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    resp = requests.get(url, headers=headers, timeout=DEFAULT_TIMEOUT)
    if resp.status_code == 304:
        return 304, b"", etag
    resp.raise_for_status()
    return resp.status_code, resp.content, resp.headers.get("ETag")


def latest_day(state_dir, name: str) -> date | None:
    """The newest day holding ``name``, or None."""
    root = archive_dir(state_dir)
    days = []
    for p in root.glob(f"*/{name}{SUFFIX}"):
        try:
            days.append(date.fromisoformat(p.parent.name))
        except ValueError:
            continue
    return max(days) if days else None


def collect(
    state_dir,
    *,
    games: dict[str, int] | None = None,
    fetch=None,
    today: date | None = None,
) -> Report:
    """Fetch every source once and archive whatever is new. Never raises for a
    single file: each failure is recorded in ``Report.errors`` and the others
    still run."""
    fetch = fetch or _default_fetch
    today = today or datetime.now(timezone.utc).date()
    etags = _load_etags(state_dir)
    report = Report()

    for src in sources(games):
        try:
            status, body, etag = fetch(src.url, etags.get(src.name))
            if status == 304:
                report.unchanged.append(src.name)
                continue
            day, written = store(state_dir, src.name, src.rows_key, body)
        except Exception as exc:  # one file never stops the others
            report.errors[src.name] = f"{type(exc).__name__}: {exc}"
            logger.error("cardmarket: %s failed: %s", src.name, report.errors[src.name])
            continue
        # Remember the ETag only once the body is safely on disk, so a failed
        # write is retried by a full download rather than skipped by a 304.
        if etag:
            etags[src.name] = etag
        label = f"{day.isoformat()}/{src.name}"
        (report.archived if written else report.unchanged).append(label)
        if written:
            logger.info("cardmarket: archived %s (%d bytes raw)", label, len(body))

    _save_etags(state_dir, etags)

    # A feed that stopped refreshing raises nothing by itself.
    for src in sources(games):
        if src.kind != "price_guide" or src.name in report.errors:
            continue
        newest = latest_day(state_dir, src.name)
        if newest is None or (today - newest) > timedelta(days=MAX_STALE_DAYS):
            report.errors[src.name] = (
                f"price guide stale: newest snapshot {newest or 'none'} "
                f"(> {MAX_STALE_DAYS} days before {today})"
            )
            logger.error("cardmarket: %s", report.errors[src.name])
    return report


_NAME_RE = re.compile(r"^(?:price_guide|products_(?:singles|nonsingles))_\d+$")


def ingest(state_dir, path) -> tuple[str, date, bool]:
    """File an externally obtained copy (a Wayback capture, a manual download)
    under its own ``createdAt`` day. The source is named after the file's stem,
    which must look like one of Cardmarket's names (``price_guide_6``,
    ``products_nonsingles_18``…), so a stray file cannot be archived as
    something it is not. Returns ``(name, day, written)``."""
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == ".xz":
        raw = lzma.decompress(raw)
    stem = path.name.split(".", 1)[0]
    if not _NAME_RE.match(stem):
        raise SnapshotError(f"unknown file {path.name!r} (expected e.g. price_guide_6.json)")
    rows_key = "priceGuides" if stem.startswith("price_guide") else "products"
    day, written = store(state_dir, stem, rows_key, raw)
    return stem, day, written


def summary(state_dir) -> dict:
    """Days held, range and bytes on disk — what ``--status`` prints."""
    root = archive_dir(state_dir)
    days = sorted(p.name for p in root.glob("????-??-??") if p.is_dir())
    size = sum(p.stat().st_size for p in root.glob(f"*/*{SUFFIX}"))
    return {
        "days": len(days),
        "first": days[0] if days else None,
        "last": days[-1] if days else None,
        "bytes": size,
    }


def main(argv=None) -> int:
    """``python -m scraper.cardmarket [--status | --ingest FILE...]``."""
    import argparse
    import sys

    import config

    from . import alarm
    from .log import setup_logging

    parser = argparse.ArgumentParser(description="Archive Cardmarket's daily price guide.")
    parser.add_argument("--status", action="store_true", help="print what the archive holds")
    parser.add_argument("--ingest", nargs="+", metavar="FILE",
                        help="file external copies (e.g. price_guide_6.json[.xz]) by their createdAt")
    parser.add_argument("--state-dir", default=None, help="default: config.STATE_DIR")
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir) if args.state_dir else config.STATE_DIR
    setup_logging(
        config.LOG_DIR,
        level=config.LOG_LEVEL,
        max_bytes=config.LOG_MAX_BYTES,
        backup_count=config.LOG_BACKUP_COUNT,
        console=sys.stderr.isatty(),
        filename="cardmarket.log",
    )

    if args.status:
        s = summary(state_dir)
        print(f"{s['days']} day(s), {s['first']} → {s['last']}, {s['bytes'] / 1e6:.1f} MB")
        return 0

    if args.ingest:
        rc = 0
        for p in args.ingest:
            try:
                name, day, written = ingest(state_dir, p)
                print(f"{p}: {day}/{name} {'archived' if written else 'already held'}")
            except (OSError, ValueError, lzma.LZMAError) as exc:
                print(f"{p}: refused — {exc}")
                rc = 1
        return rc

    report = collect(state_dir)
    line = (f"cardmarket: {len(report.archived)} archived, "
            f"{len(report.unchanged)} unchanged, {len(report.errors)} error(s)")
    logger.info(line)  # echoed to the terminal by hand, file-only under cron
    # Its own alarm file (state_dir is the archive dir), so this daily job never
    # read-modify-writes the 5-min runner's state/.alarms.json concurrently.
    # One "site" for the whole feed: a partial failure is still one outage.
    alarm.dispatch(
        {"cardmarket": "\n".join(f"{k}: {v}" for k, v in report.errors.items())}
        if report.errors else {},
        ["cardmarket"],
        config.DISCORD_WEBHOOK_ALARM,
        archive_dir(state_dir),
        throttle_hours=config.ALARM_THROTTLE_HOURS,
        min_failing_hours=config.ALARM_MIN_FAILING_HOURS,
    )
    # The members' daily price posts (scraper/watch.py) ride this cron line, so
    # they go out on the run that archives a new day. Best-effort: a Discord
    # problem must never turn a good archive run into a failed one, and the
    # posts are idempotent per day, so the next run (3 h later) retries.
    try:
        from . import watch

        watch.run_daily(config, state_dir=state_dir)
    except Exception:  # noqa: BLE001
        logger.exception("watch: daily price posts failed")
    return 1 if report.errors else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

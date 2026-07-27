"""Per-site persistence: one JSON file per site, mapping product id -> snapshot.

Snapshots are the minimal view (see :meth:`Product.snapshot`) used by the diff
engine to detect changes between runs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Single small map, {site: iso-utc}, of when each throttle-managed site was last
# *attempted* (see StateStore.mark_attempt). Kept separate from the per-site
# product snapshots on purpose: the throttle must advance on every attempt
# including a failed fetch — writing that into a site's own state file would
# create the file, flip has_state() true, and defeat first-run seeding.
_ATTEMPTS_FILE = ".attempts.json"

# Single small map, {site: {"seconds", "failed"}}, of how long each site's last
# *successful* scrape took and whether its latest run failed — the runner's
# scheduling hint (slowest first, see runner._dispatch_order). Like the attempts
# map it is kept out of the per-site product state: it must be writable for a
# site that has no state file yet, and it is derived timing data, not something
# the diff engine should ever see.
_TIMINGS_FILE = ".timings.json"


@dataclass(frozen=True)
class SiteTiming:
    """What we know about one site's cost, for scheduling purposes.

    ``seconds`` is the last *successful* scrape's duration (``None`` if the site
    has never completed one). ``failed`` says the most recent run errored, which
    makes ``seconds`` — however good it once was — an unreliable prediction of
    what the next run will cost.
    """

    seconds: float | None = None
    failed: bool = False


class StateStore:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, site: str) -> Path:
        return self.state_dir / f"{site}.json"

    def load(self, site: str) -> dict[str, dict]:
        """Return ``{product_id: snapshot}`` for a site (empty if first run)."""
        path = self._path(site)
        if not path.exists():
            return {}
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("products", {})

    def save(self, site: str, snapshots: dict[str, dict]) -> None:
        payload = {
            "last_run": datetime.now().isoformat(),
            "products": snapshots,
        }
        # Write-then-rename so a crash mid-write can never leave a truncated
        # JSON file behind (which would make this site error on every later
        # run — and, since the file exists, it would never re-seed). The temp
        # file lives in the same directory so os.replace stays atomic (same
        # filesystem).
        path = self._path(site)
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)

    def has_state(self, site: str) -> bool:
        return self._path(site).exists()

    # --- throttle attempt tracking -----------------------------------------
    # Records when a throttle-managed site was last *attempted* (success OR
    # failure), which is what the runner throttles against. Keying off attempts
    # rather than successful saves is essential: a blocked site (e.g. a 403)
    # raises before its snapshot is saved, so a success-based clock would never
    # advance and the site would be re-hit every run — hammering a host exactly
    # while it is blocking us, the opposite of what throttling is for.

    def _attempts_path(self) -> Path:
        return self.state_dir / _ATTEMPTS_FILE

    def _load_attempts(self) -> dict[str, str]:
        path = self._attempts_path()
        if not path.exists():
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def last_attempt(self, site: str) -> datetime | None:
        """When ``site`` was last attempted (aware UTC), or ``None`` if never."""
        stamp = self._load_attempts().get(site)
        if not stamp:
            return None
        try:
            dt = datetime.fromisoformat(stamp)
        except (ValueError, TypeError):
            return None
        # Stored in UTC; tolerate a legacy naive value by assuming UTC.
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def mark_attempt(self, site: str, when: datetime | None = None) -> None:
        """Stamp ``site``'s last-attempt time (defaults to now, UTC).

        Best-effort: a failed write just means one un-throttled run next time,
        never a crashed run — so a disk error here is swallowed.
        """
        when = when or datetime.now(timezone.utc)
        data = self._load_attempts()
        data[site] = when.astimezone(timezone.utc).isoformat()
        self._write_json(self._attempts_path(), data)

    # --- scrape timings -----------------------------------------------------
    # How long each site took, so the runner can start the slowest sites first
    # (see runner._scrape_all). Purely a scheduling hint: a missing or stale
    # record costs a few seconds of wall time, never correctness.

    def _timings_path(self) -> Path:
        return self.state_dir / _TIMINGS_FILE

    def load_timings(self) -> dict[str, SiteTiming]:
        """Return ``{site: SiteTiming}`` for every site with a usable record."""
        path = self._timings_path()
        if not path.exists():
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
        if not isinstance(data, dict):
            return {}
        timings = {}
        for site, record in data.items():
            if not isinstance(record, dict):
                continue  # unrecognised shape: treat the site as unknown
            seconds = record.get("seconds")
            timings[site] = SiteTiming(
                seconds=(
                    float(seconds) if isinstance(seconds, (int, float)) else None
                ),
                failed=bool(record.get("failed", False)),
            )
        return timings

    def save_timings(self, results: dict[str, float | None]) -> None:
        """Merge this run's results in: ``{site: seconds}``, or ``None`` if it failed.

        A failure keeps whatever duration was last recorded from a *success* and
        only flips ``failed``. Overwriting it with the failure's own elapsed time
        would be actively harmful: failures are unreliable timers in both
        directions — a 403 comes back in 0.1s, a hanging host burns
        ``REQUEST_TIMEOUT`` × ``RETRIES`` — so the fast case would demote a site
        that is genuinely slow when it works, and the run would pay for it on the
        tail the moment that site recovered. The ``failed`` flag is what the
        scheduler acts on instead (see :func:`scraper.runner._dispatch_order`).

        Merged rather than replaced so a partial run — one site via ``--site``,
        or a run where several sites were throttled out — keeps what it knows
        about the sites it didn't touch. Best-effort, never raises.
        """
        if not results:
            return
        data = self.load_timings()
        for site, seconds in results.items():
            previous = data.get(site)
            if seconds is None:
                data[site] = SiteTiming(
                    seconds=previous.seconds if previous else None, failed=True
                )
            else:
                data[site] = SiteTiming(seconds=round(float(seconds), 2))
        self._write_json(
            self._timings_path(),
            {
                site: {"seconds": t.seconds, "failed": t.failed}
                for site, t in data.items()
            },
        )

    # --- shared helper ------------------------------------------------------

    @staticmethod
    def _write_json(path: Path, data: dict) -> None:
        """Atomically write ``data`` to ``path``; a disk error is swallowed.

        Both callers are bookkeeping side-files whose loss costs at most one
        un-throttled fetch or one badly-ordered run — never a crashed run, and
        never product state, so failing quietly is the right trade.
        """
        tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace atomic
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
        except OSError:
            pass

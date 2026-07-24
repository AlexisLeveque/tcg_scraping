"""Per-site persistence: one JSON file per site, mapping product id -> snapshot.

Snapshots are the minimal view (see :meth:`Product.snapshot`) used by the diff
engine to detect changes between runs.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

# Single small map, {site: iso-utc}, of when each throttle-managed site was last
# *attempted* (see StateStore.mark_attempt). Kept separate from the per-site
# product snapshots on purpose: the throttle must advance on every attempt
# including a failed fetch — writing that into a site's own state file would
# create the file, flip has_state() true, and defeat first-run seeding.
_ATTEMPTS_FILE = ".attempts.json"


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
        path = self._attempts_path()
        tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace atomic
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
        except OSError:
            pass

"""Per-site persistence: one JSON file per site, mapping product id -> snapshot.

Snapshots are the minimal view (see :meth:`Product.snapshot`) used by the diff
engine to detect changes between runs.
"""

from __future__ import annotations

import json
from pathlib import Path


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
        from datetime import datetime

        payload = {
            "last_run": datetime.now().isoformat(),
            "products": snapshots,
        }
        with open(self._path(site), "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def has_state(self, site: str) -> bool:
        return self._path(site).exists()

    @staticmethod
    def legacy_snapshots(legacy_file: Path) -> dict[str, dict]:
        """Build snapshots from the old ``presales_state.json`` format.

        The legacy file stored ``{"products": {id: {"price": ...}}}``. We rebuild
        snapshots so already-seen products don't re-fire on the first run of the
        new engine. Availability is inferred from the legacy price using the same
        heuristic as the diff engine, so already-priced pre-orders stay quiet
        instead of firing a spurious PREORDER_OPEN. Pure: writes nothing.
        """
        from .diff import _has_price  # local import to avoid a cycle

        legacy_file = Path(legacy_file)
        if not legacy_file.exists():
            return {}
        with open(legacy_file, encoding="utf-8") as f:
            legacy = json.load(f)
        snapshots = {}
        for pid, info in legacy.get("products", {}).items():
            price = info.get("price")
            snapshots[pid] = {
                "name": "",
                "price": price,
                "availability": "preorder" if _has_price(price) else "coming_soon",
                "release": None,
            }
        return snapshots

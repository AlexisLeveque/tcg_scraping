"""Notifier contract. The runner dispatches all events to every configured notifier."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict

from ..events import Event, EventType


class Notifier(ABC):
    @abstractmethod
    def notify(self, events: list[Event]) -> None:
        """Deliver the given events. Called once per run with all events."""
        raise NotImplementedError

    @staticmethod
    def group_by_type(events: list[Event]) -> dict[EventType, list[Event]]:
        grouped: dict[EventType, list[Event]] = defaultdict(list)
        for e in events:
            grouped[e.type].append(e)
        return grouped

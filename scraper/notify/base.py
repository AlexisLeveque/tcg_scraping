"""Notifier contract. The runner dispatches events to every configured notifier:
once per run with all events, or — for a *streaming* notifier — once per site,
the moment that site finishes (see :attr:`Notifier.streaming`)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict

from ..events import Event, EventType


class Notifier(ABC):
    #: ``False`` (the default): :meth:`notify` is called **once per run**, after
    #: every site has finished, with all the run's events — the grouped digest.
    #: ``True``: it is called **once per site**, as soon as that site finishes,
    #: with that site's events only (possibly an empty list), and never again at
    #: the end of the run. For a channel whose whole point is speed-to-alert —
    #: without it a deal a fast site found in its first seconds waited for the
    #: slowest site of the run (~5 min). Either way each event reaches a notifier
    #: exactly once, and always from the runner's calling thread, never from a
    #: worker, so a notifier needs no locking.
    streaming: bool = False

    @abstractmethod
    def notify(self, events: list[Event]) -> None:
        """Deliver the given events: once per run with all events, or once per
        site with that site's events when :attr:`streaming` is set."""
        raise NotImplementedError

    @staticmethod
    def group_by_type(events: list[Event]) -> dict[EventType, list[Event]]:
        grouped: dict[EventType, list[Event]] = defaultdict(list)
        for e in events:
            grouped[e.type].append(e)
        return grouped

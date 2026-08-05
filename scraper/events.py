"""Change events produced by comparing a previous run to the current one."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import Product


class EventType(str, Enum):
    """A noteworthy change in a product between two runs."""

    NEW = "new"                       # never seen before
    PRICE_APPEARED = "price_appeared" # had no price, now has one
    PRICE_CHANGED = "price_changed"   # price string changed
    PREORDER_OPEN = "preorder_open"   # coming_soon/unknown/out_of_stock -> preorder
    RELEASED = "released"             # coming_soon/preorder -> in_stock
    BACK_IN_STOCK = "back_in_stock"   # out_of_stock -> in_stock


# Human-readable labels (French, matching the existing Discord/console wording).
EVENT_LABELS: dict[EventType, str] = {
    EventType.NEW: "Nouveau produit",
    EventType.PRICE_APPEARED: "Prix disponible",
    EventType.PRICE_CHANGED: "Changement de prix",
    EventType.PREORDER_OPEN: "Précommande ouverte",
    EventType.RELEASED: "Disponible (sorti)",
    EventType.BACK_IN_STOCK: "De retour en stock",
}


@dataclass
class Event:
    """A single detected change for a single product.

    One run can detect several changes at once for the same product — a
    pre-order opening *and* its price appearing, say — which used to alert
    twice. ``diff.collapse_by_product`` keeps the most actionable one and lists
    the others in ``merged``, so the alert stays single without losing what else
    happened (the notifiers render every label, and the price embed still shows
    the old → new price when the price change was the merged one).
    """

    type: EventType
    product: Product
    previous: dict | None = None  # previous snapshot, if any
    merged: tuple[EventType, ...] = ()  # other changes folded into this alert

    @property
    def label(self) -> str:
        return EVENT_LABELS.get(self.type, self.type.value)

    @property
    def types(self) -> tuple[EventType, ...]:
        """Every change this alert stands for, primary first."""
        return (self.type, *self.merged)

    @property
    def labels(self) -> list[str]:
        """Human-readable label per :attr:`types`, primary first."""
        return [EVENT_LABELS.get(t, t.value) for t in self.types]

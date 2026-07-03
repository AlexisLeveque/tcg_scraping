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
    """A single detected change for a single product."""

    type: EventType
    product: Product
    previous: dict | None = None  # previous snapshot, if any

    @property
    def label(self) -> str:
        return EVENT_LABELS.get(self.type, self.type.value)

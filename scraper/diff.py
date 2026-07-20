"""Change detection: compare the previous run's snapshots to current products."""

from __future__ import annotations

import unicodedata

from .deals import parse_price
from .events import Event, EventType
from .models import Availability, Product


def _has_price(price: str | None) -> bool:
    """True if ``price`` represents a real, known price.

    Mirrors the old ``has_no_price`` heuristic: treats empty / "N/A" / wording
    like "Prix Bientôt Disponible" as *no* price.
    """
    if not price:
        return False
    norm = (
        unicodedata.normalize("NFD", price)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    if norm in ("n/a", "-"):
        return False
    if "bientot" in norm or "disponible" in norm:
        return False
    return True


def is_non_drop_price_change(event: Event) -> bool:
    """True when ``event`` is a ``PRICE_CHANGED`` whose price provably did not drop.

    Two cases give the reader nothing new to act on: a genuine rise (the product was
    already alerted at the lower price) and a same-amount reformat — a site switching
    ``"29,90 €"`` to ``"29.90 €"`` changes the string for its whole catalogue without
    changing a single price.

    Anything ambiguous (an unparseable price, a currency switch) is *not* provable, so
    it returns False and the event still fires: we only ever drop a change we are sure
    about. Used by the runner as a notification policy, alongside
    ``config.ENABLED_EVENTS`` — detection itself stays unconditional.
    """
    if event.type is not EventType.PRICE_CHANGED or not event.previous:
        return False
    old = parse_price(event.previous.get("price"))
    new = parse_price(event.product.price)
    if old is None or new is None:
        return False
    old_amount, old_currency = old
    new_amount, new_currency = new
    if old_currency != new_currency:
        return False
    return new_amount >= old_amount


def diff_product(previous: dict | None, product: Product) -> list[Event]:
    """Events for a single product given its previous snapshot (or None)."""
    if previous is None:
        return [Event(EventType.NEW, product)]

    events: list[Event] = []

    # --- price transitions ---
    old_price = previous.get("price")
    new_price = product.price
    if not _has_price(old_price) and _has_price(new_price):
        events.append(Event(EventType.PRICE_APPEARED, product, previous))
    elif _has_price(old_price) and _has_price(new_price) and old_price != new_price:
        events.append(Event(EventType.PRICE_CHANGED, product, previous))

    # --- availability transitions ---
    try:
        old_av = Availability(previous.get("availability", "unknown"))
    except ValueError:
        old_av = Availability.UNKNOWN
    new_av = product.availability

    if new_av != old_av:
        if new_av == Availability.PREORDER and old_av in (
            Availability.UNKNOWN,
            Availability.COMING_SOON,
            # A pre-order can also become orderable from OUT_OF_STOCK: sites that
            # map a sold-out / quota-exhausted / not-yet-opened pre-order to
            # OUT_OF_STOCK (e.g. Ludisphere) re-open it by flipping back to
            # PREORDER, and that "slots available again" moment is worth alerting.
            Availability.OUT_OF_STOCK,
        ):
            events.append(Event(EventType.PREORDER_OPEN, product, previous))
        elif new_av == Availability.IN_STOCK:
            if old_av == Availability.OUT_OF_STOCK:
                events.append(Event(EventType.BACK_IN_STOCK, product, previous))
            elif old_av in (Availability.COMING_SOON, Availability.PREORDER):
                events.append(Event(EventType.RELEASED, product, previous))

    return events


def diff(previous: dict[str, dict], products: list[Product]) -> list[Event]:
    """All events across a site's products for one run."""
    events: list[Event] = []
    for product in products:
        events.extend(diff_product(previous.get(product.id), product))
    return events

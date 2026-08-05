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


# Which change wins when a product changed in several ways in the same run.
# Availability transitions outrank price ones: "you can buy it now" is the
# moment to act on, and the new price is on the card either way — whereas an
# availability transition has no representation at all inside a price alert.
EVENT_PRIORITY: dict[EventType, int] = {
    EventType.BACK_IN_STOCK: 0,
    EventType.RELEASED: 1,
    EventType.PREORDER_OPEN: 2,
    EventType.PRICE_CHANGED: 3,
    EventType.PRICE_APPEARED: 4,
    # NEW never actually competes (diff_product returns it alone), listed for
    # completeness so the table covers every EventType.
    EventType.NEW: 5,
}


def collapse_by_product(events: list[Event]) -> list[Event]:
    """One alert per product: fold a product's other changes into its best event.

    ``diff_product`` detects price and availability changes independently, so a
    product that re-opened for pre-order *and* dropped in price yields two
    events — and the reader gets the same card twice in one batch, once under
    each heading, with nothing new in the second copy.

    The winner is the most actionable change (:data:`EVENT_PRIORITY`); the rest
    are recorded on it as :attr:`Event.merged` rather than discarded, so no
    information is lost — the notifiers show every label, and the embed still
    renders the old → new price when the price change was folded in.

    Products are keyed by ``(site, id)``: ids are only unique within a site, and
    the same product at two retailers is genuinely two alerts. Order of first
    appearance is preserved, so the run's output order is unchanged.
    """
    groups: dict[tuple[str, str], list[Event]] = {}
    for event in events:
        groups.setdefault((event.product.site, event.product.id), []).append(event)

    collapsed: list[Event] = []
    for group in groups.values():
        if len(group) == 1:
            # Pass a lone event through untouched. Assigning `merged` here would
            # make collapsing destructive to re-apply: every group of an
            # already-collapsed list is a singleton, so a second pass would reset
            # each `merged` to empty and silently lose the folded types — no
            # extra labels, no old price on the embed, and nothing to notice it.
            collapsed.append(group[0])
            continue
        primary = min(
            group, key=lambda e: EVENT_PRIORITY.get(e.type, len(EVENT_PRIORITY))
        )
        primary.merged = tuple(e.type for e in group if e is not primary)
        collapsed.append(primary)
    return collapsed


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

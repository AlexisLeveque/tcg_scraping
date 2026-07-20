from scraper.diff import diff_product, is_non_drop_price_change
from scraper.events import Event, EventType
from scraper.models import Availability, Product


def _p(**kw):
    base = dict(id="1", name="Booster", url="http://x")
    base.update(kw)
    return Product(**base)


def test_new_product():
    events = diff_product(None, _p())
    assert [e.type for e in events] == [EventType.NEW]


def test_no_change():
    prev = {"price": "29,90 €", "availability": "preorder"}
    p = _p(price="29,90 €", availability=Availability.PREORDER)
    assert diff_product(prev, p) == []


def test_price_appeared():
    prev = {"price": "Prix Bientôt Disponible", "availability": "coming_soon"}
    p = _p(price="29,90 €", availability=Availability.COMING_SOON)
    assert any(e.type == EventType.PRICE_APPEARED for e in diff_product(prev, p))


def test_price_changed():
    prev = {"price": "29,90 €", "availability": "preorder"}
    p = _p(price="24,90 €", availability=Availability.PREORDER)
    assert any(e.type == EventType.PRICE_CHANGED for e in diff_product(prev, p))


def _price_event(old: str, new: str) -> Event:
    """The PRICE_CHANGED event for a price going from ``old`` to ``new``."""
    prev = {"price": old, "availability": "preorder"}
    p = _p(price=new, availability=Availability.PREORDER)
    events = [e for e in diff_product(prev, p) if e.type == EventType.PRICE_CHANGED]
    assert len(events) == 1, "detection stays unconditional"
    return events[0]


def test_price_rise_is_a_non_drop():
    """A rise is noise: the product was already alerted at the lower price."""
    assert is_non_drop_price_change(_price_event("24,90 €", "29,90 €"))


def test_same_amount_reformat_is_a_non_drop():
    """A site switching its decimal separator changes the string for its whole
    catalogue without changing a single price."""
    assert is_non_drop_price_change(_price_event("29,90 €", "29.90 €"))


def test_price_drop_is_not_suppressed():
    assert not is_non_drop_price_change(_price_event("29,90 €", "24,90 €"))


def test_ambiguous_price_change_is_not_suppressed():
    """Unparseable prices and currency switches are not *provable* non-drops, so
    they alert rather than being silently dropped."""
    assert not is_non_drop_price_change(_price_event("sur devis", "autre tarif"))
    assert not is_non_drop_price_change(_price_event("100,00 €", "110.00 CHF"))


def test_other_events_are_never_suppressed():
    """The predicate is scoped to PRICE_CHANGED — a NEW product priced above its
    predecessor must not look like a non-drop."""
    assert not is_non_drop_price_change(Event(EventType.NEW, _p(price="29,90 €")))
    prev = {"price": "29,90 €", "availability": "out_of_stock"}
    p = _p(price="39,90 €", availability=Availability.IN_STOCK)
    for e in diff_product(prev, p):
        if e.type != EventType.PRICE_CHANGED:
            assert not is_non_drop_price_change(e)


def test_preorder_open():
    prev = {"price": None, "availability": "coming_soon"}
    p = _p(price="29,90 €", availability=Availability.PREORDER)
    types = [e.type for e in diff_product(prev, p)]
    assert EventType.PREORDER_OPEN in types


def test_preorder_open_from_out_of_stock():
    """A sold-out / quota-exhausted pre-order (OUT_OF_STOCK) that re-opens its
    slots (back to PREORDER) fires PREORDER_OPEN — e.g. a Ludisphere pre-order
    whose SD PreOrder quota frees up."""
    prev = {"price": "49,90 €", "availability": "out_of_stock"}
    p = _p(price="49,90 €", availability=Availability.PREORDER)
    assert [e.type for e in diff_product(prev, p)] == [EventType.PREORDER_OPEN]


def test_released():
    prev = {"price": "29,90 €", "availability": "preorder"}
    p = _p(price="29,90 €", availability=Availability.IN_STOCK)
    assert any(e.type == EventType.RELEASED for e in diff_product(prev, p))


def test_back_in_stock():
    prev = {"price": "29,90 €", "availability": "out_of_stock"}
    p = _p(price="29,90 €", availability=Availability.IN_STOCK)
    assert any(e.type == EventType.BACK_IN_STOCK for e in diff_product(prev, p))

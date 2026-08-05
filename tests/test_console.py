from scraper.events import Event, EventType
from scraper.models import Availability, Product
from scraper.notify import ConsoleNotifier


def _p(**kw):
    base = dict(id="1", name="Booster Pokémon", url="http://x", site="ultrajeux")
    base.update(kw)
    return Product(**base)


def _out(events, capsys) -> str:
    ConsoleNotifier().notify(events)
    return capsys.readouterr().out


def test_merged_changes_are_listed(capsys):
    """The product is printed once, under its most actionable change, so the
    folded ones have to be named or the dev loop can't tell they happened."""
    event = Event(
        EventType.BACK_IN_STOCK,
        _p(price="29,90 €", availability=Availability.IN_STOCK),
        previous={"price": "39,90 €", "availability": "out_of_stock"},
        merged=(EventType.PRICE_CHANGED,),
    )

    out = _out([event], capsys)

    assert "1 × DE RETOUR EN STOCK" in out
    assert "Also    : Changement de prix" in out


def test_old_price_is_shown_when_the_price_change_was_merged(capsys):
    """The `Was` line has to follow every change the alert covers, not just the
    primary one — otherwise a restock that also changed price prints the new
    price with no sign of what it was."""
    event = Event(
        EventType.BACK_IN_STOCK,
        _p(price="29,90 €", availability=Availability.IN_STOCK),
        previous={"price": "39,90 €", "availability": "out_of_stock"},
        merged=(EventType.PRICE_CHANGED,),
    )

    assert "Was     : 39,90 €" in _out([event], capsys)


def test_no_old_price_line_without_a_price_change(capsys):
    """A plain restock at an unchanged price has no "was" to report."""
    event = Event(
        EventType.BACK_IN_STOCK,
        _p(price="29,90 €", availability=Availability.IN_STOCK),
        previous={"price": "29,90 €", "availability": "out_of_stock"},
    )

    out = _out([event], capsys)

    assert "Was     :" not in out
    assert "Also    :" not in out

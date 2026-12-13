"""Channel routing in cli.main: which Discord notifier receives which event.

The Amazon invitation sites (config.AMAZON_INVITE_SITES) must reach their own
channel and none of the others, and nothing else may reach that channel.
"""

from types import SimpleNamespace

import config
from scraper import cli
from scraper.events import Event, EventType
from scraper.models import Availability, Game, Product
from scraper.notify import DiscordNotifier


def _channels(monkeypatch) -> dict[str, DiscordNotifier]:
    captured = {}

    def fake_run(cfg, *, sites, notifiers, dry_run, alarm_webhook):
        captured["notifiers"] = notifiers
        return SimpleNamespace(reports=[], errors=[], closed=[])

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli.status, "sync", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    assert cli.main([]) == 0
    return {
        n.username: n for n in captured["notifiers"] if isinstance(n, DiscordNotifier)
    }


def test_closed_sites_reach_the_status_board(monkeypatch):
    """Without this hand-off a failure before a closure stays red until reopening."""
    seen = {}

    def fake_run(cfg, *, sites, notifiers, dry_run, alarm_webhook):
        return SimpleNamespace(reports=[], errors=[], closed=["hakucards"])

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli.status, "sync", lambda *a, **k: seen.update(k))
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: None)
    assert cli.main([]) == 0
    assert seen["closed"] == ["hakucards"]


def _event(site: str, game: Game) -> Event:
    product = Product(
        id="B0H8SVJL9F",
        name="Coffret Dresseur d'Élite 30 ans (ETB)",
        url="https://www.amazon.fr/dp/B0H8SVJL9F",
        game=game,
        price="55,99 €",
        availability=Availability.PREORDER,
        site=site,
    )
    return Event(type=EventType.NEW, product=product)


def _receivers(channels, event) -> set[str]:
    return {name for name, n in channels.items() if n.event_filter(event)}


def test_invitation_goes_only_to_the_invitation_channel(monkeypatch):
    channels = _channels(monkeypatch)
    site = next(iter(config.AMAZON_INVITE_SITES))
    assert _receivers(channels, _event(site, Game.POKEMON)) == {
        "TCG Watch • Invitations Amazon"
    }


def test_invitation_channel_is_per_product(monkeypatch):
    channels = _channels(monkeypatch)
    assert channels["TCG Watch • Invitations Amazon"].per_product is True


def test_shop_listing_never_reaches_the_invitation_channel(monkeypatch):
    channels = _channels(monkeypatch)
    for game in (Game.POKEMON, Game.ONE_PIECE, Game.OTHER):
        receivers = _receivers(channels, _event("ultrajeux", game))
        assert "TCG Watch • Invitations Amazon" not in receivers
        assert receivers  # still routed to its per-game channel


def test_push_channels_stream_and_digests_do_not(monkeypatch):
    """The per-product push channels are sent per site as each one finishes
    (speed-to-alert); the grouped per-game digests wait for the end of the run.
    A digest flipped to streaming would split one message per run into one per
    site; a push channel flipped back would hold every deal for the slowest site."""
    channels = _channels(monkeypatch)
    streaming = {name for name, n in channels.items() if n.streaming}
    assert streaming == {name for name, n in channels.items() if n.per_product}
    assert streaming == {
        "TCG Watch • Pokémon 🔥 Bons plans",
        "TCG Watch • One Piece 🔥 Bons plans",
        "TCG Watch • Invitations Amazon",
    }

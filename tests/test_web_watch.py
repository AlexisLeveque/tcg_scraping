"""web/watch.py — Discord's interactions endpoint for /watch.

Every request is signed with a throwaway Ed25519 key, exactly as Discord signs
them, so the signature check under test is the real one. The archive is the
small one :mod:`tests.test_watch` builds, and Discord's REST side is the same
recording fake."""

from __future__ import annotations

import json
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from scraper import history, watch
from web import auth
from web.app import create_app
from web import watch as web_watch

from tests.test_watch import FakeBot, state  # noqa: F401  (fixture)

GUILD = "423632582572376064"
PATH = auth.DISCORD_INTERACTIONS_PATH


@pytest.fixture()
def key():
    return SigningKey.generate()


@pytest.fixture()
def app(state, key):  # noqa: F811
    db = state / "history.db"
    history.connect(db).close()
    cfg = SimpleNamespace(
        STATE_DIR=state,
        DISCORD_APP_PUBLIC_KEY=key.verify_key.encode().hex(),
        DISCORD_BOT_TOKEN=None,
        WEB_DISCORD_GUILD_ID=GUILD,
        DISCORD_WATCH_CATEGORY_ID="cat",
        WATCH_MAX_PRODUCTS=2,
        WATCH_WARM_CACHE=False,
    )
    application = create_app(cfg)
    ctx = application.state.watch
    ctx.bot = FakeBot()
    ctx.spawn = lambda fn: fn()  # create the channel inline, so the test can see it
    return application


def send(client, key, payload, *, tamper=False, ts=None):
    body = json.dumps(payload).encode()
    ts = ts or str(int(time.time()))
    sig = key.sign(ts.encode() + body).signature.hex()
    if tamper:
        body += b" "  # one byte more than what was signed
    return client.post(
        PATH, content=body,
        headers={"X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts,
                 "Content-Type": "application/json"},
    )


def interaction(kind, command, value=None, *, user="7", guild=GUILD, focused=True):
    data = {"name": command, "options": []}
    if value is not None:
        opt = {"name": "produit", "type": 3, "value": value}
        if kind == web_watch.AUTOCOMPLETE and focused:
            opt["focused"] = True
        data["options"].append(opt)
    return {
        "type": kind, "guild_id": guild, "data": data,
        "member": {"user": {"id": user, "username": "alex", "global_name": "Alex"}},
    }


def cmd(command, value=None, **kw):
    return interaction(web_watch.APPLICATION_COMMAND, command, value, **kw)


def complete(command, value, **kw):
    return interaction(web_watch.AUTOCOMPLETE, command, value, **kw)


def test_interactions_path_is_open_but_signed(app, key):
    assert PATH in auth.OPEN_PATHS
    client = TestClient(app)
    assert send(client, key, {"type": 1}).json() == {"type": 1}
    assert send(client, key, {"type": 1}, tamper=True).status_code == 401
    assert client.post(PATH, content=b'{"type":1}').status_code == 401
    other = SigningKey.generate()
    assert send(client, other, {"type": 1}).status_code == 401


def test_replayed_request_is_refused(app, key):
    client = TestClient(app)
    old = str(int(time.time()) - 3600)
    assert send(client, key, {"type": 1}, ts=old).status_code == 401
    assert send(client, key, {"type": 1}, ts="not-a-time").status_code == 401


def test_route_absent_without_public_key(state):  # noqa: F811
    history.connect(state / "history.db").close()
    application = create_app(SimpleNamespace(STATE_DIR=state))
    assert application.state.watch is None
    assert TestClient(application).post(PATH, content=b"{}").status_code == 404


def test_autocomplete_lists_products_with_price_and_id(app, key):
    client = TestClient(app)
    body = send(client, key, complete("watch", "phantom box")).json()
    assert body["type"] == 8
    assert body["data"]["choices"] == [
        {"name": "Phantom Forces Booster Box · 220,00 € · #101", "value": "101"}
    ]


def test_watch_adds_creates_channel_and_replies_privately(app, key):
    client = TestClient(app)
    body = send(client, key, cmd("watch", "101")).json()
    data = body["data"]
    assert body["type"] == 4 and data["flags"] == 64
    assert data["content"].startswith("✅ **Phantom Forces Booster Box** ajouté à ta liste (1/2).")
    assert "#prix-alex" in data["content"]
    card = data["embeds"][0]["description"]
    assert "**200,00 €**" in card and "24h" not in card  # nothing to compare yet
    assert "-# Tendance 220,00 € · Moy. 210,00 €" in card

    ctx = app.state.watch
    assert ctx.bot.channels == [{"id": "c1", "guild": GUILD, "name": "prix-alex", "parent": "cat"}]
    with closing(watch.connect(ctx.db)) as conn:
        assert watch.watched(conn, "7") == [101]
        assert watch.get_member(conn, "7")["channel_id"] == "c1"

    again = send(client, key, cmd("watch", "101")).json()["data"]["content"]
    assert again.startswith("Tu suis déjà") and "<#c1>" in again
    assert len(ctx.bot.channels) == 1


def test_watch_by_typed_name_needs_one_match(app, key):
    client = TestClient(app)
    ambiguous = send(client, key, cmd("watch", "phantom")).json()["data"]["content"]
    assert ambiguous.startswith("Plusieurs produits")
    exact = send(client, key, cmd("watch", "Phantom Forces Booster")).json()["data"]["content"]
    assert exact.startswith("✅ **Phantom Forces Booster**")
    none = send(client, key, cmd("watch", "dracaufeu")).json()["data"]["content"]
    assert none.startswith("Aucun produit")
    unknown = send(client, key, cmd("watch", "123456")).json()["data"]["content"]
    assert "123456" in unknown


def test_watch_limit(app, key):
    client = TestClient(app)
    send(client, key, cmd("watch", "100"))
    send(client, key, cmd("watch", "101"))
    full = send(client, key, cmd("watch", "300")).json()["data"]["content"]
    assert full.startswith("Ta liste est pleine (2 produits)")


def test_unwatch_and_watchlist(app, key):
    client = TestClient(app)
    assert send(client, key, cmd("watchlist")).json()["data"]["content"].startswith("Tu ne suis aucun")
    send(client, key, cmd("watch", "101"))
    send(client, key, cmd("watch", "300"))

    listing = send(client, key, cmd("watchlist")).json()["data"]["embeds"][0]
    assert listing["title"] == "Tes produits suivis (2/2)"
    assert "**Romance Dawn Booster Box** — 90,00 € · #300" in listing["description"]
    assert "<#c1>" in listing["description"]

    choices = send(client, key, complete("unwatch", "")).json()["data"]["choices"]
    assert {c["value"] for c in choices} == {"101", "300"}
    assert send(client, key, cmd("unwatch", "100")).json()["data"]["content"] == (
        "Tu ne suis pas le produit #100."
    )
    gone = send(client, key, cmd("unwatch", "300")).json()["data"]["content"]
    assert gone == "🗑️ **Romance Dawn Booster Box** retiré de ta liste (1 restant)."


def test_other_guild_is_refused(app, key):
    client = TestClient(app)
    body = send(client, key, cmd("watch", "101", guild="999")).json()
    assert "serveur" in body["data"]["content"]
    assert not app.state.watch.db.exists()
    assert send(client, key, complete("watch", "phantom", guild=None)).json()["data"]["choices"] == []


def test_handler_failure_is_answered(app, key, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(web_watch, "_watch", boom)
    body = send(TestClient(app), key, cmd("watch", "101")).json()
    assert body["data"]["content"].startswith("😕")


def test_market_cache_reloads_only_on_a_newer_file(state):  # noqa: F811
    calls = []
    now = [0.0]

    def loader(path):
        calls.append(path)
        return watch.load_market(path)

    cache = web_watch.MarketCache(state, check_every=60, loader=loader, clock=lambda: now[0])
    assert cache.get() is cache.get()
    now[0] = 120
    cache.get()
    assert len(calls) == 1  # re-listed, nothing newer: no reload


def test_market_cache_reloads_a_new_day_in_the_background(state):  # noqa: F811
    from scraper import cardmarket
    now = [0.0]
    spawned = []
    cache = web_watch.MarketCache(state, check_every=60, clock=lambda: now[0],
                                  spawn=spawned.append)
    first = cache.get()
    _new_day(state, cardmarket)
    now[0] = 120
    assert cache.get() is first and len(spawned) == 1   # old market served meanwhile
    spawned[0]()
    assert cache.get().price_days["one_piece"].isoformat() == "2026-11-28"


def test_market_cache_keeps_previous_market_when_a_load_fails(state):  # noqa: F811
    from scraper import cardmarket
    now = [0.0]
    cache = web_watch.MarketCache(state, check_every=60, clock=lambda: now[0],
                                  spawn=lambda fn: fn())
    first = cache.get()

    def broken(_):
        raise EOFError("truncated xz")

    cache.loader = broken
    _new_day(state, cardmarket)
    now[0] = 120
    assert cache.get() is first


def test_market_cache_first_load_failure_retries_next_request(state):  # noqa: F811
    calls = []

    def flaky(path):
        calls.append(1)
        if len(calls) == 1:
            raise EOFError("truncated xz")
        return watch.load_market(path)

    cache = web_watch.MarketCache(state, loader=flaky)
    assert cache.get() is None
    assert cache.get() is not None


def _new_day(state, cardmarket):  # noqa: F811
    body = json.dumps({"version": 1, "createdAt": "2026-11-28T09:00:00+0100",
                       "priceGuides": [{"idProduct": 300, "trend": 95.0}]}).encode()
    cardmarket.store(state, "price_guide_18", "priceGuides", body)


def test_watchlist_of_50_long_names_fits_discords_limits(app, key):
    """The worst case: 100-character names, 7-digit ids, five-figure prices, and
    the channel footer — what Discord's 4,096 / 6,000 limits must survive."""
    ctx = app.state.watch
    market = ctx.market.get()
    with closing(watch.connect(ctx.db)) as conn:
        for pid in range(9_000_000, 9_000_050):
            market.items[pid] = watch.Item(pid, "Y*" * 50, "pokemon", "Pokémon Single", None, True)
            market.prices[pid] = watch.Price(None, None, 12345.67, None, None)
            watch.add_watch(conn, user_id="7", username="Alex", guild_id=GUILD,
                            id_product=pid, limit=50)
        watch.set_channel(conn, "7", "123456789012345678")
    embeds = send(TestClient(app), key, cmd("watchlist")).json()["data"]["embeds"]
    assert len(embeds) == 2
    assert embeds[0]["title"].startswith("Tes produits suivis (50/")
    assert sum(e["description"].count("• ") for e in embeds) == 50
    assert "<#123456789012345678>" in embeds[-1]["description"]
    assert "\\*" in embeds[0]["description"]          # markdown escaped
    assert all(len(e["description"]) <= 4096 for e in embeds)
    assert sum(len(e["description"]) + len(e.get("title", "")) for e in embeds) <= 6000


def test_watchlist_clamps_rather_than_overflow(app, key, monkeypatch):
    monkeypatch.setattr(web_watch, "WATCHLIST_NAME_CHARS", 500)
    ctx = app.state.watch
    market = ctx.market.get()
    with closing(watch.connect(ctx.db)) as conn:
        for pid in range(9_000_000, 9_000_050):
            market.items[pid] = watch.Item(pid, "Z" * 200, "pokemon", "Pokémon Single", None, True)
            watch.add_watch(conn, user_id="7", username="Alex", guild_id=GUILD,
                            id_product=pid, limit=50)
    embeds = send(TestClient(app), key, cmd("watchlist")).json()["data"]["embeds"]
    assert sum(len(e["description"]) + len(e.get("title", "")) for e in embeds) <= 6000


def test_unwatch_autocomplete_beyond_25(app, key):
    ctx = app.state.watch
    market = ctx.market.get()
    with closing(watch.connect(ctx.db)) as conn:
        watch.add_watch(conn, user_id="7", username="A", guild_id=GUILD, id_product=777, limit=50)
        for pid in range(5000, 5030):
            market.items[pid] = watch.Item(pid, f"Card {pid}", "pokemon", "Pokémon Single", None, True)
            watch.add_watch(conn, user_id="7", username="A", guild_id=GUILD, id_product=pid, limit=50)
    market._index = None  # products injected after the index was built
    client = TestClient(app)
    empty = [c["value"] for c in send(client, key, complete("unwatch", "")).json()["data"]["choices"]]
    assert len(empty) == 25
    assert empty[0] == "777"                 # dropped from the catalogue: listed first
    assert empty[1:3] == ["5029", "5028"]    # then newest watch first
    typed = send(client, key, complete("unwatch", "card 5001")).json()["data"]["choices"]
    assert [c["value"] for c in typed] == ["5001"]  # typing reaches the oldest


def test_short_escaped_never_splits_an_escape():
    assert web_watch._short_escaped("Sabo") == "Sabo"
    exact = "a" * web_watch.WATCHLIST_NAME_CHARS
    assert web_watch._short_escaped(exact) == exact          # fits: not cut
    cut = web_watch._short_escaped("*" * 100)
    assert len(cut) <= web_watch.WATCHLIST_NAME_CHARS and cut.endswith("\\*…")

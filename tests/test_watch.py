"""scraper/watch.py — the watch record, the market read off the archive, the
cards, and the daily post. Offline: the archive is written into ``tmp_path``
through :func:`scraper.cardmarket.store` (the archive's own writer), and Discord
is a fake that records what it was asked to do."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scraper import cardmarket, watch

DAY = date(2026, 11, 27)


def _store(state_dir, name, rows_key, rows, day):
    body = json.dumps(
        {"version": 1, "createdAt": f"{day.isoformat()}T09:00:00+0100", rows_key: rows}
    ).encode()
    cardmarket.store(state_dir, name, rows_key, body)


def _guide(pid, trend, *, low=None, avg=None, avg30=None):
    return {"idProduct": pid, "idCategory": 1, "avg": avg, "low": low, "trend": trend,
            "avg1": None, "avg7": None, "avg30": avg30}


NONSINGLES_6 = [
    {"idProduct": 100, "name": "Phantom Forces Booster", "idCategory": 52,
     "categoryName": "Pokémon Booster", "idExpansion": 1521, "dateAdded": "2014-11-01 00:00:00"},
    {"idProduct": 101, "name": "Phantom Forces Booster Box", "idCategory": 53,
     "categoryName": "Pokémon Display", "idExpansion": 1521, "dateAdded": "2014-11-01 00:00:00"},
    {"idProduct": 102, "name": "Ascended Heroes Elite Trainer Box", "idCategory": 54,
     "categoryName": "Pokémon Elite Trainer Boxes", "idExpansion": 6395,
     "dateAdded": "2025-11-20 18:00:00"},
]
SINGLES_6 = [
    {"idProduct": 200, "name": "Gengar EX [Dark Corridor]", "idCategory": 51,
     "categoryName": "Pokémon Single", "idExpansion": 1521, "dateAdded": "2014-11-01 00:00:00"},
    {"idProduct": 201, "name": "Gengar EX [Dark Corridor]", "idCategory": 51,
     "categoryName": "Pokémon Single", "idExpansion": 9999, "dateAdded": "2015-01-01 00:00:00"},
]
NONSINGLES_18 = [
    {"idProduct": 300, "name": "Romance Dawn Booster Box", "idCategory": 60,
     "categoryName": "One Piece Booster Boxes", "idExpansion": 5229,
     "dateAdded": "2022-12-01 00:00:00"},
]


@pytest.fixture()
def state(tmp_path):
    """A small archive: catalogue + today's guides, plus day-1 and day-7 guides."""
    _store(tmp_path, "products_nonsingles_6", "products", NONSINGLES_6, DAY)
    _store(tmp_path, "products_singles_6", "products", SINGLES_6, DAY)
    _store(tmp_path, "products_nonsingles_18", "products", NONSINGLES_18, DAY)
    _store(tmp_path, "price_guide_6", "priceGuides",
           [_guide(100, 5.0, low=4.0, avg=5.2), _guide(101, 220.0, low=200.0, avg=210.0),
            _guide(200, 12.0, low=10.0, avg30=11.5)], DAY)
    _store(tmp_path, "price_guide_6", "priceGuides",
           [_guide(101, 200.0), _guide(100, 5.0)], date(2026, 11, 26))
    _store(tmp_path, "price_guide_6", "priceGuides",
           [_guide(101, 250.0)], date(2026, 11, 20))
    _store(tmp_path, "price_guide_6", "priceGuides",
           [_guide(101, 176.0)], date(2026, 10, 28))
    _store(tmp_path, "price_guide_18", "priceGuides", [_guide(300, 90.0)], DAY)
    return tmp_path


@pytest.fixture()
def conn(tmp_path):
    with closing(watch.connect(tmp_path / "watch.db")) as c:
        yield c


# --- the record --------------------------------------------------------------


def test_add_watch_registers_member_and_keeps_order(conn):
    assert watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=101) == "added"
    assert watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=100) == "added"
    assert watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=101) == "already"
    assert watch.watched(conn, "1") == [101, 100]
    assert watch.get_member(conn, "1")["username"] == "Alex"


def test_add_watch_refuses_past_the_limit(conn):
    for pid in range(3):
        watch.add_watch(conn, user_id="1", username="A", guild_id="g", id_product=pid, limit=3)
    assert watch.add_watch(conn, user_id="1", username="A", guild_id="g", id_product=9, limit=3) == "full"
    assert watch.watched(conn, "1") == [0, 1, 2]


def test_remove_watch(conn):
    watch.add_watch(conn, user_id="1", username="A", guild_id="g", id_product=5)
    assert watch.remove_watch(conn, user_id="1", id_product=5) is True
    assert watch.remove_watch(conn, user_id="1", id_product=5) is False
    assert watch.members_with_watches(conn) == []


# --- the market --------------------------------------------------------------


def test_expansion_names_come_from_the_sets_own_boosters():
    assert watch.expansion_names(NONSINGLES_6) == {1521: "Phantom Forces"}


def test_load_market_reads_newest_files(state):
    market = watch.load_market(state)
    assert market.price_days == {"pokemon": DAY, "one_piece": DAY}
    assert market.item(200).expansion == "Phantom Forces"
    assert market.item(201).expansion is None
    assert market.item(300).game == "one_piece"
    assert market.price(101).trend == 220.0


def test_load_market_without_archive_is_none(tmp_path):
    assert watch.load_market(tmp_path) is None


def test_search_ranks_sealed_first_and_ignores_accents(state):
    market = watch.load_market(state)
    ids = [it.id for it in market.search("phantom forcés")]
    assert ids[:2] == [100, 101]        # sealed, name starts with the word, shorter first
    assert set(ids[2:]) == {200}       # the single named via its expansion
    assert [it.id for it in market.search("gengar")] == [200, 201]


def test_search_by_id_and_empty_query(state):
    market = watch.load_market(state)
    assert market.search("#201")[0].id == 201
    newest = [it.id for it in market.search("")]
    assert newest[0] == 102 and 200 not in newest  # newest sealed, no singles
    assert [it.id for it in market.search("", among={200})] == [200]


# --- the cards ---------------------------------------------------------------


def test_format_helpers():
    assert watch.format_eur(1234.5) == "1 234,50 €"
    assert watch.format_eur(None) == "—"
    assert watch.format_change(watch.pct_change(110, 100)) == "+10,0%"
    assert watch.format_change(watch.pct_change(90, 100)) == "−10,0%"
    assert watch.format_change(watch.pct_change(100, 100)) == "0,0%"
    assert watch.pct_change(100, None) is None and watch.pct_change(100, 0) is None


def test_card_for_sealed_uses_plain_average(state):
    market = watch.load_market(state)
    card = watch.build_card(101, market.item(101), market.price(101),
                            trend_1d=200.0, trend_7d=250.0, trend_30d=176.0)
    assert card == {
        "description": (
            "**[Phantom Forces Booster Box]"
            "(https://www.cardmarket.com/fr/Pokemon/Products?idProduct=101)**\n"
            "**200,00 €** · 24h: +10,0% — 7j: −12,0% — 30j: +25,0%\n"
            "-# Tendance 220,00 € · Moy. 210,00 €"
        ),
        "color": watch.COLOR_UP,
    }


def test_card_leaves_out_what_cardmarket_lacks(state):
    """A change with no past price, and a missing low, are dropped rather
    than printed as a dash; a single shows its 30-day average."""
    market = watch.load_market(state)
    card = watch.build_card(200, market.item(200), market.price(200), trend_7d=12.0)
    head, line, small = card["description"].split("\n")
    assert head == "**[Gengar EX (Dark Corridor)](https://www.cardmarket.com/fr/Pokemon/Products?idProduct=200)**"
    assert line == "**10,00 €** · 7j: 0,0%"
    assert small == "-# Tendance 12,00 € · Moy. 30 j 11,50 €"
    assert card["color"] == watch.COLOR_FLAT

    no_low = watch.Price(low=None, avg=None, trend=9.0, avg7=None, avg30=None)
    assert watch.build_card(200, market.item(200), no_low, changes=False)["description"].endswith(
        ")**\n-# Tendance 9,00 €"
    )


def test_card_escapes_and_shortens_names():
    item = watch.Item(id=7, name="*Promo* " + "x" * 200, game="one_piece", category="One Piece Single",
                      expansion="", single=True, added="")
    head = watch.build_card(7, item, None)["description"].split("\n")[0]
    label = head[len("**["): head.index("](")]
    assert label.startswith("\\*Promo\\* ") and label.endswith("…")
    assert len(label) == watch.NAME_CHARS
    assert "OnePiece/Products?idProduct=7" in head


def test_short_term_change_falls_back_over_a_skipped_day(tmp_path):
    """Cardmarket published no guide dated 2026-11-28: the next day's card
    compares with the newest archived guide and labels the real gap."""
    _store(tmp_path, "products_nonsingles_6", "products", NONSINGLES_6, DAY)
    _store(tmp_path, "price_guide_6", "priceGuides", [_guide(101, 250.0)], DAY - timedelta(days=7))
    _store(tmp_path, "price_guide_6", "priceGuides", [_guide(101, 180.0, low=170.0)], DAY)
    market = watch.load_market(tmp_path)

    # Only a guide 7 days back: past MAX_GAP_DAYS, so no short-term change.
    assert watch._Trends(tmp_path, market, {"pokemon": 6}).previous(market.item(101)) == (None, 1)

    _store(tmp_path, "price_guide_6", "priceGuides", [_guide(101, 200.0)], DAY - timedelta(days=2))
    trends = watch._Trends(tmp_path, market, {"pokemon": 6})
    assert trends.previous(market.item(101)) == (200.0, 2)
    card = watch.member_cards(market, [101], trends)[0]
    assert "**170,00 €** · 48h: −10,0% — 7j: −28,0%" in card["description"]
    assert card["color"] == watch.COLOR_DOWN

    # A product absent from the newest earlier guide falls back past it.
    _store(tmp_path, "price_guide_6", "priceGuides", [_guide(100, 5.0)], DAY - timedelta(days=1))
    trends = watch._Trends(tmp_path, market, {"pokemon": 6})
    assert trends.previous(market.item(101)) == (200.0, 2)

    # A damaged guide stops the search rather than pass for a skipped day.
    path = watch.cardmarket.snapshot_path(tmp_path, DAY - timedelta(days=1), "price_guide_6")
    path.write_bytes(b"not xz")
    assert watch._Trends(tmp_path, market, {"pokemon": 6}).previous(market.item(101)) == (None, 1)


def test_gap_label():
    assert [watch.gap_label(d) for d in (1, 2, 3, 6)] == ["24h", "48h", "3j", "6j"]


def test_card_for_unknown_product():
    card = watch.build_card(42, None, None)
    assert card["description"] == (
        "**Produit Cardmarket #42**\nPas de prix Cardmarket aujourd'hui\n-# Absent du catalogue Cardmarket"
    )
    priced = watch.build_card(42, None, watch.Price(low=3.0, avg=None, trend=4.0, avg7=None, avg30=None))
    assert priced["description"] == (
        "**Produit Cardmarket #42**\n**3,00 €**\n-# Absent du catalogue Cardmarket · Tendance 4,00 €"
    )


def test_messages_split_by_ten():
    msgs = watch.build_messages(DAY, [{"title": str(i)} for i in range(23)])
    assert [len(m["embeds"]) for m in msgs] == [10, 10, 3]
    assert msgs[0]["content"].startswith("📈 **Prix Cardmarket du 27/11/2026** — 23 produits suivis (1/3)")


def test_choice_label_fits_discord_limit(state):
    market = watch.load_market(state)
    assert watch.choice_label(market.item(200), market.price(200)) == (
        "Gengar EX [Dark Corridor] · Phantom Forces · 12,00 € · #200"
    )
    long_item = watch.Item(1, "X" * 150, "pokemon", "Pokémon Single", None, True)
    label = watch.choice_label(long_item, None)
    assert len(label) <= 100 and label.endswith("· sans prix · #1")


def test_member_day_waits_for_every_watched_game(state):
    market = watch.load_market(state)
    market.price_days["one_piece"] = date(2026, 11, 26)
    assert watch.member_day(market, [101]) == DAY
    assert watch.member_day(market, [101, 300]) == date(2026, 11, 26)
    market.price_days["one_piece"] = date(2026, 11, 20)  # a broken feed holds nobody back
    assert watch.member_day(market, [101, 300]) == DAY


def test_channel_name():
    assert watch.channel_name("Élodie Ψ ✨", "9") == "prix-elodie"
    assert watch.channel_name("✨", "9") == "prix-9"


# --- the daily post ----------------------------------------------------------


class FakeBot:
    def __init__(self, *, create=True, post_outcomes=None):
        self.create = create
        self.post_outcomes = list(post_outcomes or [])
        self.channels: list[dict] = []
        self.posts: list[tuple[str, dict]] = []

    def create_channel(self, guild_id, *, name, topic=None, parent_id=None):
        if not self.create:
            return None
        cid = f"c{len(self.channels) + 1}"
        self.channels.append({"id": cid, "guild": guild_id, "name": name, "parent": parent_id})
        return cid

    def post_message(self, channel_id, *, content=None, embeds=None):
        outcome = self.post_outcomes.pop(0) if self.post_outcomes else "ok"
        if outcome == "ok":
            self.posts.append((channel_id, {"content": content, "embeds": embeds}))
        return outcome, ("m" if outcome == "ok" else None)


def _daily_posts(bot):
    return [p for p in bot.posts if p[1]["embeds"]]


def test_dispatch_creates_channel_posts_once_per_day(state, conn):
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=101)
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=999)
    market = watch.load_market(state)
    bot = FakeBot()

    report = watch.dispatch_daily(conn, market, bot, state_dir=state, category_id="cat")
    assert report.posted == ["Alex"]
    assert bot.channels == [{"id": "c1", "guild": "g", "name": "prix-alex", "parent": "cat"}]
    welcome, daily = bot.posts
    assert "<@1>" in welcome[1]["content"]
    cards = daily[1]["embeds"]
    assert cards[0]["description"].startswith("**[Phantom Forces Booster Box](")
    assert "**200,00 €** · 24h: +10,0% — 7j: −12,0% — 30j: +25,0%" in cards[0]["description"]
    assert cards[1]["description"].startswith("**Produit Cardmarket #999**")
    assert watch.get_member(conn, "1")["last_posted_day"] == DAY.isoformat()

    again = watch.dispatch_daily(conn, market, bot, state_dir=state)
    assert again.posted == [] and again.up_to_date == 1
    assert len(bot.posts) == 2


def test_dispatch_recreates_a_deleted_channel(state, conn):
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=101)
    watch.set_channel(conn, "1", "old")
    bot = FakeBot(post_outcomes=["missing"])
    report = watch.dispatch_daily(conn, watch.load_market(state), bot, state_dir=state)
    assert report.posted == ["Alex"]
    assert watch.get_member(conn, "1")["channel_id"] == "c1"
    assert _daily_posts(bot)[0][0] == "c1"


def test_dispatch_failure_is_retried_next_run(state, conn):
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=101)
    market = watch.load_market(state)
    report = watch.dispatch_daily(conn, market, FakeBot(create=False), state_dir=state)
    assert report.failed == {"1": "no channel"}
    assert watch.get_member(conn, "1")["last_posted_day"] is None

    watch.set_channel(conn, "1", "c9")
    report = watch.dispatch_daily(conn, market, FakeBot(post_outcomes=["failed"]), state_dir=state)
    assert report.failed == {"1": "failed"}
    assert watch.get_member(conn, "1")["last_posted_day"] is None


def test_run_daily_is_free_until_someone_watches(tmp_path):
    cfg = SimpleNamespace(STATE_DIR=tmp_path, DISCORD_BOT_TOKEN=None)
    assert watch.run_daily(cfg) is None
    assert not (tmp_path / watch.DB_FILENAME).exists()


def test_run_daily_end_to_end(state):
    with closing(watch.connect(watch.db_path(state))) as c:
        watch.add_watch(c, user_id="1", username="A", guild_id="g", id_product=300,
                        now=datetime(2026, 11, 27, tzinfo=timezone.utc))
    bot = FakeBot()
    cfg = SimpleNamespace(STATE_DIR=state, DISCORD_BOT_TOKEN="x", DISCORD_WATCH_CATEGORY_ID=None)
    report = watch.run_daily(cfg, bot=bot)
    assert report.posted == ["A"]
    card = _daily_posts(bot)[0][1]["embeds"][0]
    assert card["description"].startswith(
        "**[Romance Dawn Booster Box](https://www.cardmarket.com/fr/OnePiece/Products?idProduct=300)**"
    )


def test_a_fresh_claim_blocks_a_second_creator(conn):
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=1)
    assert watch._claim(conn, "1", now=1000.0) is True      # the website starts creating
    bot = FakeBot()
    member = watch.get_member(conn, "1")
    assert watch.channel_of(member) is None                 # pending is not a channel
    assert watch.ensure_channel(conn, bot, member, now=1100.0) is None
    assert bot.channels == []                               # the cron did not create a second
    # A claim abandoned by a dead process is taken over after CLAIM_TTL.
    assert watch.ensure_channel(conn, bot, member, now=1000.0 + watch.CLAIM_TTL + 1) == "c1"
    assert watch.get_member(conn, "1")["channel_id"] == "c1"


def test_failed_creation_releases_the_claim(conn):
    watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=1)
    member = watch.get_member(conn, "1")
    assert watch.ensure_channel(conn, FakeBot(create=False), member) is None
    assert watch.get_member(conn, "1")["channel_id"] is None


def test_run_daily_skips_loading_when_everyone_is_up_to_date(state, monkeypatch):
    with closing(watch.connect(watch.db_path(state))) as c:
        watch.add_watch(c, user_id="1", username="A", guild_id="g", id_product=300)
        watch.mark_posted(c, "1", DAY)
    monkeypatch.setattr(watch, "load_market", lambda *a, **k: pytest.fail("loaded"))
    cfg = SimpleNamespace(STATE_DIR=state, DISCORD_BOT_TOKEN="x")
    report = watch.run_daily(cfg, bot=FakeBot())
    assert report.up_to_date == 1 and report.posted == []


class _Resp:
    def __init__(self, status):
        self.status_code = status
        self.ok = status < 400
        self.text = ""

    def json(self):
        return {"id": "m1"}


@pytest.mark.parametrize("status,outcome", [(200, "ok"), (404, "missing"), (403, "failed"), (500, "failed")])
def test_post_message_only_404_means_missing(monkeypatch, status, outcome):
    from scraper.discord_bot import DiscordBot
    bot = DiscordBot("t")
    monkeypatch.setattr(bot, "_call", lambda *a, **k: _Resp(status))
    assert bot.post_message("c", content="x")[0] == outcome


def test_follow_up_messages_are_paced(state, conn):
    for pid in range(23):
        watch.add_watch(conn, user_id="1", username="Alex", guild_id="g", id_product=pid)
    watch.set_channel(conn, "1", "c9")
    pauses = []
    bot = FakeBot()
    report = watch.dispatch_daily(conn, watch.load_market(state), bot, state_dir=state,
                                  sleep=pauses.append)
    assert report.posted == ["Alex"]
    assert [len(p[1]["embeds"]) for p in _daily_posts(bot)] == [10, 10, 3]
    assert pauses == [watch.MESSAGE_PAUSE, watch.MESSAGE_PAUSE]


def test_escape_markdown():
    assert watch.escape_markdown("Sabo *Promo* _x_ a\\") == "Sabo \\*Promo\\* \\_x\\_ a\\\\"

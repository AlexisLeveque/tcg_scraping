"""The status channel: state folding, rendering, and the two-message sync."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from scraper import status
from scraper.models import Game
from scraper.runner import SiteReport
from scraper.watchlist import WatchRule, load_watchlist


class FakeBot:
    """Records every call instead of hitting Discord, so the sync logic can be
    asserted on offline (like the fixture-based scraper tests)."""

    def __init__(self, messages=None, edit_result="ok", can_delete=True):
        self.inbox = messages if messages is not None else []
        self.edit_result = edit_result   # "ok" | "missing" | "failed"
        self.can_delete = can_delete
        self.created: list[dict] = []
        self.edited: list[tuple[str, dict]] = []
        self.deleted: list[str] = []
        self.reactions: list[tuple[str, str]] = []
        self._next_id = 1000

    def fetch_messages(self, channel_id, *, after=None, limit=100):
        if after is None:
            return list(self.inbox)
        return [m for m in self.inbox if int(m["id"]) > int(after)]

    def create_message(self, channel_id, *, embeds):
        self._next_id += 1
        self.created.append(embeds[0])
        return str(self._next_id)

    def edit_message(self, channel_id, message_id, *, embeds):
        if self.edit_result == "ok":
            self.edited.append((message_id, embeds[0]))
        return self.edit_result

    def delete_message(self, channel_id, message_id):
        if not self.can_delete:
            return False
        self.deleted.append(message_id)
        return True

    def add_reaction(self, channel_id, message_id, emoji):
        self.reactions.append((message_id, emoji))
        return True


def _msg(id_, content, *, bot=False):
    return {"id": str(id_), "content": content, "author": {"bot": bot}}


@pytest.fixture
def cfg(tmp_path):
    """A minimal stand-in for the config module."""
    (tmp_path / "watchlist.json").write_text(
        json.dumps([{"keyword": "illustration box", "game": "one_piece"}]),
        encoding="utf-8",
    )
    return SimpleNamespace(
        STATE_DIR=tmp_path,
        SITES=["ultrajeux", "kyzuna"],
        KEYWORDS=["pokemon", "one piece"],
        EXCLUDE_KEYWORDS=["tournoi"],
        WATCHLIST_FILE=tmp_path / "watchlist.json",
        WATCHLIST=load_watchlist(tmp_path / "watchlist.json"),
        DISCORD_BOT_TOKEN="token",
        DISCORD_STATUS_CHANNEL_ID="999",
    )


def bootstrap(cfg, bot):
    """Run the one-off first sync, then forget it happened.

    The first sync deliberately ignores the channel's existing contents (see
    ``test_first_sync_ignores_pre_existing_history``), so every test about
    *handling commands* has to get past it first — same as real life, where the
    dashboards are posted before anyone types anything.
    """
    inbox, bot.inbox = bot.inbox, []
    status.sync([SiteReport(site="ultrajeux", fetched=1)], cfg, bot=bot)
    bot.inbox = inbox
    bot.created.clear()
    bot.edited.clear()


# --- state ------------------------------------------------------------------

def test_failure_streak_grows_and_keeps_last_success():
    """A broken site must show how long it's been down, so its last *successful*
    run can't be overwritten by the failing runs that follow."""
    state = status.update_state({}, [SiteReport(site="a", fetched=5, tracked=2)], ["a"])
    first_success = state["sites"]["a"]["last_success"]

    for _ in range(2):
        state = status.update_state(
            state, [SiteReport(site="a", error="boom")], ["a"]
        )

    entry = state["sites"]["a"]
    assert entry["ok"] is False
    assert entry["consecutive_failures"] == 2
    assert entry["last_success"] == first_success
    assert entry["failing_since"] <= entry["last_run"]


def test_recovery_resets_the_streak():
    state = status.update_state({}, [SiteReport(site="a", error="boom")], ["a"])
    state = status.update_state(state, [SiteReport(site="a", fetched=1)], ["a"])
    assert state["sites"]["a"]["consecutive_failures"] == 0
    assert state["sites"]["a"]["last_error"] is None


def test_closure_clears_a_failure_on_record():
    """hakucards: a DNS outage, then back to its password gate. Nothing reports
    success while the shop is shut, so the closure itself must end the red."""
    state = status.update_state({}, [SiteReport(site="a", fetched=5, tracked=2)], ["a"])
    last_success = state["sites"]["a"]["last_success"]
    state = status.update_state(state, [SiteReport(site="a", error="DNS")], ["a"])

    state = status.update_state(state, [], ["a"], closed=["a"])

    entry = state["sites"]["a"]
    assert entry["ok"] is True
    assert entry["last_error"] is None
    assert entry["consecutive_failures"] == 0
    assert "failing_since" not in entry
    assert entry["last_success"] == last_success  # no catalogue was seen
    embed = status.render_sites_embed(state, ["a"], ["a"])
    assert "🔒" in embed["description"]
    assert "🔴" not in embed["description"]
    assert embed["color"] == status.GREEN
    assert "1/1" in embed["title"]


def test_closed_shop_never_seen_before_renders():
    state = status.update_state({}, [], ["a"], closed=["a"])
    assert "🔒" in status.render_sites_embed(state, ["a"], ["a"])["description"]


def test_closure_keeps_its_start_date_so_the_board_needs_no_edit():
    first = status.update_state({}, [], ["a"], closed=["a"])
    since = first["sites"]["a"]["closed_since"]

    second = status.update_state(first, [], ["a"], closed=["a"])

    assert second["sites"]["a"]["closed_since"] == since
    assert status.render_sites_embed(first, ["a"], ["a"]) == status.render_sites_embed(
        second, ["a"], ["a"]
    )


@pytest.mark.parametrize(
    "report", [SiteReport(site="a", fetched=3), SiteReport(site="a", error="boom")]
)
def test_a_real_run_ends_the_closure(report):
    """The marker must not outlive the closure: a reopened shop reads green, and
    one that breaks afterwards reads red."""
    state = status.update_state({}, [], ["a"], closed=["a"])

    state = status.update_state(state, [report], ["a"])

    assert "closed" not in state["sites"]["a"]
    assert "🔒" not in status.render_sites_embed(state, ["a"], ["a"])["description"]


def test_a_blip_during_a_closure_keeps_its_start_date():
    state = status.update_state({}, [], ["a"], closed=["a"])
    since = state["sites"]["a"]["closed_since"]

    state = status.update_state(state, [SiteReport(site="a", error="timeout")], ["a"])
    state = status.update_state(state, [], ["a"], closed=["a"])

    assert state["sites"]["a"]["closed_since"] == since


def test_a_successful_run_forgets_the_closure_date():
    state = status.update_state({}, [], ["a"], closed=["a"])

    state = status.update_state(state, [SiteReport(site="a", fetched=3)], ["a"])

    assert "closed_since" not in state["sites"]["a"]


# --- rendering --------------------------------------------------------------

def test_sites_embed_lists_failures_first_with_the_error():
    state = status.update_state(
        {},
        [SiteReport(site="kyzuna", fetched=9, tracked=3), SiteReport(site="ultrajeux", error="HTTP 403")],
        ["ultrajeux", "kyzuna"],
    )
    embed = status.render_sites_embed(state, ["ultrajeux", "kyzuna", "givet"], ["ultrajeux", "kyzuna"])
    desc = embed["description"]

    assert desc.index("ultrajeux") < desc.index("kyzuna")  # failing site first
    assert "HTTP 403" in desc
    assert "1/2" in embed["title"]
    assert "givet" in desc and "désactivé" in desc  # registered but not enabled


def test_sites_embed_uses_discord_relative_timestamps():
    """Rendering "il y a 3 min" client-side is what keeps the text stable between
    runs — otherwise every run would trigger a needless edit."""
    state = status.update_state({}, [SiteReport(site="a", fetched=1)], ["a"])
    assert "<t:" in status.render_sites_embed(state, ["a"], ["a"])["description"]


def test_keywords_embed_shows_rules_and_how_to_edit():
    embed = status.render_keywords_embed(
        ["pokemon"],
        ["tournoi"],
        [WatchRule(keyword="dracaufeu ex", game=Game.POKEMON, max_price=90.0, language="fr")],
    )
    desc = embed["description"]
    assert "`pokemon`" in desc and "`tournoi`" in desc
    assert "dracaufeu ex" in desc and "90" in desc and "Pokémon" in desc
    assert "-dracaufeu ex" in desc  # the removal instructions


def test_keywords_embed_renders_deal_rules():
    """Type caps show their per-booster equivalent, which is what makes the
    Pokémon (36-booster) and One Piece (24-booster) display rules comparable."""
    embed = status.render_keywords_embed(
        ["pokemon"],
        [],
        [],
        {
            Game.POKEMON: [("display", 210.0), ("upc", None)],
            Game.ONE_PIECE: [("display", 160.0), ("duopack", 12.0)],
        },
        [
            (Game.POKEMON, ["display"], 36),
            (Game.ONE_PIECE, ["display"], 24),
        ],
        {"EUR": 6.4},
    )
    desc = embed["description"]
    # French decimal comma throughout, matching deals.format_price in alerts.
    assert "< 210 €" in desc and "5,83 €/booster" in desc   # 210 / 36
    assert "< 160 €" in desc and "6,67 €/booster" in desc   # 160 / 24
    assert "< 12 €" in desc and "6,00 €/booster" in desc    # duopack: fixed count 2
    assert "à tout prix" in desc                            # UPC has no cap
    assert "5.83" not in desc                               # no dot decimals
    # The 🔥 per-booster threshold block was deliberately dropped from this
    # embed in c12bf08: the type caps above already show a per-booster figure,
    # so restating the global threshold read as a second, conflicting rule.
    # `thresholds` is still accepted and ignored — passed above to pin that.
    assert "Seuil" not in desc


def test_keywords_embed_omits_deal_rules_when_absent():
    """The section is additive: no rules passed ⇒ the embed renders as before."""
    desc = status.render_keywords_embed(["pokemon"], [], [])["description"]
    # Match the heading render_keywords_embed actually emits — the old wording
    # ("Règles bons plans") was renamed in c12bf08, which left this assertion
    # passing vacuously against a string the embed could no longer contain.
    assert "Règles d'alerte" not in desc and "Seuil" not in desc


# --- sync -------------------------------------------------------------------

def test_disabled_when_unconfigured(cfg):
    """No token/channel ⇒ the feature is entirely inert (no API calls at all)."""
    cfg.DISCORD_BOT_TOKEN = None
    bot = FakeBot()
    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)
    assert bot.created == [] and not (cfg.STATE_DIR / ".status.json").exists()


def test_first_sync_creates_exactly_two_messages(cfg):
    bot = FakeBot()
    status.sync([SiteReport(site="ultrajeux", fetched=3)], cfg, bot=bot)

    assert len(bot.created) == 2
    assert "État des sites" in bot.created[0]["title"]
    assert "recherché" in bot.created[1]["title"]
    saved = json.loads((cfg.STATE_DIR / ".status.json").read_text())
    assert set(saved["messages"]) == {"sites", "keywords"}


def test_first_sync_ignores_pre_existing_history(cfg):
    """Turning the feature on must not execute the channel's back-scroll.

    Without this guard the first run (which has no cursor, so it fetches recent
    history) deleted the owner's messages and turned every line — "salut", "on
    met quoi ici ?" — into a watchlist keyword. It fires exactly once, at the
    worst possible moment, and it is not recoverable.
    """
    history = [_msg(1, "salut"), _msg(2, "on met quoi ici ?"), _msg(3, "test")]
    bot = FakeBot(history)

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)

    assert bot.deleted == []
    assert bot.reactions == []
    assert [r.keyword for r in load_watchlist(cfg.WATCHLIST_FILE)] == ["illustration box"]
    # Came in at the newest message, so later runs act only on what's typed next.
    saved = json.loads((cfg.STATE_DIR / ".status.json").read_text())
    assert saved["cursor"] == "3" and saved["bootstrapped"] is True


def test_commands_are_handled_after_bootstrap(cfg):
    """The workflow the owner asked for: type a keyword, it joins the list above
    and your message disappears, leaving the channel at two messages."""
    bot = FakeBot()
    bootstrap(cfg, bot)
    bot.inbox = [_msg(10, "dracaufeu ex, max 90, pokemon")]

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)

    assert bot.deleted == ["10"]
    rules = load_watchlist(cfg.WATCHLIST_FILE)
    assert {r.keyword for r in rules} == {"illustration box", "dracaufeu ex"}
    added = next(r for r in rules if r.keyword == "dracaufeu ex")
    assert added.max_price == 90.0 and added.game is Game.POKEMON


def test_removal_persists(cfg):
    """With a single, untracked watchlist file, removing a keyword sticks —
    there is no repo copy left to silently restore it on the next run."""
    bot = FakeBot()
    bootstrap(cfg, bot)
    bot.inbox = [_msg(10, "-illustration box")]

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)

    assert load_watchlist(cfg.WATCHLIST_FILE) == []
    assert bot.deleted == ["10"]


def test_unchanged_run_makes_no_edits(cfg):
    """The steady state must cost zero writes — 288 runs/day would otherwise
    mean 288 pointless edits."""
    bot = FakeBot()
    report = SiteReport(site="ultrajeux", fetched=3, tracked=1)
    status.sync([report], cfg, bot=bot)
    bot.created.clear()

    status.sync([report], cfg, bot=bot)
    assert bot.edited == [] and bot.created == []


def test_sync_passes_closed_sites_to_the_board(cfg):
    bot = FakeBot()
    bootstrap(cfg, bot)
    status.sync([SiteReport(site="kyzuna", error="boom")], cfg, bot=bot)
    assert bot.edited[-1][1]["color"] == status.RED

    status.sync([], cfg, closed=["kyzuna"], bot=bot)

    assert bot.edited[-1][1]["color"] == status.GREEN


def test_status_change_triggers_an_edit(cfg):
    bot = FakeBot()
    status.sync([SiteReport(site="ultrajeux", fetched=3)], cfg, bot=bot)
    status.sync([SiteReport(site="ultrajeux", error="HTTP 500")], cfg, bot=bot)

    assert len(bot.edited) == 1
    assert "HTTP 500" in bot.edited[0][1]["description"]


def test_unparseable_message_is_flagged_and_kept(cfg):
    """A typo must stay visible rather than vanishing into a watchlist that
    doesn't do what was meant."""
    bot = FakeBot()
    bootstrap(cfg, bot)
    bot.inbox = [_msg(10, "dracaufeu ex, maxx 90")]

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)

    assert bot.reactions == [("10", "❌")]
    assert bot.deleted == []
    assert [r.keyword for r in load_watchlist(cfg.WATCHLIST_FILE)] == ["illustration box"]


def test_own_dashboard_messages_are_ignored(cfg):
    bot = FakeBot()
    bootstrap(cfg, bot)
    bot.inbox = [_msg(10, "État des sites", bot=True)]

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)
    assert bot.deleted == [] and bot.reactions == []


def test_cursor_advances_even_when_the_delete_fails(cfg):
    """A bot invited without 'Manage Messages' still applies commands, and must
    still move its cursor past them.

    Otherwise the cursor is never persisted, every later run re-fetches the whole
    channel, and a '-keyword' message gets replayed forever — undoing the keyword
    each time the owner re-adds it.
    """
    bot = FakeBot(can_delete=False)
    bootstrap(cfg, bot)
    bot.inbox = [_msg(10, "dracaufeu ex")]

    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)
    saved = json.loads((cfg.STATE_DIR / ".status.json").read_text())
    assert saved["cursor"] == "10"

    # Second run: the message is still sitting there, but must not be re-applied.
    cfg.WATCHLIST = load_watchlist(cfg.WATCHLIST_FILE)
    status.sync([SiteReport(site="ultrajeux")], cfg, bot=bot)
    keywords = [r.keyword for r in load_watchlist(cfg.WATCHLIST_FILE)]
    assert keywords.count("dracaufeu ex") == 1


def test_transient_edit_failure_keeps_the_message_id(cfg):
    """A rate-limited edit must NOT be read as 'the message is gone'.

    Recreating on a 429 leaves the original message orphaned and stale, and the
    channel grows an extra dashboard on every blip — permanently breaking the
    two-message invariant the whole design rests on.
    """
    bot = FakeBot()
    status.sync([SiteReport(site="ultrajeux", fetched=1)], cfg, bot=bot)
    before = json.loads((cfg.STATE_DIR / ".status.json").read_text())["messages"]
    bot.created.clear()

    bot.edit_result = "failed"
    status.sync([SiteReport(site="ultrajeux", fetched=2)], cfg, bot=bot)

    assert bot.created == []  # no duplicate dashboard
    after = json.loads((cfg.STATE_DIR / ".status.json").read_text())["messages"]
    assert after == before  # ids kept, so the next run retries the same messages


def test_deleted_dashboard_message_is_recreated(cfg):
    """If the owner deletes a dashboard message by hand (a real 404), the next
    run must rebuild it instead of editing a message that no longer exists."""
    bot = FakeBot()
    status.sync([SiteReport(site="ultrajeux", fetched=1)], cfg, bot=bot)
    bot.created.clear()

    bot.edit_result = "missing"
    status.sync([SiteReport(site="ultrajeux", fetched=2)], cfg, bot=bot)
    bot.edit_result = "ok"
    status.sync([SiteReport(site="ultrajeux", fetched=3)], cfg, bot=bot)

    assert bot.created  # re-created rather than silently lost

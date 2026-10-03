"""Alarm flow: debounce, throttling, recovery. All offline — the
Discord POST is monkeypatched so nothing hits the network."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from scraper import alarm

WEBHOOK = "https://discord.test/webhook"


class _FakeSend:
    """Stands in for scraper.notify.discord.send_embeds, recording each call's
    embeds so tests can assert what was posted without touching the network."""

    def __init__(self):
        self.calls: list[list[dict]] = []

    def __call__(self, webhook_url, username, embeds, *, content=None):
        self.calls.append(embeds)


@pytest.fixture
def post(monkeypatch):
    fake = _FakeSend()
    monkeypatch.setattr(alarm, "send_embeds", fake)
    return fake


def _titles(post) -> list[str]:
    return [embeds[0]["title"] for embeds in post.calls]


def test_new_error_alarms_once(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1
    assert "givet" in _titles(post)[0]
    assert "🚨" in _titles(post)[0]


def test_same_error_is_throttled(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    # Same error on the very next run -> no second alarm.
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1


def test_changed_error_is_the_same_outage(post, tmp_path):
    """A site flipping between a timeout and a 503 is one outage: the message
    change must not re-open the throttle, or it pings on every flip."""
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    alarm.dispatch({"givet": "different"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1


def test_persistent_error_re_alarms_after_window(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    # Backdate the stored last_alerted so the throttle window has elapsed.
    tracked = alarm._load(tmp_path)
    old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
    tracked["givet"]["last_alerted"] = old
    alarm._save(tmp_path, tracked)

    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 2  # re-alerted after the window


def test_recovery_alarms_and_clears_state(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    # Next run: givet ran and no longer errors -> recovery notice.
    alarm.dispatch({}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 2
    assert "✅" in _titles(post)[1]
    # State cleared, so a later failure alarms fresh rather than being throttled.
    assert alarm._load(tmp_path) == {}


def test_no_recovery_when_site_not_run(post, tmp_path):
    """A failing site that simply wasn't run this time (e.g. --site filter) must
    not be reported as recovered."""
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    alarm.dispatch({}, ["kyzuna"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1  # no recovery for givet
    assert "givet" in alarm._load(tmp_path)  # still tracked


def test_no_webhook_is_noop(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], None, tmp_path, throttle_hours=6)
    assert post.calls == []


def test_post_swallows_network_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(alarm, "send_embeds", boom)
    # Must not raise — alarms are best-effort.
    assert alarm.post(WEBHOOK, title="x") is False


def test_failed_send_does_not_open_throttle_window(monkeypatch, tmp_path):
    """A send that fails must NOT record the alarm as delivered — otherwise the
    site stays silent for the whole throttle window. The next run must retry."""
    n = {"count": 0}

    def flaky(*a, **k):
        n["count"] += 1
        if n["count"] == 1:
            raise RuntimeError("discord down")

    monkeypatch.setattr(alarm, "send_embeds", flaky)
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    # The failure streak is kept, but not as a delivered alarm.
    assert alarm._load(tmp_path)["givet"]["last_alerted"] is None
    # Immediately retried next run (not throttled), and now recorded.
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert n["count"] == 2
    assert alarm._load(tmp_path)["givet"]["last_alerted"] is not None


# --- debounce: failing continuously for N hours before alarming -----------

T0 = datetime(2026, 10, 4, 8, 0, tzinfo=timezone.utc)


def _fail(tmp_path, at_hours, msg="boom", *, site="givet"):
    alarm.dispatch({site: msg}, [site], WEBHOOK, tmp_path, throttle_hours=6,
                   min_failing_hours=6, now=T0 + timedelta(hours=at_hours))


def _ok(tmp_path, at_hours, *, site="givet"):
    alarm.dispatch({}, [site], WEBHOOK, tmp_path, throttle_hours=6,
                   min_failing_hours=6, now=T0 + timedelta(hours=at_hours))


def test_failures_inside_the_window_do_not_alarm(post, tmp_path):
    for h in range(6):  # every hour from 0h to 5h — still under 6h
        _fail(tmp_path, h)
    assert post.calls == []
    assert alarm._load(tmp_path)["givet"]["failures"] == 6


def test_six_hours_of_failure_alarms(post, tmp_path):
    _fail(tmp_path, 0)
    _fail(tmp_path, 5.9)
    assert post.calls == []
    _fail(tmp_path, 6)
    assert len(post.calls) == 1
    assert "🚨" in _titles(post)[0]


def test_outage_that_comes_back_is_silent(post, tmp_path):
    """The whole point: a site down for hours that recovers on its own alarms
    nothing and sends no 'rétabli' either — the owner never knew."""
    for h in range(5):
        _fail(tmp_path, h)
    _ok(tmp_path, 5.5)
    assert post.calls == []
    assert alarm._load(tmp_path) == {}  # streak forgotten


def test_a_success_resets_the_clock(post, tmp_path):
    _fail(tmp_path, 0)
    _fail(tmp_path, 5)
    _ok(tmp_path, 5.5)
    _fail(tmp_path, 6)
    _fail(tmp_path, 11)  # 11h since the first failure, but only 5h straight
    assert post.calls == []
    _fail(tmp_path, 12)
    assert len(post.calls) == 1


def test_streak_survives_a_changed_error(post, tmp_path):
    """Two different errors back to back are still one site that is down."""
    _fail(tmp_path, 0, "timeout")
    _fail(tmp_path, 6, "503 from origin")
    assert len(post.calls) == 1


def test_sparse_runs_are_judged_on_time_not_count(post, tmp_path):
    """A site fetched every ~30 min (philibert) reaches the bar after ~12
    failed runs, not 72 — the debounce is time, not a run count."""
    for h in (0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5, 5.5):
        _fail(tmp_path, h)
    assert post.calls == []
    _fail(tmp_path, 6)
    assert len(post.calls) == 1


def test_a_gap_in_observation_starts_a_fresh_streak(post, tmp_path):
    """Two isolated blips separated by a long gap with no runs (box off, a
    weekend outside philibert's active hours) are not 'down for 6 hours'."""
    _fail(tmp_path, 0)   # Friday 17h
    _fail(tmp_path, 63)  # Monday 8h — nothing ran in between
    assert post.calls == []
    assert alarm._load(tmp_path)["givet"]["failures"] == 1
    for h in range(64, 70):
        _fail(tmp_path, h)
    assert len(post.calls) == 1  # 6h of observed failure on Monday


def test_recovery_after_real_outage_still_notifies(post, tmp_path):
    _fail(tmp_path, 0)
    _fail(tmp_path, 6)
    _ok(tmp_path, 7)
    assert len(post.calls) == 2
    assert "✅" in _titles(post)[1]


def test_corrupt_state_starts_fresh(post, tmp_path):
    (tmp_path / ".alarms.json").write_text("{ not json", encoding="utf-8")
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1  # treated as empty state, alarmed normally

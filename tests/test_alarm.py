"""Alarm flow: throttling, new/changed errors, recovery. All offline — the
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


def test_changed_error_alarms_immediately(post, tmp_path):
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    alarm.dispatch({"givet": "different"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 2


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


def test_volatile_tokens_do_not_defeat_throttle(post, tmp_path):
    """Two messages for the same failure that differ only in volatile tokens
    (timeout seconds, a URL nonce) share a signature -> the second is throttled,
    not re-alarmed. Without this, such a site would flood the alarm channel."""
    alarm.dispatch(
        {"givet": "Read timed out (read timeout=15.02) for url https://givet.fr/a?_=111"},
        ["givet"], WEBHOOK, tmp_path, throttle_hours=6,
    )
    alarm.dispatch(
        {"givet": "Read timed out (read timeout=15.87) for url https://givet.fr/a?_=999"},
        ["givet"], WEBHOOK, tmp_path, throttle_hours=6,
    )
    assert len(post.calls) == 1


# --- debounce: N consecutive failures before alarming ----------------------

def _fail(post, tmp_path, msg="boom", *, site="givet"):
    alarm.dispatch({site: msg}, [site], WEBHOOK, tmp_path, throttle_hours=6,
                   min_consecutive_failures=2)


def _ok(tmp_path, *, site="givet"):
    alarm.dispatch({}, [site], WEBHOOK, tmp_path, throttle_hours=6,
                   min_consecutive_failures=2)


def test_single_failure_does_not_alarm(post, tmp_path):
    _fail(post, tmp_path)
    assert post.calls == []
    assert alarm._load(tmp_path)["givet"]["failures"] == 1


def test_second_consecutive_failure_alarms(post, tmp_path):
    _fail(post, tmp_path)
    _fail(post, tmp_path)
    assert len(post.calls) == 1
    assert "🚨" in _titles(post)[0]


def test_blip_then_success_is_silent(post, tmp_path):
    """The whole point: one failure followed by a good run alarms nothing and
    sends no 'rétabli' either — the owner never knew it blipped."""
    _fail(post, tmp_path)
    _ok(tmp_path)
    assert post.calls == []
    assert alarm._load(tmp_path) == {}  # streak forgotten


def test_alternating_failures_never_alarm(post, tmp_path):
    for _ in range(3):
        _fail(post, tmp_path)
        _ok(tmp_path)
    assert post.calls == []


def test_streak_survives_a_changed_error(post, tmp_path):
    """Two different errors back to back are still a site that is down twice."""
    _fail(post, tmp_path, "timeout")
    _fail(post, tmp_path, "503 from origin")
    assert len(post.calls) == 1


def test_recovery_after_real_outage_still_notifies(post, tmp_path):
    _fail(post, tmp_path)
    _fail(post, tmp_path)
    _ok(tmp_path)
    assert len(post.calls) == 2
    assert "✅" in _titles(post)[1]


def test_corrupt_state_starts_fresh(post, tmp_path):
    (tmp_path / ".alarms.json").write_text("{ not json", encoding="utf-8")
    alarm.dispatch({"givet": "boom"}, ["givet"], WEBHOOK, tmp_path, throttle_hours=6)
    assert len(post.calls) == 1  # treated as empty state, alarmed normally

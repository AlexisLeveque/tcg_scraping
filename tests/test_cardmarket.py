"""scraper/cardmarket.py — the daily price-guide archive. All offline."""

import json
import lzma
from datetime import date

import pytest

from scraper import cardmarket as cm


def _guide(created="2026-11-26T09:08:54+0100", rows=None):
    rows = [{"idProduct": 1, "avg": 2.0, "trend": 2.5}] if rows is None else rows
    return json.dumps({"version": 1, "createdAt": created, "priceGuides": rows}).encode()


def _products(created="2026-11-25T12:38:08+0100"):
    return json.dumps(
        {"version": 1, "createdAt": created, "products": [{"idProduct": 1, "name": "X"}]}
    ).encode()


def _body_for(url, created_guide="2026-11-26T09:08:54+0100"):
    return _guide(created_guide) if "priceGuide" in url else _products()


class FakeFetch:
    """Answers like S3: 304 when the ETag matches, else 200 + body + ETag."""

    def __init__(self, created_guide="2026-11-26T09:08:54+0100", fail=()):
        self.created_guide = created_guide
        self.fail = set(fail)
        self.calls = []

    def __call__(self, url, etag):
        self.calls.append((url, etag))
        if any(f in url for f in self.fail):
            raise RuntimeError("boom")
        body = _body_for(url, self.created_guide)
        tag = f'"{hash(body)}"'
        if etag == tag:
            return 304, b"", etag
        return 200, body, tag


TODAY = date(2026, 11, 26)


def test_sources_cover_both_games_and_three_files_each():
    names = [s.name for s in cm.sources()]
    assert names[:2] == ["price_guide_6", "price_guide_18"]
    assert set(names) == {
        "price_guide_6", "price_guide_18",
        "products_singles_6", "products_nonsingles_6",
        "products_singles_18", "products_nonsingles_18",
    }


def test_collect_archives_by_created_at_day_byte_for_byte(tmp_path):
    report = cm.collect(tmp_path, fetch=FakeFetch(), today=TODAY)
    assert not report.errors
    guide = tmp_path / "cardmarket" / "2026-11-26" / "price_guide_6.json.xz"
    assert lzma.decompress(guide.read_bytes()) == _guide()
    # The product lists carry yesterday's createdAt and are filed there.
    assert (tmp_path / "cardmarket" / "2026-11-25" / "products_singles_18.json.xz").exists()
    assert cm.read_snapshot(guide)["priceGuides"][0]["idProduct"] == 1


def test_second_run_is_conditional_and_writes_nothing(tmp_path):
    fetch = FakeFetch()
    cm.collect(tmp_path, fetch=fetch, today=TODAY)
    fetch.calls.clear()
    report = cm.collect(tmp_path, fetch=fetch, today=TODAY)
    assert not report.archived and not report.errors
    assert all(etag for _, etag in fetch.calls)  # every request carried If-None-Match
    assert len(report.unchanged) == 6


def test_a_day_once_written_is_never_replaced(tmp_path):
    cm.collect(tmp_path, fetch=FakeFetch(), today=TODAY)
    path = cm.snapshot_path(tmp_path, TODAY, "price_guide_6")
    before = path.read_bytes()
    # Same day, different content, no ETag memory: still not overwritten.
    (tmp_path / "cardmarket" / ".etags.json").unlink()
    day, written = cm.store(tmp_path, "price_guide_6", "priceGuides",
                            _guide(rows=[{"idProduct": 9}]))
    assert (day, written) == (TODAY, False)
    assert path.read_bytes() == before


@pytest.mark.parametrize("body", [
    b"<html>Access denied</html>",
    b"[]",
    json.dumps({"createdAt": "2026-11-26T09:08:54+0100", "priceGuides": []}).encode(),
    json.dumps({"createdAt": "yesterday", "priceGuides": [{"idProduct": 1}]}).encode(),
])
def test_invalid_bodies_are_never_archived(tmp_path, body):
    fetch = lambda url, etag: (200, body if "price_guide_6" in url else _body_for(url), '"x"')
    report = cm.collect(tmp_path, fetch=fetch, today=TODAY)
    assert "price_guide_6" in report.errors
    assert not list((tmp_path / "cardmarket").glob("*/price_guide_6.json.xz"))
    # ...and its ETag is not remembered, so the next run downloads it again.
    etags = json.loads((tmp_path / "cardmarket" / ".etags.json").read_text())
    assert "price_guide_6" not in etags
    assert "price_guide_18" in etags


def test_one_failing_file_does_not_stop_the_others(tmp_path):
    report = cm.collect(tmp_path, fetch=FakeFetch(fail={"products_singles_6"}), today=TODAY)
    assert set(report.errors) == {"products_singles_6"}
    assert len(report.archived) == 5


def test_created_at_day_ignores_the_box_timezone():
    # 00:30 in Paris is still the 26th there, though it is the 25th in UTC.
    _, day = cm.parse_snapshot(_guide("2026-11-26T00:30:00+0100"), "priceGuides")
    assert day == date(2026, 11, 26)


def test_a_feed_that_stops_refreshing_is_an_error(tmp_path):
    fetch = FakeFetch(created_guide="2026-11-20T09:00:00+0100")
    report = cm.collect(tmp_path, fetch=fetch, today=TODAY)
    assert "stale" in report.errors["price_guide_6"]
    assert "stale" in report.errors["price_guide_18"]
    # Still archived: an old day we did not hold is still history.
    assert cm.snapshot_path(tmp_path, date(2026, 11, 20), "price_guide_6").exists()


def test_ingest_files_external_copies_by_their_own_date(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "price_guide_18.json").write_bytes(_guide("2025-03-01T09:00:00+0100"))
    (src / "products_nonsingles_6.json.xz").write_bytes(lzma.compress(_products()))
    assert cm.ingest(tmp_path, src / "price_guide_18.json") == (
        "price_guide_18", date(2025, 3, 1), True)
    assert cm.ingest(tmp_path, src / "price_guide_18.json")[2] is False
    assert cm.ingest(tmp_path, src / "products_nonsingles_6.json.xz")[1] == date(2026, 11, 25)


def test_ingest_refuses_a_file_it_cannot_name(tmp_path):
    bad = tmp_path / "prices.json"
    bad.write_bytes(_guide())
    with pytest.raises(cm.SnapshotError):
        cm.ingest(tmp_path, bad)


def test_summary(tmp_path):
    assert cm.summary(tmp_path)["days"] == 0
    cm.collect(tmp_path, fetch=FakeFetch(), today=TODAY)
    s = cm.summary(tmp_path)
    assert (s["days"], s["first"], s["last"]) == (2, "2026-11-25", "2026-11-26")
    assert s["bytes"] > 0


def test_a_different_body_for_a_held_day_is_logged_not_kept(tmp_path, caplog):
    cm.store(tmp_path, "price_guide_6", "priceGuides", _guide())
    with caplog.at_level("WARNING"):
        cm.store(tmp_path, "price_guide_6", "priceGuides", _guide())  # identical: quiet
        assert not caplog.records
        cm.store(tmp_path, "price_guide_6", "priceGuides", _guide(rows=[{"idProduct": 9}]))
    assert "different body was not kept" in caplog.text


def test_created_at_tolerates_fractional_seconds():
    _, day = cm.parse_snapshot(_guide("2026-12-01T09:08:54.123+01:00"), "priceGuides")
    assert day == date(2026, 12, 1)

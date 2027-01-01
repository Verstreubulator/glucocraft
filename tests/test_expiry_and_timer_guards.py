# License: AGPL-3.0-only (LICENSE).
"""Guards of the core: an unreadable expiry number, an expiry that moves by one day, a failing notice check and a
missing recorder.

- An expiry entity's number that gives no representable time (an epoch in micro- or nanoseconds, "inf", "nan", a huge
  time left) is "unrecognized" like any other unreadable state; reading it never raises, also not at setup.
- An expiry in whole days left that moves by one local day is no new sensor, also on the day of 25 hours when the clocks
  go back and where they go forward at midnight; nor is an entity that stays at "0 d" after the expiry.
- A warm-up that began while the clock was ahead ends with the first reading after the clock is right again; a start with
  the clock behind leaves the warm-up's start as it is.
- The readings imported after the clock was behind are in every statistic at once, Change Over Time included.
- A fault in a source-notice check never skips the timer's save of new readings and its entity refresh.
- Without Home Assistant's recorder (it is optional) the history import is skipped quietly: no error in the log and no
  Repairs notice, also not at the catch-up after the clock was behind.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import types
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from glucocraft import coordinator as co
from glucocraft import expiry as ex
from glucocraft import history_import as hi

from test_settings_harness import entry, make_hass, state


def _set_up(tmp_path, monkeypatch, **changes):
    """A coordinator set up as at a start, with an empty store and no history import."""

    async def no_import(*args, **kw):
        return 0

    monkeypatch.setattr(co, "async_import_history", no_import)
    hass = make_hass(tmp_path)
    for entity_id, value in changes.pop("states", {}).items():
        hass.states.d[entity_id] = value
    c = co.GlucoCraftCoordinator(hass, "t", entry(glucose_entity="sensor.p", **changes))
    c.hass = hass
    c._schedule_state_save = lambda: None
    asyncio.run(c.async_setup())
    return c


@pytest.mark.parametrize(
    ("value", "unit"),
    [
        ("1.7e15", None),  # an epoch in microseconds
        ("1.7e18", None),  # an epoch in nanoseconds
        ("inf", None),
        ("1e400", None),  # read as inf
        ("inf", "h"),
        ("nan", "min"),
        ("1e300", "h"),  # a time left far beyond any date
        ("1e12", "d"),  # whole days left far beyond any date
        ("-1e15", "min"),
    ],
)
def test_an_expiry_number_with_no_representable_time_is_unrecognized(value, unit):
    attributes = {"unit_of_measurement": unit} if unit else {}
    assert ex.parse_expiry(types.SimpleNamespace(state=value, attributes=attributes)) == (None, "unrecognized")


def test_an_unreadable_expiry_number_does_not_stop_setup(tmp_path, monkeypatch):
    c = _set_up(
        tmp_path,
        monkeypatch,
        sensor_expiry_entity="sensor.expiry",
        states={"sensor.expiry": state("1.7e15")},
    )
    assert c.expiry() == (None, "unrecognized")
    assert c.display_status  # the Status and Spoken summary sensors read it


@pytest.fixture
def before_2026(monkeypatch):
    """The clock at the end of 2025, before every expiry of the tests below."""
    monkeypatch.setattr(ex.dt_util, "utcnow", lambda: datetime(2025, 12, 28, 12, tzinfo=UTC))


ZONES = ["America/Los_Angeles", "Europe/Berlin", "Australia/Lord_Howe", "America/Santiago", "Africa/Cairo", "UTC"]


@pytest.mark.usefixtures("before_2026")
@pytest.mark.parametrize("zone", ZONES)
def test_an_expiry_one_local_day_later_is_no_new_sensor(tmp_path, monkeypatch, zone):
    """An entity that lowers its whole days left a while after midnight gives an expiry one day later until then. On
    every day of a year, that is no new sensor; an expiry two days later is one."""
    tz = ZoneInfo(zone)
    monkeypatch.setattr(ex.dt_util, "DEFAULT_TIME_ZONE", tz)
    c = _set_up(tmp_path, monkeypatch)
    for day in range(365):
        today, next_day, second_day = (
            ex.whole_days_left_expiry(day + later, datetime(2026, 1, 1, 12, tzinfo=tz)) for later in (0, 1, 2)
        )
        for expiry, new_sensor in ((next_day, False), (second_day, True)):
            c._last_expiry, c.sensor_warming_up = today, False
            c._check_new_sensor(expiry)
            assert c.sensor_warming_up is new_sensor, (today, expiry)


@pytest.mark.usefixtures("before_2026")
@pytest.mark.parametrize(("seconds", "new_sensor"), [(86400, False), (86401, True), (-86401, False)])
def test_a_new_sensor_is_an_expiry_more_than_a_day_later(tmp_path, monkeypatch, seconds, new_sensor):
    c = _set_up(tmp_path, monkeypatch)
    before = datetime(2026, 6, 10, 8, 30, tzinfo=UTC)
    c._last_expiry = before
    c._check_new_sensor(datetime.fromtimestamp(before.timestamp() + seconds, UTC))
    assert c.sensor_warming_up is new_sensor


@pytest.mark.parametrize("days", [1, 2, 3, 30])
def test_an_entity_that_stays_at_0_days_is_no_new_sensor(tmp_path, monkeypatch, days):
    """ "0 d" is read as the end of today, so the saved expiry of `days` days ago is that much earlier."""
    c = _set_up(tmp_path, monkeypatch)
    zero = types.SimpleNamespace(state="0", attributes={"unit_of_measurement": "d"})
    expiry, _ = ex.parse_expiry(zero)
    c._last_expiry = expiry - timedelta(days=days)
    c._check_new_sensor(expiry)
    assert c.sensor_warming_up is False and c._last_expiry == expiry


def test_a_start_with_the_clock_behind_keeps_the_warm_ups_start(tmp_path, monkeypatch):
    c = _set_up(tmp_path, monkeypatch)
    now = int(time.time())
    assert c._process_locked("sensor.p", "P", 120.0, now - 1500, True) == 2
    for behind in (7200, 30 * 3600):
        c.sensor_warming_up, c.warmup_started_at = True, now - 1200
        c._end_overlong_warmup(now - behind)
        assert c.sensor_warming_up is True and c.warmup_started_at == now - 1200, behind
        c._end_overlong_warmup(now)
        assert c.sensor_warming_up is True and c.warmup_started_at == now - 1200, behind


def test_a_warm_up_start_a_little_later_than_the_clock_is_kept(tmp_path, monkeypatch):
    c = _set_up(tmp_path, monkeypatch)
    saved, now = [], int(time.time())
    c._schedule_state_save = lambda: saved.append(c.warmup_started_at)
    c.sensor_warming_up, c.warmup_started_at = True, now + c.CLOCK_MARGIN_SECONDS
    c._end_overlong_warmup(now)
    assert c.warmup_started_at == now + c.CLOCK_MARGIN_SECONDS and saved == []
    c.warmup_started_at += 1
    c._end_overlong_warmup(now)
    assert saved == [now]  # corrected, and the corrected start is saved


def test_a_warm_up_that_began_while_the_clock_was_ahead_ends(tmp_path, monkeypatch):
    c = _set_up(tmp_path, monkeypatch)
    now = int(time.time())
    c.sensor_warming_up, c.warmup_started_at = True, now + 5 * 86400
    c._end_overlong_warmup(now)
    assert c.sensor_warming_up is True and c.warmup_started_at == now  # the warm-up goes on, from now
    assert c._process_locked("sensor.p", "P", 120.0, now + 60, True) == 2
    assert c.sensor_warming_up is False and c.warmup_started_at == 0


def test_a_failing_notice_check_does_not_skip_the_timers_save_and_refresh(tmp_path, monkeypatch, caplog):
    c = _set_up(tmp_path, monkeypatch)

    def full(fd):
        raise OSError(28, "No space left on device")

    # a reading whose own save fails stays in memory: the timer's save is the next try
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", full)
        assert c._process_locked("sensor.p", "P", 120.0, int(time.time()) - 60, True) == 2
    assert c.storage.dirty

    def broken():
        raise ValueError("a state of an unexpected form")

    refreshed = []
    monkeypatch.setattr(c, "_check_source_notices", broken)
    monkeypatch.setattr(c, "async_set_updated_data", refreshed.append)
    c._ticks = 4  # the next tick is a 5-minute one: statistics and source notices
    with caplog.at_level(logging.WARNING):
        asyncio.run(c._async_tick())
    assert "source notices not checked" in caplog.text
    assert not c.storage.dirty and c.storage.reading_count == 1  # the new reading was saved
    assert refreshed  # and the entities were refreshed


def test_without_a_recorder_the_history_import_is_skipped_quietly(tmp_path, monkeypatch, caplog):
    """The recorder is optional (manifest.json after_dependencies): without it neither the setup's history import nor
    the catch-up after the clock was behind runs, and nothing is logged as an error. The same import, run without a
    recorder, logs an error and opens a notice: that is what the check prevents."""
    issues = []
    monkeypatch.setattr(hi, "_history_issue", lambda hass, error: issues.append(error))
    hass = make_hass(tmp_path, components=())
    c = co.GlucoCraftCoordinator(hass, "t", entry(glucose_entity="sensor.p"))
    c.hass = hass
    c._schedule_state_save = lambda: None
    with caplog.at_level(logging.DEBUG):
        asyncio.run(c.async_setup())
        c._catch_up_after = 0  # readings were refused while the clock was behind
        assert asyncio.run(c.async_catch_up()) == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert issues == [] and "history import" not in caplog.text
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        assert asyncio.run(hi.async_import_history(hass, "sensor.p", c.storage)) == 0
    assert "Failed to retrieve history" in caplog.text and len(issues) == 1


@pytest.mark.parametrize(("components", "imports"), [((), 0), (("recorder",), 2)])
def test_the_history_import_runs_only_with_the_recorder(tmp_path, monkeypatch, components, imports):
    calls = []

    async def fake_import(*args, after=None, **kw):
        calls.append(after)
        return 0

    monkeypatch.setattr(co, "async_import_history", fake_import)
    hass = make_hass(tmp_path, components=components)
    c = co.GlucoCraftCoordinator(hass, "t", entry(glucose_entity="sensor.p"))
    c.hass = hass
    c._schedule_state_save = lambda: None
    asyncio.run(c.async_setup())  # an empty store: the history import
    c._catch_up_after = 0
    asyncio.run(c.async_catch_up())  # the readings after the newest stored one
    assert calls == [None, 0][:imports]

# License: AGPL-3.0-only (LICENSE).
"""What GlucoCraft takes from its sources at a start, live and from the recorder.

Rules under test:
- At a start, a source whose state carries its own measurement time is read at once: the reading made while Home
  Assistant was down is the current value, with its own time, before the source sends the next one.
- The limits a source has shown itself ("Above 400 mg/dL") are kept across a restart.
- Live readings whose source has no usable time under the attribute name set open the Repairs notice after NO_TIME_RUN
  readings in a row, and not before.
- The history import reads the recorder in parts; a state recorded exactly where two parts meet is imported, once.
"""

from __future__ import annotations

import asyncio
import time
import types
from datetime import UTC, datetime

from glucocraft import const as C
from glucocraft import coordinator as co
from glucocraft import history_import as hi

import ha_stub
from test_clock_and_sources import issues  # noqa: F401 (the fixture)
from test_settings_harness import PRIMARY, build, entry, make_hass, state


def _started(tmp_path, monkeypatch, *, source=None, saved=None):
    """A coordinator after its own setup, with an empty recorder; source: the primary's state, saved: what the last run
    kept in the state store."""

    async def nothing_recorded(*_args, **_kw):
        return 0

    monkeypatch.setattr(co, "async_import_history", nothing_recorded)
    if saved is not None:
        monkeypatch.setitem(ha_stub.STORE_DATA, "glucocraft.t_state", saved)
    hass = make_hass(tmp_path)
    if source is not None:
        hass.states.d[PRIMARY] = source
    c = co.GlucoCraftCoordinator(hass, "t", entry(**{C.CONF_GLUCOSE_ENTITY: PRIMARY}))
    c.hass = hass
    c._schedule_state_save = lambda: None
    asyncio.run(c.async_setup())
    return c


def test_a_reading_with_its_own_time_is_taken_at_the_start(tmp_path, monkeypatch):
    measured = int(time.time()) - 120
    when = datetime.fromtimestamp(measured, UTC).isoformat()
    source = state(123, unit_of_measurement="mg/dL", measurement_timestamp=when)
    c = _started(tmp_path, monkeypatch, source=source)
    assert [(r.timestamp, r.raw) for r in c.storage.readings] == [(measured, 123.0)]
    assert (c.current_glucose, c.last_reading_ts, c.no_current_data) == (123.0, measured, False)


def test_the_limits_a_source_has_shown_are_kept_across_a_restart(tmp_path, monkeypatch):
    c = _started(tmp_path, monkeypatch, saved={"learned_limits": {PRIMARY: {"upper": 400}}})
    assert c._source_limits(PRIMARY)["upper"] == 400
    assert c._state_data()["learned_limits"] == {PRIMARY: {"upper": 400}}  # and kept for the next one


def test_live_readings_without_a_usable_time_open_the_notice(tmp_path, issues):  # noqa: F811 (the fixture)
    run = build(tmp_path, entry(**{C.CONF_GLUCOSE_ENTITY: PRIMARY, C.CONF_PRIMARY_TIME_ATTR: "no_such_attribute"}))
    notice = f"{co.TIME_ATTRIBUTE_ISSUE_PREFIX}{PRIMARY}"
    for k in range(run.c.NO_TIME_RUN):
        assert notice not in issues.open, k
        run.push(PRIMARY, 120 + k)
    assert notice in issues.open


def test_a_state_recorded_where_two_parts_of_the_import_meet_is_imported_once():
    start = 1_793_000_000
    part = hi._FETCH_SECONDS
    times = [start + 600, start + part - 0.5, start + part, start + part + 1, start + 2 * part]
    recorded = [types.SimpleNamespace(last_updated=datetime.fromtimestamp(t, UTC)) for t in times]
    parsed = []

    async def fetch(begin, end):
        """As the recorder: the states after `begin` and before `end`."""
        return [s for s in recorded if begin < s.last_updated.timestamp() < end]

    def to_rows(states, _newest):
        parsed.extend(s.last_updated.timestamp() for s in states)
        return [(s.last_updated.timestamp(), 100.0, None) for s in states]

    rows = asyncio.run(hi._rows_between(fetch, to_rows, start, start + 2 * part + 60))
    assert sorted(rows) == times
    assert parsed == times  # each state is parsed once

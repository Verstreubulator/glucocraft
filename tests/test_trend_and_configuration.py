# License: AGPL-3.0-only (LICENSE).
"""coordinator.py: the trend arrow, the rate of change and the 5-minute change are cleared while the data are not
current; the configuration() contract (resolved values + *_setting, no Terms record, the integration version, no
glucose-level notification setting (a stored one is ignored)). The rate of change and the 5-minute change are per the
time between the readings averaged, so that readings a few seconds early or late, missing readings, gaps and LO / HI
readings leave the rate of a straight line as it is."""

from __future__ import annotations

import random
import time
import types
from datetime import UTC, datetime, timedelta

import pytest
from glucocraft import sensor as se

from conftest import add_reading, real_coordinator


def settings_coordinator(tmp_path, config=None, country="US", language="en"):
    """A coordinator with sensor.p in use, the settings `config` and Home Assistant's country and language."""
    return real_coordinator(
        tmp_path,
        country=country,
        language=language,
        _settings=dict(config or {}),
        entry_id="e1",
        active_source_entity="sensor.p",
        active_source="P",
    )


def rising(c, rate=1.5, minutes=60):
    """Readings every 5 minutes up to now, rising `rate` mg/dL per minute; the newest is processed."""
    now = int(time.time())
    for k in range(minutes // 5, -1, -1):
        t = now - k * 300
        c._process_reading(100 + rate * (minutes - k * 5), t, "sensor.p", "P", True)
    return now


def assert_shown(c):
    assert c.slope is not None and c.change_5min is not None
    assert c.trend_arrow == "↗" and c.trend_description == "Rising"
    assert c.trend_angle is not None and c.delta_5min is not None


def assert_cleared(c):
    assert c.slope is None and c.change_5min is None
    assert c.trend_arrow == "" and c.trend_description == "Unknown"
    assert c.trend_angle is None and c.delta_5min is None


def test_shown_while_current(tmp_path):
    c = settings_coordinator(tmp_path)
    rising(c)
    assert c.display_status == "current"
    assert_shown(c)


def test_cleared_when_no_current_data_and_back(tmp_path):
    c = settings_coordinator(tmp_path)
    rising(c)
    c.no_current_data = True  # the tick found no new reading
    assert c.display_status == "no_current_data"
    assert_cleared(c)
    c.no_current_data = False  # values were kept, shown again once current
    assert_shown(c)


def test_cleared_during_warm_up(tmp_path):
    c = settings_coordinator(tmp_path)
    rising(c)
    c.sensor_warming_up = True
    assert c.display_status == "warm_up"
    assert_cleared(c)


def test_cleared_without_data(tmp_path):
    c = settings_coordinator(tmp_path)
    c.slope, c.change_5min, c.trend_arrow, c.trend_description = 1.5, 7.0, "↗", "Rising"
    assert c.display_status == "no_data"
    assert_cleared(c)


@pytest.mark.parametrize(
    "hours,status,shown", [(-1, "expired", True), (2, "expiring_soon", True), (72, "current", True)]
)
def test_expiry(tmp_path, hours, status, shown):
    """The trend follows the data, not the status: after the stated expiry, while readings still arrive (no current
    data off), the slope, the 5-minute delta and the arrow are shown."""
    c = settings_coordinator(tmp_path)
    rising(c)
    c._expiry_entity = "sensor.expiry"
    exp = (datetime.fromtimestamp(time.time(), UTC) + timedelta(hours=hours)).replace(microsecond=0).isoformat()
    c.hass.states.d["sensor.expiry"] = types.SimpleNamespace(state=exp, attributes={})
    assert c.display_status == status
    (assert_shown if shown else assert_cleared)(c)


def test_the_trend_gate_is_the_flag_and_the_warm_up(tmp_path):
    """coordinator.trend_current = not no_current_data and not warm-up, whatever the status."""
    c = settings_coordinator(tmp_path)
    rising(c)
    for no_current, warming, shown in ((False, False, True), (True, False, False), (False, True, False)):
        c.no_current_data, c.sensor_warming_up = no_current, warming
        assert c.trend_current is shown
        (assert_shown if shown else assert_cleared)(c)


def test_sensor_entities_show_the_cleared_values(tmp_path):
    c = settings_coordinator(tmp_path)
    rising(c)

    def ent(cls):
        e = cls.__new__(cls)
        e.coordinator = c
        return e

    d5, arrow = ent(se.GlucoCraftDelta5Min), ent(se.GlucoCraftTrendArrow)
    assert d5.native_value is not None and arrow.native_value == "↗"
    assert arrow.extra_state_attributes["angle"] is not None and "rate_per_min" not in arrow.extra_state_attributes
    c.no_current_data = True
    assert d5.native_value is None and arrow.native_value is None
    attrs = arrow.extra_state_attributes
    assert attrs["angle"] is None and attrs["description"] == "Unknown"
    assert d5.extra_state_attributes["value_mgdl"] is None


def test_trend_word_from_the_stored_slope_after_a_restart(tmp_path):
    """_apply_adaptive works on the stored values even while the data are stale (no trend word lost)."""
    c = settings_coordinator(tmp_path)
    t = rising(c)
    c.no_current_data = True
    c._apply_adaptive(t)
    c.no_current_data = False
    assert_shown(c)


# ------------------------------------------------------------------------------------------------ the rate by time
T0 = 1_790_000_000


def line(tmp_path, seconds, rate, limits=()):
    """A coordinator with readings at T0 + `seconds` on a straight line of `rate` mg/dL per minute; those at `limits`
    are HI readings. Returns it and the newest reading's time."""
    c = real_coordinator(tmp_path)
    for s in seconds:
        hi = s in limits
        add_reading(c.storage, T0 + s, 400.0 if hi else 200.0 + rate * s / 60, limit="high" if hi else None)
    return c, T0 + max(seconds)


EVERY_5_MINUTES = tuple(range(0, 3601, 300))
EVERY_MINUTE = tuple(range(0, 3601, 60))


@pytest.mark.parametrize("rate", [-1.0, 1.0, 2.5])
@pytest.mark.parametrize(
    "seconds, limits",
    [
        (EVERY_5_MINUTES, ()),
        (EVERY_MINUTE, ()),
        (tuple(s + (-1) ** k for k, s in enumerate(EVERY_5_MINUTES)), ()),  # one second early or late in turn
        (tuple(s + (k * 7) % 11 - 5 for k, s in enumerate(EVERY_MINUTE)), ()),
        (tuple(s for s in EVERY_5_MINUTES if s != 3300), ()),  # a missing reading
        (tuple(s for s in EVERY_5_MINUTES if s not in (2400, 2700)), ()),
        (tuple(s for s in EVERY_MINUTE if not 2700 < s < 3600), ()),  # the first reading after a gap
        (tuple(s for s in EVERY_MINUTE if not 2100 < s < 3300), ()),
        ((*range(0, 1501, 300), 3600), ()),  # one earlier window only, 35 minutes before
        (EVERY_5_MINUTES, (3000, 3300)),  # readings at the sensor's limit have no value and no time
        (EVERY_MINUTE, tuple(range(2700, 3301, 60))),
    ],
)
def test_a_straight_line_has_its_own_rate_whatever_the_reading_times(tmp_path, seconds, limits, rate):
    c, last = line(tmp_path, seconds, rate, limits)
    _, slope, change, _, window = c._adaptive(last)
    assert slope == pytest.approx(rate, abs=1e-9)
    # no change without a measured reading in the window that ended 5 minutes earlier (after some of the gaps)
    earlier = [s for s in seconds if s not in limits and 300 <= last - T0 - s < 300 + window]
    assert change == (pytest.approx(5 * rate, abs=1e-9) if earlier else None)


def test_a_reading_one_second_late_does_not_change_the_word_or_the_delta(tmp_path):
    """The readings' own rate, 0.9 mg/dL per minute, is "Changing Slowly" however the seconds fall."""
    for name, late in (("exact", 0), ("late", 1)):
        seconds = [s + (late if s == 2700 else 0) for s in EVERY_5_MINUTES]
        c, last = line(tmp_path / name, seconds, 0.9)
        c._apply_adaptive(last)
        c.no_current_data = False
        assert c.trend_description == "Changing Slowly"
        assert c.change_5min == pytest.approx(4.5, abs=1e-9)


@pytest.mark.parametrize("step", [60, 300])
@pytest.mark.parametrize("rate, cap", [(12.0, 8.0), (-12.0, -8.0)])
def test_the_rate_is_capped_after_it_is_taken_per_minute(tmp_path, step, rate, cap):
    seconds = [s for s in range(0, 1801, step) if s != 1500]
    c, last = line(tmp_path, seconds, rate)
    assert c._adaptive(last)[1] == cap


def test_noise_gives_no_larger_error_with_readings_missing(tmp_path):
    """Random noise of 3 mg/dL on a steady level, every fourth reading missing on average: the rate stays within the
    middle trend category."""
    rnd = random.Random(5)
    for step in (60, 300):
        c = real_coordinator(tmp_path / str(step))
        for s in range(0, 6 * 3600, step):
            if rnd.random() >= 0.25:
                add_reading(c.storage, T0 + s + rnd.randint(-2, 2), round(150 + rnd.gauss(0, 3)))
        for r in c.storage.readings:
            ad = c._adaptive(r.timestamp)
            if r.timestamp >= T0 + 2400 and ad[1] is not None:
                assert abs(ad[1]) < 0.95


# ------------------------------------------------------------------------------------------------ configuration()
REGIONAL = ("time_format", "date_format", "first_weekday", "decimal_separator", "a1c_unit", "paper_size")


def test_configuration_contract_automatic(tmp_path):
    c = settings_coordinator(tmp_path, {"glucose_entity": "sensor.p"}, country="DE", language="de")
    cfg = c.configuration()
    assert {k: cfg[k] for k in REGIONAL} == {
        "time_format": "24",
        "date_format": "DMY",
        "first_weekday": 0,
        "decimal_separator": ",",
        "a1c_unit": "both",
        "paper_size": "a4",
    }
    assert {k: cfg[f"{k}_setting"] for k in REGIONAL} == {k: "auto" for k in REGIONAL}
    assert "terms" not in cfg  # no Terms of Use and no acceptance record
    assert cfg["integration_version"] is None
    assert "test_notifications" not in cfg and "direction_entity" not in cfg  # removed settings
    assert "glucose" not in cfg["notifications"]  # no glucose notifications


def test_configuration_contract_explicit(tmp_path):
    conf = {
        "time_format": "12",
        "date_format": "ymd",
        "first_weekday": "saturday",
        "decimal_separator": "point",
        "a1c_unit": "mmol_mol",
        "paper_size": "letter",
        "terms_version": "1.0",  # not a setting: ignored
        "direction_entity": "sensor.cgm_trend",  # not a setting: ignored
        "notify_low_enabled": True,  # a setting of the removed glucose notifications: ignored
    }
    c = settings_coordinator(tmp_path, conf, country="DE", language="de")
    c.integration_version = "0.0.2"
    cfg = c.configuration()
    assert {k: cfg[k] for k in REGIONAL} == {
        "time_format": "12",
        "date_format": "YMD",
        "first_weekday": 5,
        "decimal_separator": ".",
        "a1c_unit": "mmol_mol",
        "paper_size": "letter",
    }
    assert cfg["first_weekday_setting"] == "saturday" and cfg["decimal_separator_setting"] == "point"
    assert cfg["a1c_unit_setting"] == "mmol_mol" and cfg["paper_size_setting"] == "letter"
    assert "terms" not in cfg and "terms_version" not in cfg
    assert cfg["integration_version"] == "0.0.2"
    assert "test_notifications" not in cfg


def test_configuration_without_country_follows_the_unit(tmp_path):
    c = settings_coordinator(tmp_path, {"unit": "mmol/L"}, country=None, language=None)
    cfg = c.configuration()
    assert cfg["a1c_unit"] == "both" and cfg["paper_size"] == "letter" and cfg["first_weekday"] == 6
    assert cfg["decimal_separator"] == "."


def test_configuration_values_stay_unformatted(tmp_path):
    """Stored data, attributes and the API always use the point: the separator is only a setting here."""
    c = settings_coordinator(tmp_path, {"decimal_separator": "comma"}, country="US")
    cfg = c.configuration()
    assert cfg["decimal_separator"] == "," and isinstance(cfg["ranges"]["low"], (int, float))
    assert isinstance(cfg["no_current_data_minutes"], int)

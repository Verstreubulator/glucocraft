# License: AGPL-3.0-only (LICENSE).
"""A Repairs notice that the user ignored stays ignored on Home Assistant itself (its issue registry keeps the choice
with the notice and discards it when the notice is deleted): while GlucoCraft starts again and through a data gap, as
long as the cause of the notice is not known to be over."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import issue_registry as ir

from conftest import DOMAIN, async_fire_time_changed, new_reading, run_setup, set_source

EXPIRY = "sensor.sensor_expiry"
CHECKS = 11  # one more than the checks after which an unrecognized value opens the notice


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def _start_again(hass: HomeAssistant, entry, restart: bool) -> None:
    """Load the entry again, or as at a restart: set up while Home Assistant starts, then started."""
    if not restart:
        await hass.config_entries.async_reload(entry.entry_id)
        return await _settle(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    await _settle(hass)
    hass.set_state(CoreState.starting)
    await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    return await _settle(hass)


async def _checks(hass: HomeAssistant, freezer, entry) -> None:
    """Readings and source checks, as in 55 minutes."""
    for k in range(CHECKS):
        await new_reading(hass, freezer, str(120 + k))  # never the same value: that opens the stuck-source notice
        entry.runtime_data._check_source_notices()


def _ignored(hass: HomeAssistant) -> dict[str, bool]:
    """GlucoCraft's open notices: the translation key, and whether the user ignored it."""
    issues = ir.async_get(hass).issues.values()
    return {i.translation_key: i.dismissed_version is not None for i in issues if i.domain == DOMAIN and i.active}


def _ignore_all(hass: HomeAssistant) -> None:
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN:
            ir.async_ignore_issue(hass, domain, issue_id, True)


async def _with(hass: HomeAssistant, **changes):
    """GlucoCraft set up, then set to these settings."""
    set_source(hass)
    entry = await run_setup(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, **changes})
    await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    return entry


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize(
    ("value", "key"),
    [
        (None, "expiry_entity_missing"),
        ("soon", "expiry_entity_unrecognized"),
        ("2026-01-01T00:00:00+00:00", "expiry_entity_past"),
    ],
)
async def test_an_ignored_expiry_notice_stays_ignored(hass: HomeAssistant, freezer, value, key, restart) -> None:
    if value:
        hass.states.async_set(EXPIRY, value)
    entry = await _with(hass, sensor_expiry_entity=EXPIRY)
    await _checks(hass, freezer, entry)
    assert _ignored(hass) == {key: False}
    _ignore_all(hass)
    await _start_again(hass, entry, restart)
    await _checks(hass, freezer, entry)
    assert _ignored(hass) == {key: True}
    hass.states.async_set(EXPIRY, "2099-01-01T00:00:00+00:00")  # the cause is over
    await _checks(hass, freezer, entry)
    assert _ignored(hass) == {}


async def test_an_ignored_notice_of_an_expiry_long_past_stays_ignored_through_a_gap(
    hass: HomeAssistant, freezer
) -> None:
    hass.states.async_set(EXPIRY, "2026-01-01T00:00:00+00:00")
    entry = await _with(hass, sensor_expiry_entity=EXPIRY)
    await _checks(hass, freezer, entry)
    _ignore_all(hass)
    freezer.tick(timedelta(minutes=40))
    async_fire_time_changed(hass)
    await _settle(hass)
    entry.runtime_data._check_source_notices()
    assert entry.runtime_data.no_current_data
    await _checks(hass, freezer, entry)
    assert _ignored(hass) == {"expiry_entity_past": True}


@pytest.mark.parametrize("restart", [False, True])
async def test_an_ignored_hand_limit_notice_stays_ignored_until_the_limit_is_automatic(
    hass: HomeAssistant, freezer, restart
) -> None:
    entry = await _with(hass, sensor_lower_limit="50")
    await new_reading(hass, freezer, "45")
    assert _ignored(hass) == {"hand_limit_low": False}
    _ignore_all(hass)
    await _start_again(hass, entry, restart)
    await new_reading(hass, freezer, "44")
    assert _ignored(hass) == {"hand_limit_low": True}
    hass.config_entries.async_update_entry(entry, data={**entry.data, "sensor_lower_limit": "auto"})
    await _start_again(hass, entry, False)
    assert _ignored(hass) == {}

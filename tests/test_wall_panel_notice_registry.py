# License: AGPL-3.0-only (LICENSE).
"""The wall panels in the device registry (panel_notice._panels).

Rules under test: the panels are the devices of the ESPHome config entries (dr.async_entries_for_config_entry; the
registry's devices mapping is deprecated in Home Assistant); a GlucoCraft panel is a device with the manufacturer
"glucocraft" that is not GlucoCraft's own device and not a child device (Home Assistant deprecates reading a child
device's manufacturer, so it is not read); a panel whose device is disabled is not checked for older firmware; the
square panel's model "guition4848s040-480x480" is square, 480 x 480.
"""

from __future__ import annotations

import types

import pytest
from glucocraft import panel_notice as pn
from glucocraft.const import DISPLAY_CARD_RECTANGULAR, DISPLAY_CARD_SQUARE, DOMAIN


def _device(device_id: str, manufacturer: str | None, model: str, identifiers=frozenset()):
    return types.SimpleNamespace(
        id=device_id, manufacturer=manufacturer, model=model, identifiers=identifiers, name=device_id, name_by_user=None
    )


def test_the_panels_are_the_esphome_entries_devices(monkeypatch):
    by_entry = {
        "esp1": [_device("sq", "glucocraft", "guition4848s040-480x480"), _device("other", "Espressif", "esp32")],
        "esp2": [_device("wide", "GlucoCraft", "waveshare-lcd7-800x480"), _device("none", None, "x")],
        "gc": [_device("own", "GlucoCraft", "Service", frozenset({(DOMAIN, "e1")}))],  # not an ESPHome entry
    }
    asked = []

    def async_entries(domain):
        asked.append(domain)
        return [types.SimpleNamespace(entry_id=e) for e in ("esp1", "esp2")] if domain == "esphome" else []

    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=async_entries))
    registry = types.SimpleNamespace()  # no devices mapping: reading it would fail
    monkeypatch.setattr(pn.dr, "async_get", lambda h: registry, raising=False)
    monkeypatch.setattr(
        pn.dr, "async_entries_for_config_entry", lambda reg, entry_id: by_entry[entry_id], raising=False
    )
    assert sorted(pn._panels(hass)) == ["sq", "wide"]
    assert pn.panel_device_ids(hass) == ["sq", "wide"]
    assert set(asked) == {"esphome"}


class _ChildDevice:
    """A child device in the registry: its own fields only; reading its manufacturer is deprecated."""

    id = "child"
    parent_device_id = "sq"
    identifiers = frozenset()

    @property
    def manufacturer(self):
        raise AssertionError("the manufacturer of a child device was read")


@pytest.mark.parametrize("action", ["create", "update"])
def test_an_update_of_a_child_device_concerns_no_panel_and_reads_no_manufacturer(monkeypatch, action):
    devices = {"child": _ChildDevice(), "sq": _device("sq", "glucocraft", "guition4848s040-480x480")}
    registry = types.SimpleNamespace(async_get=devices.get)
    monkeypatch.setattr(pn.dr, "async_get", lambda h: registry, raising=False)

    def concerns(device_id):
        return pn._concerns_panels(None, types.SimpleNamespace(data={"action": action, "device_id": device_id}))

    assert concerns("child") is False
    assert concerns("sq") is True  # the panel itself, on a Home Assistant without child devices as well
    devices["sq"].parent_device_id = None
    assert concerns("sq") is True


def test_the_square_panel_model_is_square():
    assert pn.panel_shape("guition4848s040-480x480") == (DISPLAY_CARD_SQUARE, "480 × 480")
    assert pn.panel_shape("waveshare-p4-7b-1024x600") == (DISPLAY_CARD_RECTANGULAR, "1024 × 600")


def test_a_panel_is_older_when_its_firmware_is_older_than_this_versions_configurations(monkeypatch):
    assert pn.firmware_version("0.0.12 (ESPHome 2026.12.1)") == (0, 0, 12)
    assert pn.firmware_version("0.0.100") == (0, 0, 100) and pn.firmware_version(None) is None
    assert pn.firmware_version("0.0.3-dev2 (ESPHome 2026.12.1)") == (0, 0, 3)  # a development build of 0.0.3
    assert pn.firmware_version("ESPHome 2026.12.1") is None and pn.firmware_version("") is None
    monkeypatch.setattr(pn, "PANEL_CONFIGURATIONS_VERSION", "0.0.13")

    def dev(device_id, version, name_by_user=None, disabled_by=None):
        return types.SimpleNamespace(
            id=device_id,
            sw_version=version,
            name=device_id.title(),
            name_by_user=name_by_user,
            disabled_by=disabled_by,
        )

    panels = {
        "old": dev("old", "0.0.12 (ESPHome 2026.12.1)", "Panel one"),
        "older": dev("older", "0.0.9 (ESPHome 2026.10.1)"),  # 9 < 13 as numbers, not as text
        "same": dev("same", "0.0.13 (ESPHome 2026.12.1)"),
        "newer": dev("newer", "0.0.100 (ESPHome 2026.12.1)"),  # a development build: not older
        "none": dev("none", None),  # no version: nothing to compare
        "off": dev("off", "0.0.9 (ESPHome 2026.10.1)", disabled_by="user"),  # disabled: it does not connect
    }
    monkeypatch.setattr(pn, "_panels", lambda hass: panels)
    assert pn.older_panels(None) == {"old": ("Panel one", "0.0.12"), "older": ("Older", "0.0.9")}


def test_the_firmware_check_runs_at_start_and_after_panel_device_updates(monkeypatch):
    seen, listeners, unloads = [], [], []
    maintenance = types.SimpleNamespace(set_older_panels=seen.append)
    hass = types.SimpleNamespace(bus=types.SimpleNamespace(async_listen=lambda ev, cb: listeners.append(cb) or "stop"))
    entry = types.SimpleNamespace(async_on_unload=unloads.append)
    result = iter([{"a": ("A", "0.0.1")}, {}])
    monkeypatch.setattr(pn, "older_panels", lambda h: next(result))
    concerns = []
    monkeypatch.setattr(pn, "_concerns_panels", lambda h, ev: concerns.append(ev) or ev == "panel")
    import asyncio

    asyncio.run(pn.async_setup_panel_firmware(hass, entry, maintenance))
    assert seen == [{"a": ("A", "0.0.1")}] and unloads == ["stop"]
    listeners[0]("not a panel")  # another device: not read again
    listeners[0]("panel")  # the panel reconnected with new firmware
    assert seen == [{"a": ("A", "0.0.1")}, {}]

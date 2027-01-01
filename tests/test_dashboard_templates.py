# License: AGPL-3.0-only (LICENSE).
"""The dashboard's Jinja templates render in Home Assistant, whatever the settings and the names.

The text card sends its template to Home Assistant with strict: an error in it (an undefined attribute, a filter that
cannot use its input) leaves the card empty. So the templates of every page are rendered here with undefined values as
errors and with number filters that refuse what is no number, as Home Assistant's do:

- with the Configuration sensor's attributes of the default settings, of every setting changed, and of each setting
  changed alone (tests/test_settings_harness.py), the decimal comma among them;
- while GlucoCraft reloads (the Configuration sensor missing, or without its attributes): the texts that need it say
  that they wait for GlucoCraft, and a missing value is "---";
- with names that hold Markdown and Jinja characters: they are shown as written and never move a table's cells.
"""

from __future__ import annotations

import json
import re
import types
from datetime import UTC, datetime

import jinja2
import jinja2.sandbox
import pytest
from glucocraft import const as C

from js_i18n import catalogue
from node_runner import needs_node, node_json
from test_dashboard_text_card import CFG, DOM, IMPORT, _html, _timestamp_custom
from test_settings_harness import DEFAULT_ENTRY, NON_DEFAULT_ENTRY, build, entry, fixed_clock  # noqa: F401 - a fixture

FE = catalogue("frontend")
LAST = "sensor.glucocraft_last_reading_time"
# the entities whose attributes or state the templates read
READ = ("last_reading_time", "sensor_expiry", "active_source", "using_custom_ranges")
_REQUIRED = object()


def _number(name: str, convert):
    """Home Assistant's float / int filter: the default, or an error, for a value that is no number."""

    def number(value, default=_REQUIRED):
        try:
            return convert(value)
        except (TypeError, ValueError):
            if default is _REQUIRED:
                raise ValueError(f"{name} got invalid input {value!r}") from None
            return default

    return number


def _render(template: str, states: dict[str, tuple[str, dict]]) -> str:
    """Render a template as Home Assistant's render_template with strict does; states: entity -> (state, attributes)."""
    env = jinja2.sandbox.ImmutableSandboxedEnvironment(undefined=jinja2.StrictUndefined)
    sensors = {
        e.split(".")[1]: types.SimpleNamespace(state=s, attributes=a)
        for e, (s, a) in states.items()
        if e.startswith("sensor.")
    }

    class Domain:
        def __getattr__(self, name):
            return sensors.get(name)

    class States:
        sensor = Domain()

        def __call__(self, entity):
            return states.get(entity, ("unknown", {}))[0]

    env.globals.update(
        states=States(),
        state_attr=lambda e, a: states.get(e, ("", {}))[1].get(a),
        is_state=lambda e, s: e in states and states[e][0] == s,
        state_translated=lambda e: states.get(e, ("unknown", {}))[0],
        as_timestamp=lambda v, d=None: 1_793_000_000.0 if isinstance(v, (str, datetime)) and v != "unknown" else d,
    )
    env.filters.update(
        float=_number("float", float),
        int=_number("int", lambda v: int(float(v))),
        timestamp_custom=_timestamp_custom,
        regex_replace=lambda value, find="", replace="": re.sub(find, replace, value),
    )
    return env.from_string(template).render()


def _dashboards(configurations: list[dict | None], devices: dict | None = None, entities: dict | None = None) -> list:
    """The text cards of the dashboard generated for each Configuration sensor's attributes (None: no such sensor):
    [[(page path, template), ...], ...]."""
    states = [{} if a is None else {CFG: {"state": "ok", "attributes": a}} for a in configurations]
    return node_json(
        DOM
        + IMPORT
        + f"""const out = [];
        const cards = (x) => (Array.isArray(x) ? x.flatMap(cards) : x && typeof x === "object"
          ? [x, ...cards(x.sections), ...cards(x.cards)] : []);
        for (const states of {json.dumps(states)}) {{
          const d = await reg["ll-strategy-dashboard-glucocraft"].generate({{}}, {{ states,
            devices: {json.dumps(devices or {})}, entities: {json.dumps(entities or {})} }});
          out.push(d.views.flatMap((v) => cards(v.sections).filter((c) => c.type === "custom:glucocraft-markdown")
            .map((c) => [v.path, c.content])));
        }}
        process.stdout.write("\\u0001" + JSON.stringify(out));"""
    )


def _states(run) -> dict[str, tuple[str, dict]]:
    """The entities the templates read, as Home Assistant holds them."""
    out = {CFG: ("ok", json.loads(json.dumps(run.config())))}
    for e in run.entities():
        if e.entity_id.split("glucocraft_", 1)[1] in READ:
            state = e.is_on if e.entity_id.startswith("binary_sensor.") else e.native_value
            text = {True: "on", False: "off", None: "unknown"}.get(state, str(state))
            out[e.entity_id] = (text, dict(e.extra_state_attributes or {}))
    return out


def _entries() -> dict[str, dict]:
    """The settings to render: the defaults, every setting changed (both units), and each setting changed alone."""
    every = {
        "defaults": dict(DEFAULT_ENTRY),
        "all changed": dict(NON_DEFAULT_ENTRY),
        "all changed, mmol/L": {**NON_DEFAULT_ENTRY, C.CONF_UNIT: "mmol/L"},
        "mmol/L": entry(**{C.CONF_UNIT: "mmol/L"}),
        "comma, mmol/L": entry(**{C.CONF_UNIT: "mmol/L", C.CONF_DECIMAL_SEPARATOR: "comma"}),
    }
    changed = {k: v for k, v in NON_DEFAULT_ENTRY.items() if DEFAULT_ENTRY.get(k, _REQUIRED) != v}
    return every | {key: entry(**{key: value}) for key, value in changed.items()}


# ------------------------------------------------------------------------------------------------ the settings
@needs_node
def test_every_template_of_every_page_renders_with_every_setting(tmp_path, fixed_clock):  # noqa: F811
    runs = {
        name: _states(build(tmp_path / str(i), data, now=fixed_clock, readings=[], compute=False))
        for i, (name, data) in enumerate(_entries().items())
    }
    pages = _dashboards([states[CFG][1] for states in runs.values()])
    failed, shown = [], 0
    for (name, states), texts in zip(runs.items(), pages, strict=True):
        for page, template in texts:
            try:
                text = _render(template, states)
            except (jinja2.TemplateError, TypeError, ValueError) as err:
                failed.append(f"{name}: {page}: {err!r}")
                continue
            shown += 1
            if not text.strip() or re.search(r"\{\{|\{%|\bundefined\b|\bNone\b", text):
                failed.append(f"{name}: {page}: {text!r}")
    assert not failed, "\n".join(failed[:20])
    assert shown > 10 * len(runs)


@needs_node
@pytest.mark.parametrize(("separator", "minutes"), [(".", "17.5"), (",", "17,5")])
def test_the_gap_threshold_takes_the_decimal_separator_on_start_and_maintenance(separator, minutes):
    attrs = {"unit": "mg/dL", "decimal_separator": separator, "gap_threshold_seconds": 1050,
             "primary_source": {"name": "CGM", "in_use": True}, "secondary_source": None,
             "reading_interval_seconds": 350}  # fmt: skip
    states = {CFG: ("ok", attrs), LAST: ("unknown", {"reading_count": 3})}
    shown = {page: _render(t, states) for page, t in _dashboards([attrs])[0] if "gap_threshold_seconds" in t}
    assert set(shown) == {"start", "maintenance"}
    for page, text in shown.items():
        assert f"{minutes} minutes" in text, page


# ------------------------------------------------------------------------------------------------ GlucoCraft reloading
@needs_node
@pytest.mark.parametrize("states", [{}, {CFG: ("unavailable", {"friendly_name": "Configuration"})}])
def test_a_text_waits_for_glucocraft_while_the_configuration_is_missing(states):
    texts = _dashboards([dict(states[CFG][1]) if states else None])[0]
    shown = [(page, _render(t, states)) for page, t in texts]
    waiting = [page for page, text in shown if text.strip() == FE["strategy.waiting"]]
    assert sorted(waiting) == ["custom", "settings"]  # Ranges and Goals in Use, Current Settings
    assert not [(page, text) for page, text in shown if re.search(r"\bNone\b", text)]


# ------------------------------------------------------------------------------------------------ names
NAMES = [
    "Bed | room",
    "A *b* **c**",
    "`x` [y](https://example.org)",
    "{{ 1 + 1 }} {% if %}",
    r"back\slash \| \1",
    "<b>&",
]


def _rows(html: str) -> list[list[str]]:
    """The body rows of the first table, each cell as the text it shows."""
    body = html.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    cells = [re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row) for row in body.split("<tr>")[1:]]
    return [[c.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&") for c in row] for row in cells]


@needs_node
def test_a_name_is_shown_as_written_and_keeps_its_cell():
    devices = {
        f"d{i}": {"id": f"d{i}", "manufacturer": "glucocraft", "name": n, "model": "panel", "sw_version": "1.0"}
        for i, n in enumerate(NAMES)
    }
    status = {f"d{i}": f"binary_sensor.p{i}_status" for i in range(len(NAMES))}
    entities = {e: {"entity_id": e, "device_id": d} for d, e in status.items()}
    for name in NAMES:
        source = {"name": name, "in_use": True, "time_attribute": name}
        attrs = {"unit": "mg/dL", "primary_source": source, "secondary_source": source}
        measured = datetime(2026, 11, 3, 8, 0, tzinfo=UTC).isoformat()
        states = {
            CFG: ("ok", attrs),
            LAST: (measured, {"primary_last_measurement": measured, "secondary_last_measurement": measured}),
            **{e: ("on", {}) for e in status.values()},
        }
        texts = _dashboards([attrs], devices, entities)[0]
        sources = next(t for page, t in texts if page == "maintenance" and "primary_last_measurement" in t)
        rows = _rows(_html(_render(sources, states), []))
        assert [row[0] for row in rows] == [f"{name} (primary)", f"{name} (second)"]
        assert all(len(row) == 3 and FE["strategy.maintenance.sources.in_use"] in row[2] for row in rows), name
        start = next(t for page, t in texts if page == "start" and "secondary_source" in t)
        shown = _html(_render(start, states), []).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        assert f"received from {name}; {name} is designed" in shown
    panels = next(t for page, t in texts if page == "maintenance" and "set rows" in t)
    rows = _rows(_html(_render(panels, states), []))
    assert sorted(row[0] for row in rows) == sorted(NAMES)
    assert all(row[1:3] == ["panel", FE["strategy.maintenance.panels.online"]] for row in rows)

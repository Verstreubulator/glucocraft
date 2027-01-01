# License: AGPL-3.0-only (LICENSE).
"""The CGM Report page loads its report again by itself (www/glucocraft-report.js refresh).

Home Assistant keeps a page that was opened, so the page itself notices that its report is outdated. Rules under test:
  * a new local day in Home Assistant's time zone, or another unit, decimal separator or A1C unit, loads the report
    again with the period and the options chosen, without changing the page meanwhile;
  * each day and set of settings is asked for once, and again only after 30 checks: an answer that still differs starts
    no loop, and a device whose clock is ahead gets the new day's report;
  * a load that failed for want of a connection is retried at every check, an error of the server, also at the renewal
    of the sign-in, after growing waits, a refusal never; the report shown stays;
  * a laboratory entry being typed is not interrupted, what was typed is kept, and the focus stays on its control;
  * nothing runs after the page is removed.
"""

from __future__ import annotations

import json
import textwrap

from node_runner import needs_node
from test_accessibility import _dom
from test_report_outputs import _data

pytestmark = needs_node


def _run(body: str) -> object:
    """Run body with an open report page (`card`, its root `root`) under a clock and a check timer the test moves:
    minutes(n) lets n checks pass, day(n) moves the clock n days; `answer` gives the reply to each request, `asked`
    lists the requested addresses; set(attributes) changes the Configuration sensor."""
    data = _data(30, False)
    return _dom(
        f"""
        const base = {json.dumps(data)};
        const lastDay = Date.parse(base.standard.period_end + "T00:00:00Z");
        // 12:00 in Los Angeles (summer time) on the day after the report's last day
        let now = lastDay + 86400e3 + 19 * 3600e3;
        const RealDate = Date;
        globalThis.Date = class extends RealDate {{
          constructor(...a) {{ super(...(a.length ? a : [now])); }} static now() {{ return now; }} }};
        const timers = new Map(); let id = 0;
        globalThis.setInterval = (fn, ms) => {{ timers.set(++id, [fn, ms]); return id; }};
        globalThis.clearInterval = (t) => {{ timers.delete(t); }};
        const settle = async () => {{ for (let i = 0; i < 8; i++) await null; }};
        const minutes = async (n) => {{ for (let i = 0; i < n; i++) {{
          now += 60e3; for (const [fn] of [...timers.values()]) fn(); await settle(); }} }};
        const day = (n) => {{ now += n * 86400e3; }};
        const attrs = {{ unit: "mg/dL", decimal_separator: ".", a1c_unit: "percent" }};
        // the report as GlucoCraft makes it now: its last day, its settings
        const current = () => ({{ ...base, ...attrs, standard: {{ ...base.standard,
          period_end: new RealDate(now - 7 * 3600e3 - 86400e3).toISOString().slice(0, 10) }} }});
        const good = async () => ({{ ok: true, json: async () => current() }});
        const http = (status) => async () => ({{ ok: false, status, text: async () => "refused" }});
        const offline = async () => {{ throw new TypeError("Failed to fetch"); }};
        let answer = good;
        const asked = [];
        const hass = () => ({{ config: {{ time_zone: "America/Los_Angeles" }},
          states: {{ "sensor.glucocraft_configuration": {{ state: "ok", attributes: {{ ...attrs }} }} }},
          fetchWithAuth: (url) => {{ asked.push(url); return answer(); }} }});
        const card = new (customElements.get("glucocraft-report"))(); card.setConfig({{}});
        card.hass = hass(); card.connectedCallback(); await settle();
        const root = card.shadowRoot;
        const set = async (change) => {{ Object.assign(attrs, change); card.hass = hass(); await settle(); }};
        // the report as shown; the ids of the charts' clip paths are new with every drawing
        const shown = () => root.querySelector(".main").innerHTML.replace(/(id="|#)c[a-z0-9]+/g, "$1c");
        const alert = () => root.querySelector(".status[role=alert]").textContent;
        {textwrap.dedent(body)}
        """,
        "report",
    )


def test_a_new_local_day_loads_the_report_again_with_the_choices_made():
    out = _run("""
        root.querySelector('button[data-act="days:30"]').onclick({}); await settle();
        const research = root.querySelector('[data-opt="include_research_appendix"]');
        research.checked = true; research.onchange(); await settle();
        const before = asked.length;
        await minutes(5); card.hass = hass(); await settle();
        const same = asked.length - before;
        now += (12 * 60 - 5) * 60e3 - 60e3;             // 23:59
        await minutes(4); const early = asked.length - before;
        await minutes(3); const after = asked.slice(before);
        await minutes(10);
        out({ same, early, after, total: asked.length - before, end: card._data.standard.period_end });
    """)
    assert out["same"] == 0 and out["early"] == 0
    assert out["after"] == ["/api/glucocraft/report?days=30&full=0&include_research_appendix=1"]
    assert out["total"] == 1


def test_a_page_opened_again_days_later_shows_the_days_until_yesterday():
    out = _run("""
        const end = card._data.standard.period_end;
        card.disconnectedCallback();
        const stopped = timers.size;
        day(3); await minutes(5);
        const away = asked.length;
        card.connectedCallback(); const kept = shown() !== ""; await settle();
        out({ stopped, away, kept, loads: asked.length, days: (Date.parse(card._data.standard.period_end) - Date.parse(end)) / 86400e3 });
    """)
    assert out == {"stopped": 0, "away": 1, "kept": True, "loads": 2, "days": 3}


def test_another_setting_loads_the_report_again_and_a_reload_of_glucocraft_does_not():
    out = _run("""
        const loads = [];
        for (const change of [{ unit: "mmol/L" }, { decimal_separator: "," }, { a1c_unit: "mmol_mol" }]) {
          await set(change); loads.push(asked.length);
        }
        const all = { ...attrs };
        const away = hass(); away.states = {}; card.hass = away; await settle();   // the sensor is gone for a moment
        card.hass = hass(); await settle();
        out({ loads, after: asked.length, unit: card._data.unit });
    """)
    assert out == {"loads": [2, 3, 4], "after": 4, "unit": "mmol/L"}


def test_an_answer_that_still_differs_is_asked_for_once():
    out = _run("""
        const old = card._data;
        answer = async () => ({ ok: true, json: async () => old });
        await set({ unit: "mmol/L" });
        for (let i = 0; i < 20; i++) { card.hass = hass(); await minutes(1); }
        const unit = asked.length;
        day(1); await minutes(20);                      // a device whose clock is a day ahead
        out({ unit, clock: asked.length });
    """)
    assert out == {"unit": 2, "clock": 3}


def test_a_device_whose_clock_is_ahead_gets_the_new_days_report_later():
    out = _run("""
        const early = current, ahead = 10 * 60e3;       // Home Assistant's clock is 10 minutes behind this device's
        answer = async () => { const t = now; now -= ahead; const d = early(); now = t; return { ok: true, json: async () => d }; };
        now += 12 * 3600e3 - 60e3; await minutes(7);    // 00:06 here, 23:56 in Home Assistant
        const first = [asked.length, card.outdated()];
        await minutes(27); const between = asked.length;
        await minutes(4); const then = [asked.length, card.outdated()];
        await minutes(120);
        out({ first, between, then, end: asked.length });
    """)
    assert out == {"first": [2, True], "between": 2, "then": [3, False], "end": 3}


def test_a_sign_in_that_cannot_be_renewed_is_retried_and_a_refused_one_is_not():
    """Home Assistant's fetchWithAuth throws an Error without a status when the server cannot answer the renewal, and a
    number when it refuses it."""
    out = _run("""
        const before = shown();
        answer = async () => { throw new Error("Unable to fetch tokens"); }; day(1); await minutes(5);
        const failed = [asked.length, alert().includes("Unable to fetch tokens"), shown() === before];
        answer = good; await minutes(4); const back = [asked.length, alert()];
        answer = async () => { throw 2; }; day(1); await minutes(60);
        out({ failed, back, refused: asked.length, alert: alert() });
    """)
    assert out["failed"] == [4, True, True]  # at once, then after 1 and 2 more checks
    assert out["back"] == [5, ""] and out["refused"] == 6
    assert "401" in out["alert"] and "undefined" not in out["alert"]


def test_a_load_without_a_connection_is_retried_until_it_succeeds():
    out = _run("""
        const before = shown();
        answer = offline; day(1); await minutes(1);
        const failed = { loads: asked.length, alert: alert(), kept: shown() === before };
        await minutes(4); const during = asked.length;
        answer = good; await minutes(1); const back = [asked.length, alert()];
        await minutes(10);
        out({ failed, during, back, end: asked.length });
    """)
    assert out["failed"]["loads"] == 2 and "Failed to fetch" in out["failed"]["alert"] and out["failed"]["kept"]
    assert out["during"] == 6 and out["back"] == [7, ""] and out["end"] == 7


def test_a_first_load_that_failed_is_retried_when_the_page_is_opened_again():
    out = _run("""
        answer = offline;
        root.querySelector('button[data-act="days:90"]').onclick({}); await settle();
        const failed = [alert() !== "", shown()];
        card.disconnectedCallback(); await minutes(30); const away = asked.length;
        answer = good; card.connectedCallback(); await settle();
        out({ failed, away, asked, alert: alert(), drawn: shown().length > 1000 });
    """)
    assert out["failed"] == [True, ""] and out["away"] == 2
    assert out["asked"][-1] == "/api/glucocraft/report?days=90&full=0" and len(out["asked"]) == 3
    assert out["alert"] == "" and out["drawn"]


def test_errors_of_the_server_are_retried_after_growing_waits_and_a_refusal_never():
    out = _run("""
        const press = async () => { root.querySelector('button[data-act="days:30"]').onclick({}); await settle(); };
        const count = {};
        for (const status of [500, 404, 400, 403]) {
          answer = http(status); const before = asked.length; await press(); await minutes(62);
          count[status] = asked.length - before;
        }
        answer = http(500); await press(); const long = asked.length; await minutes(600);
        out({ count, long: asked.length - long });
    """)
    # after 1, 2, 4, 8, 16 and 32 checks: 6 retries in 63 minutes, 5 in 62; then one an hour
    assert out["count"] == {"500": 6, "404": 6, "400": 1, "403": 1}
    assert out["long"] <= 16


def test_a_laboratory_entry_is_not_interrupted_and_what_was_typed_is_kept():
    out = _run("""
        const field = (n) => root.getElementById(n);
        const type = (n, v) => { field(n).setAttribute("value", v); field(n).oninput?.(); };
        field("labdate").focus(); field("labdate").onfocus?.(); type("labdate", "2025-10-01");
        field("laba1c").focus(); field("laba1c").onfocus?.(); type("laba1c", "6.8");
        const el = field("laba1c");
        await set({ unit: "mmol/L" }); await minutes(2);
        const typing = [asked.length, field("laba1c") === el];
        root.activeElement = null; await minutes(1);     // the entry left
        const left = [asked.length, field("labdate").value, field("laba1c").value, root.activeElement === null];
        // begun while the report is on its way: the answer waits too
        let give; answer = () => new Promise((r) => { give = r; });
        await set({ unit: "mg/dL" });
        field("laba1c").focus(); field("laba1c").onfocus?.(); type("laba1c", "7");
        const second = field("laba1c");
        give?.(await good()); await settle();
        const meanwhile = [field("laba1c") === second, card._data.unit];
        // a field left open without a key press no longer holds the report back; the focus stays on it
        answer = good; await minutes(7);
        out({ typing, left, meanwhile, idle: [card._data.unit, field("laba1c").value, root.activeElement === field("laba1c")] });
    """)
    assert out["typing"] == [1, True]
    assert out["left"] == [2, "2025-10-01", "6.8", True]
    assert out["meanwhile"] == [True, "mmol/L"]
    assert out["idle"] == ["mg/dL", "7", True]


def test_the_focus_and_another_message_stay_when_the_report_is_loaded_again():
    out = _run("""
        answer = http(500); await card.pdf(); const message = alert(); answer = good;
        root.querySelector('button[data-act="full:1"]').focus();
        await set({ unit: "mmol/L" });
        out({ loads: asked.length, message, after: alert(), focus: root.activeElement.getAttribute("data-act") });
    """)
    assert out["loads"] == 3 and out["message"] and out["after"] == out["message"]
    assert out["focus"] == "full:1"


def test_an_answer_after_the_page_was_removed_starts_nothing():
    out = _run("""
        let fail; answer = () => new Promise((r, no) => { fail = no; });
        day(1); await minutes(1);
        card.disconnectedCallback(); fail?.(new TypeError("Failed to fetch")); await settle();
        const loads = asked.length; await minutes(30);
        out({ timers: timers.size, loads, after: asked.length });
    """)
    assert out == {"timers": 0, "loads": 2, "after": 2}

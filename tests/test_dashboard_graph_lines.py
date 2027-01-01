# License: AGPL-3.0-only (LICENSE).
"""Every reading of a glucose graph is drawn, and no axis label runs into another.

- A reading that the gap rule or a stretch of limit readings (LO / HI) separates from both of its neighbors is a dot:
  a line through one point would draw nothing. This holds for the graphs up to 24 hours, the mean line of the longer
  graphs, and both graphs of the display card, also for a single reading in all; a joined reading has no dot.
- The date labels of the Change Over Time charts, and the lowest value label of the history graphs beside the first
  time label, keep clear of each other at every width; the newest date is always shown.
"""

from __future__ import annotations

import json
import re

import pytest

from node_runner import needs_node, node_json
from test_accessibility import CARD, DOM
from test_accessibility_checks import UI_STATES, _eval

# minutes before now -> mg/dL: two stretches of readings 5 minutes apart, and between them a reading of its own after
# an outage on each side, and one between two stretches of LO readings
LINE_A = {m: 130 for m in range(300, 250, -5)}
LINE_B = {m: 140 for m in range(60, 0, -5)}
ALONE = {180: 290, 100: 62}
LOW_RUNS = [(115, 105), (95, 65)]
MANY = {**LINE_A, **ALONE, **LINE_B}
FILE = """const now = Math.floor(Date.now() / 1000), rows = %s, low = %s;
  const bf = { ts: rows.map(([m]) => now - m * 60), val: rows.map(([, v]) => v), fetched: now, at: now,
    newest: now - rows[rows.length - 1][0] * 60, stats: null, trends: [], limitSeconds: [], limitRuns: low.map(([a, b]) => [now - a * 60, now - b * 60, "low"]) };
"""


def _file(readings: dict[int, int], low: list | None = None) -> str:
    return FILE % (json.dumps(sorted(readings.items(), reverse=True)), json.dumps(low or []))


def _history(hours: int, readings: dict[int, int], low: list | None = None, width: int = 700) -> str:
    """The SVG of a dashboard history graph with these readings."""
    return _eval(
        "ui",
        _file(readings, low)
        + f"""
        const card = new (customElements.get("glucocraft-history"))(); card.setConfig({{ hours: {hours} }});
        console.warn = () => {{}};
        card._w = {width}; card.historyFile = async () => bf;
        card._hass = {{ states: {json.dumps(UI_STATES)}, fetchWithAuth: async () => ({{ ok: false, status: 503 }}) }};
        await card.draw();
        return card.shadowRoot.querySelector(".g").innerHTML;""",
    )


def _card(graph: str, readings: dict[int, int], low: list | None = None) -> str:
    """The SVG of a display card's graph (a call of its method) with these readings."""
    ranges = UI_STATES["sensor.glucocraft_configuration"]["attributes"]["ranges"]
    return node_json(
        DOM
        + CARD
        + _file(readings, low)
        + f"""const card = new reg["glucocraft-display-card"](); card.setConfig({{}}); card._bf = bf;
        const s = {{ now: new Date(now * 1000), r: {json.dumps(ranges)}, gap: 900, limit: null, since: NaN }};
        process.stdout.write("\\u0001" + JSON.stringify(card.{graph}));"""
    )


def _dots(svg: str) -> list[tuple[float, float]]:
    """The white dots of a graph (x, y), from left to right."""
    return sorted(
        (float(x), float(y)) for x, y in re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="2" fill="#fff"', svg)
    )


def _segments(svg: str) -> int:
    """The number of stretches the white line draws (a stretch has at least one segment)."""
    path = re.search(r'<path d="([^"]*)" fill="none" stroke="#fff"', svg)
    return sum("L" in part for part in path.group(1).split("M")) if path else 0


GRAPHS = {
    "history 6 hours": lambda *a: _history(6, *a),
    "history 24 hours": lambda *a: _history(24, *a),
    "history 7 days": lambda *a: _history(168, *a),
    "display card 6 hours": lambda *a: _card("_graph6h(s)", *a),
    "display card 24 hours": lambda *a: _card("_graphPeriod(s, 1)", *a),
}


# ------------------------------------------------------------------------------------------------ the line
@needs_node
@pytest.mark.parametrize("graph", GRAPHS)
def test_a_reading_joined_to_no_neighbor_is_a_dot(graph):
    svg = GRAPHS[graph](MANY, LOW_RUNS)
    dots = _dots(svg)
    assert len(dots) == 2, dots
    assert dots[0][0] < dots[1][0] and dots[0][1] < dots[1][1]  # 290 first and above 62
    assert _segments(svg) == 2


@needs_node
@pytest.mark.parametrize("graph", GRAPHS)
def test_a_single_reading_in_all_is_a_dot_and_a_joined_line_has_none(graph):
    svg = GRAPHS[graph]({3: 112}, [])
    assert len(_dots(svg)) == 1 and _segments(svg) == 0
    svg = GRAPHS[graph](LINE_B, [])
    assert not _dots(svg) and _segments(svg) == 1


@needs_node
def test_a_stretch_lies_between_two_readings_only_inside_their_interval():
    """A stretch ends at the time of the first measured reading after it (limit_runs.py)."""
    between = _eval(
        "ui",
        """
        const { gcRunIn } = globalThis.glucocraftShared, run = [[600, 1200, "low"]];
        return [gcRunIn(run, 300, 1200), gcRunIn(run, 1200, 1500), gcRunIn(run, 0, 300), gcRunIn(run, 0, 600),
          gcRunIn([[600, 600, "high"]], 300, 900), gcRunIn([[600, 600, "high"]], 600, 900), gcRunIn([], 0, 9),
          gcRunIn(undefined, 0, 9)];""",
    )
    assert between == [True, False, False, False, True, False, False, False]


@needs_node
@pytest.mark.parametrize("graph", GRAPHS)
def test_the_line_goes_on_at_the_first_measured_reading_after_a_stretch(graph):
    """A stretch shorter than a gap, one reading every 30 minutes (one per column of the longer graphs): the line breaks
    once, before the first measured reading after the stretch."""
    readings = {m: 130 for m in range(345, 0, -30) if m != 75}

    def joins(runs):
        line = re.search(r'<path d="([^"]*)" fill="none" stroke="#fff"', GRAPHS[graph](readings, runs)).group(1)
        return re.sub(r"[^ML]", "", line)

    assert joins([]) == "M" + "L" * 10
    assert joins([(75, 45)]) == "M" + "L" * 8 + "ML"


# ------------------------------------------------------------------------------------------------ the axis labels
def _labels(svg: str) -> list[tuple[float, float, float, str]]:
    """The labels of a graph: left, right, top, text (Roboto's digits are at most 0.57 of the font size wide)."""
    out = []
    for x, y, size, anchor, text in re.findall(
        r'<text x="([\d.]+)" y="([\d.-]+)" font-size="(\d+)"[^>]*text-anchor="(\w+)"[^>]*>([^<]*)</text>', svg
    ):
        width = sum(0.57 if c.isalnum() else 0.38 for c in text) * int(size)
        left = float(x) - {"start": 0, "middle": width / 2, "end": width}[anchor]
        out.append((left, left + width, float(y), text))
    return out


def _collisions(svg: str) -> list[tuple[str, str]]:
    labels = _labels(svg)
    return [
        (a[3], b[3])
        for i, a in enumerate(labels)
        for b in labels[i + 1 :]
        if min(a[1], b[1]) - max(a[0], b[0]) > 0 and abs(a[2] - b[2]) < 12
    ]


@needs_node
def test_the_date_labels_of_a_change_chart_never_overlap_and_keep_the_newest():
    charts = _eval(
        "ui",
        """
        const chart = new (customElements.get("glucocraft-change-chart"))(), out = {};
        const ends = Array.from({ length: 26 }, (_, i) => Date.UTC(2026, 9, 21, 12) - i * 7 * 86400e3);
        for (const format of ["MDY", "DMY", "YMD"]) for (let W = 240; W <= 800; W += 10) {
          GC.date = format;
          const H = 170, n = 26, x = (i) => 12 + (n - 1 - i) * (W - 24) / (n - 1);
          out[`${format} ${W}`] = chart.grid({ W, H, ymin: 0, ymax: 100, y: (v) => H - v * H / 100, x, n }, ends);
        }
        return out;""",
    )
    assert len(charts) == 3 * 57
    for name, svg in charts.items():
        assert not _collisions(svg), (name, _collisions(svg))
        dates = [text for *_, text in _labels(svg) if re.search(r"\d\D\d", text)]
        assert dates[0] in ("10/21", "21/10", "10-21") and len(dates) >= 3, (name, dates)


@needs_node
@pytest.mark.parametrize("hours", [6, 24, 168, 336])
def test_the_lowest_value_label_keeps_clear_of_the_first_time_label(hours):
    """The first time label moves with the clock: the graph at every half hour of a day, at three widths. The readings
    from 45 to 300 mg/dL put the value 0 in the row of the time labels."""
    graphs = _eval(
        "ui",
        f"""
        setTimeZone("America/Los_Angeles"); console.warn = () => {{}};
        const noon = Date.UTC(2026, 9, 21, 19) / 1000, out = [], rows = {hours} * 2;
        for (let k = 0; k < 48; k++) for (const width of [270, 330, 700]) {{
          const now = noon + k * 1800; Date.now = () => now * 1000;
          const ts = Array.from({{ length: rows }}, (_, i) => now - (rows - i) * 1800 + 60);
          const card = new (customElements.get("glucocraft-history"))(); card.setConfig({{ hours: {hours} }});
          card._w = width; card.historyFile = async () => ({{ ts, val: ts.map((_, i) => (i % 2 ? 45 : 300)), fetched: now }});
          card._hass = {{ states: {json.dumps(UI_STATES)}, fetchWithAuth: async () => ({{ ok: false, status: 503 }}) }};
          await card.draw();
          out.push(card.shadowRoot.querySelector(".g").innerHTML);
        }}
        return out;""",
    )
    assert len(graphs) == 48 * 3
    assert not [c for svg in graphs for c in _collisions(svg)]
    zeros = sum(any(text == "0" for *_, text in _labels(svg)) for svg in graphs)
    assert 0 < zeros < len(graphs)  # shown where it has room, left out where it has not

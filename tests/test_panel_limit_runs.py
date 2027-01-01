# License: AGPL-3.0-only (LICENSE).
"""The wall panels' graphs draw every stretch of limit readings and every measured reading of their window.

Rules under test (glucocraft_panel_binary.h and the graph scripts of every example panel configuration):
- The number of stretches in a file is found whatever it is, also where the bytes inside the block look like a smaller
  number.
- Every stretch in a graph's window has its marks, however many there are, at the columns of the display card.
- The line breaks across a stretch, also one shorter than a gap, and goes on at the first measured reading after it.
- A measured reading that the line joins to neither neighbor, or the only one of the window, is a dot.
The panels' own C++ runs here: the functions and the drawing code are taken from the files, compiled with small
stand-ins for LVGL and ESPHome, and draw into an array of pixels. The compiler is the environment variable CXX, or c++,
g++ or clang++ on the path; without one the tests are skipped.
"""

from __future__ import annotations

import os
import random
import re
import shlex
import shutil
import struct
import subprocess

import pytest

from conftest import NO_PANELS
from conftest import PANELS as _FOUND
from node_runner import needs_node, node_json
from test_panel_configs import BINARY_H, LCD, UNITS_H, block, read

COMPILER = (
    shlex.split(os.environ.get("CXX", ""), posix=os.name != "nt")
    or [c for c in map(shutil.which, ("c++", "g++", "clang++")) if c is not None][:1]
)
pytestmark = [
    pytest.mark.skipif(_FOUND is None, reason=NO_PANELS),
    pytest.mark.skipif(not COMPILER, reason="no C++ compiler available"),
]

DAY = 86400
NOW = 1_760_000_000  # the end of every graph's window
LO, HI = 1, 2
LINE, LOW_MARK, HIGH_MARK = 0xFFFFFF, 0x1000000, 0x1000006  # the line's white; the marks: zone_color of the stand-in

_PRELUDE = """
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>
#define ESP_LOGE(...) do {} while (0)
#define ESP_LOGW(...) do {} while (0)
#define ESP_LOGI(...) do {} while (0)
#define ESP_LOGD(...) do {} while (0)
#define id(name) name
#define pdMS_TO_TICKS(ms) (ms)
static void vTaskDelay(int) {}
typedef uint32_t lv_color_t;
static lv_color_t lv_color_hex(uint32_t c) { return c; }
struct lv_obj_t { int w, h; std::vector<uint32_t> px; };
static void lvc_px(lv_obj_t *c, int x, int y, lv_color_t color) {
  if (x >= 0 && y >= 0 && x < c->w && y < c->h) c->px[y * c->w + x] = color;
}
static void lvc_vline(lv_obj_t *c, int x, int y0, int y1, lv_color_t color) {
  for (int y = std::min(y0, y1); y <= std::max(y0, y1); y++) lvc_px(c, x, y, color);
}
static void lvc_done(lv_obj_t *) {}
"""

_MAIN = """
int main() {
  std::string what;
  std::vector<uint8_t> file;
  std::vector<GLU2Reading> readings;
  uint32_t now = 0;
  while (std::cin >> what) {
    if (what == "file") {            // hours of readings (time, value), then the file's end as hexadecimal digits
      size_t n;
      std::string hex;
      std::cin >> now >> n >> hex;
      file.assign(sizeof(GLU2Header) + n * sizeof(GLU2Reading), 0);
      for (size_t i = 0; i < n; i++) {
        GLU2Reading r;
        std::cin >> r.timestamp >> r.value;
        memcpy(&file[sizeof(GLU2Header) + i * sizeof(GLU2Reading)], &r, sizeof(r));
      }
      for (size_t i = 0; i + 1 < hex.size(); i += 2) file.push_back((uint8_t) std::stoi(hex.substr(i, 2), nullptr, 16));
      backfill::binary_buf = file.data();
      backfill::binary_size = file.size();
      backfill::data_loaded = true;
      backfill::file_at = now;
      backfill::header.readings_offset = sizeof(GLU2Header);
      backfill::header.reading_count = (uint32_t) n;
      printf("%d ", gc_find_limit_runs(file.data(), file.size(), &backfill::runs_off, &backfill::runs_n));
      printf("%u %u\\n", (unsigned) backfill::runs_n, (unsigned) backfill::runs_off);
    } else {                         // marks <width> <height> <hours> | six <layout> | period <layout> <hours>
      lv_obj_t cv{0, 0, {}};
      int a, b = 0;
      std::cin >> a;
      if (what != "six") std::cin >> b;
      if (what == "marks") {
        uint32_t hours;
        std::cin >> hours;
        cv = {a, b, std::vector<uint32_t>(a * b, 0)};
        gc_draw_limit_marks(&cv, now - hours * 3600, hours * 3600, a, b, false, nullptr);
      } else {
        (what == "six" ? SIX : PERIOD)[a](&cv, now, b);
      }
      printf("%d %d", cv.w, cv.h);
      for (int i = 0; i < cv.w * cv.h; i++) if (cv.px[i] != 0) printf(" %d:%x", i, (unsigned) cv.px[i]);
      printf("\\n");
    }
  }
}
"""

# One layout's two graphs around the drawing code of its configuration: the 6-hour graph from the readings of the file
# (as the panel's own ring of readings), a period graph from backfill_load_period
_LAYOUT = """
namespace layout_%(k)d {
static void six(lv_obj_t *canvas_obj, uint32_t now_ts, int) {
  const int canvas_width = %(six_w)s, canvas_height = %(six_h)s;
  *canvas_obj = {canvas_width, canvas_height, std::vector<uint32_t>(canvas_width * canvas_height, 0)};
  const uint32_t window_seconds = 6 * 3600, window_start = now_ts - window_seconds;
  static int glucose_history[180];
  static uint32_t glucose_history_ts[180];
  const int glucose_history_count = (int) backfill::header.reading_count, glucose_history_index = 0;
  const int num_points = glucose_history_count;
  for (int i = 0; i < num_points; i++) {
    GLU2Reading r;
    memcpy(&r, backfill::binary_buf + sizeof(GLU2Header) + i * sizeof(r), sizeof(r));
    glucose_history[i] = r.value;
    glucose_history_ts[i] = r.timestamp;
  }
  auto glucose_to_y = [&](float v) -> int { return canvas_height - 1 - (int) (v * canvas_height / 400); };
  const GcLimitRun *live_run = nullptr;
%(six)s
}
static void period(lv_obj_t *cv, uint32_t, int hours) {
  const int CW = %(period_w)s, CH = %(period_h)s, width = CW;
  *cv = {CW, CH, std::vector<uint32_t>(CW * CH, 0)};
  static int data[%(period_w)s];
  static uint8_t join[%(period_w)s];
  backfill_load_period(data, CW, hours, nullptr, nullptr, join);
  const float gmin = 0, gmax = 400;
  auto g2y = [&](float v, float, float) -> int { return CH - 1 - (int) (v * CH / 400); };
%(period)s
}
}  // namespace layout_%(k)d
"""


def _source() -> str:
    """Return the program: the panels' functions and drawing code between the stand-ins."""
    h, units = read(BINARY_H), read(UNITS_H)
    out = [_PRELUDE, "namespace gcu {\n"]
    out += [re.search(r"constexpr int GLU_MAX = \d+;", units).group(0) + "\n", block(units, "enum Zone {", "\n")]
    out += ["\ninline int zone_color(int z) { return 0x1000000 + z; }\n"]
    out += [block(units, "constexpr uint32_t GAP_FLOOR_S", "}  // namespace gcu"), "}\n"]
    out += ["#pragma pack(push, 1)\nstruct GLU2Header { uint8_t bytes[40]; };\n"]
    out += [block(h, "struct GLU2Reading {", "};\n"), "};\n#pragma pack(pop)\n"]
    out += [block(h, f"static constexpr size_t {name}", "\n") + "\n" for name in ("GCL2_SIZE", "GCM1_SIZE")]
    out += [block(h, "static constexpr size_t GCR1_RUN_SIZE", "\nbool parse_binary(")]
    out += ["namespace backfill {\nstatic uint8_t *binary_buf;\nstatic size_t binary_size, runs_off;\n"]
    out += ["static bool data_loaded;\nstatic uint16_t runs_n;\nstatic uint32_t file_at;\n"]
    out += ["static struct { uint32_t reading_count, readings_offset, newest_ts; } header;\n"]
    out += ["static GcLimitRun delta_runs[1];\nstatic int delta_runs_n = 0;\n}\n"]
    out += [block(h, "static uint32_t gc_first_reading_at_or_after(", "\n}\n"), "\n}\n"]
    out += [block(h, "uint32_t backfill_window_end() {", "\n}\n"), "\n}\n"]
    out += [block(h, "class GcLimitRuns {", "\n};\n"), "\n};\n"]
    out += [block(h, "static bool gc_crosses_run(", "\n}\n"), "\n}\n"]
    out += [block(h, "int backfill_load_period(", "\n}\n"), "\n}\n"]
    out += [block(h, "static int32_t gc_time_x(", "\n}\n"), "\n}\n"]
    out += [block(h, "static constexpr int32_t GC_MARK_STRIP", "\n") + "\n"]
    out += [block(h, "static void gc_draw_point(", "\n}\n"), "\n}\n"]
    out += [block(h, "static void gc_draw_limit_marks(", "\n}\n"), "\n}\n"]
    for k, path in enumerate(LCD):
        text = read(path)
        six = block(text, "  - id: draw_glucose_graph\n", "\n  - id: ")
        out.append(
            _LAYOUT
            % {
                "k": k,
                "six_w": re.search(r"const int canvas_width = (\d+);", six).group(1),
                "six_h": re.search(r"const int canvas_height = (\d+);", six).group(1),
                "six": block(six, "          struct GraphPoint {", "          draw_marks();   // the limit"),
                "period_w": re.search(r"const int CW = (\d+);", text).group(1),
                "period_h": re.search(r"const int CH = (\d+);", text).group(1),
                "period": block(text, "                  const lv_color_t area_color", "// First pass")
                + "\n"
                + block(text, "                  auto mean_line = [&](bool underlay)", "lvc_done(cv);"),
            }
        )
    for name in ("six", "period"):
        layouts = ", ".join(f"layout_{k}::{name}" for k in range(len(LCD)))
        out.append(f"static void (*const {name.upper()}[])(lv_obj_t *, uint32_t, int) = {{{layouts}}};\n")
    return "".join(out) + _MAIN


@pytest.fixture(scope="module")
def panel(tmp_path_factory):
    """Compile the panels' code once; return a function that runs its commands and returns the lines it prints."""
    folder = tmp_path_factory.mktemp("panel_graphs")
    source, program = folder / "graphs.cpp", folder / "graphs.exe"
    source.write_text(_source(), encoding="utf-8")
    built = subprocess.run(
        [*COMPILER, "-std=gnu++20", "-O1", str(source), "-o", str(program)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert built.returncode == 0, built.stderr

    def run(*commands: str) -> list[str]:
        res = subprocess.run(
            [program], input="\n".join(commands), check=True, capture_output=True, text=True, timeout=60
        )
        return res.stdout.splitlines()

    return run


def _file(readings=(), runs=(), before: bytes = b"") -> str:
    """The command that loads a file: its readings [(time, mg/dL)], bytes before the block and the stretches."""
    end = before + struct.pack("<H", len(runs)) + b"".join(struct.pack("<IIB", *r) for r in runs) + b"GCR1"
    end += struct.pack("<14f", *([60.0] * 14)) + b"GCM1" + struct.pack("<14I", *range(14)) + b"GCL2"
    return f"file {NOW} {len(readings)} {end.hex()} " + " ".join(f"{t} {v}" for t, v in readings)


def _pixels(line: str) -> tuple[int, int, dict[tuple[int, int], int]]:
    """A graph's width, height and pixels {(x, y): color}; black ones are left out."""
    w, h, *px = line.split()
    out = {}
    for item in px:
        i, color = item.split(":")
        out[int(i) % int(w), int(i) // int(w)] = int(color, 16)
    return int(w), int(h), out


def _columns(px, color) -> set[int]:
    return {x for (x, _), c in px.items() if c == color}


def _many_runs(n: int, seed: int) -> list[tuple[int, int, int]]:
    """n stretches of 5 to 30 minutes over the last 180 days, of both kinds, oldest first."""
    rng = random.Random(seed)
    step = 180 * DAY // max(n, 1)
    starts = [NOW - 180 * DAY + i * step + rng.randrange(step // 2) for i in range(n)]
    return [(s, s + rng.randrange(300, min(1800, step // 2)), rng.choice((LO, HI))) for s in starts]


def test_the_number_of_stretches_is_found_whatever_it_is(panel):
    """The two bytes of the count are found from the end; from about 360 stretches on, the last byte of a stretch's end and
    its kind can look like a smaller count (0x01xx for LO, 0x02xx for HI), with every stretch after it valid."""
    counts = (0, 1, 2, 48, 96, 97, 255, 256, 300, 364, 501, 620, 900)
    before = bytes(random.Random(1).randrange(256) for _ in range(700))
    lines = panel(*(_file(runs=_many_runs(n, seed), before=before) for n in counts for seed in range(3)))
    found = [tuple(map(int, line.split()[:2])) for line in lines]
    assert found == [(1, n) for n in counts for _ in range(3)]


@pytest.mark.parametrize("width", [276, 340, 430, 550])
def test_every_stretch_of_the_window_has_its_marks(panel, width):
    """360 stretches, one every 12 hours: each has a mark of its kind at its place (within the 4 px from
    mark to mark), also in the oldest months."""
    runs = _many_runs(360, 5)
    _, line = panel(_file(runs=runs), f"marks {width} 150 {180 * 24}")
    _, _, px = _pixels(line)
    marked = {LO: _columns(px, LOW_MARK), HI: _columns(px, HIGH_MARK)}
    for start, _, kind in runs:
        x = (start - (NOW - 180 * DAY)) * width // (180 * DAY)
        assert any(c in marked[kind] for c in range(x - 4, x + 5)), (x, kind)


@needs_node
@pytest.mark.parametrize("hours", [24, 7 * 24, 180 * 24])
def test_the_marks_are_those_of_the_display_card(panel, hours):
    """The same stretches at the same width: the same mark pixels as the display card's (glucocraft-shared.js
    gcLimitMarks), and with a stretch that goes on at the window's end."""
    runs = [*_many_runs(360, 9)[:-1], (NOW - 1200, NOW, HI)]
    _, line = panel(_file(runs=runs), f"marks 340 150 {hours}")
    _, _, px = _pixels(line)
    names = {LO: "low", HI: "high"}
    card = node_json(f"""
      const svg = globalThis.glucocraftShared.gcLimitMarks({[[s, e, names[k]] for s, e, k in runs]}, {NOW - hours * 3600},
        {NOW}, 340, 150, {{ low: "#111111", high: "#222222" }});
      const marks = [...svg.matchAll(/<rect x="(\\d+)" y="(\\d+)" width="2" height="6" fill="(#\\w+)"/g)];
      process.stdout.write("\\u0001" + JSON.stringify(marks.map((m) => [+m[1], +m[2], m[3]])));""")
    want = {
        (x + dx, y + dy): LOW_MARK if color == "#111111" else HIGH_MARK
        for x, y, color in card
        for dx in range(2)
        for dy in range(6)
    }
    assert want and px == want


LAYOUTS = pytest.mark.parametrize("layout", range(len(LCD)), ids=[p.stem for p in LCD])
GRAPHS = pytest.mark.parametrize("graph", ["six", "period"])


def _graph(panel, graph: str, layout: int, readings, runs=()):
    """Draw the readings on the 6-hour graph or on the 24-hour graph; return the width, the window and the line's
    columns."""
    hours = 6 if graph == "six" else 24
    _, line = panel(_file(readings, runs), f"six {layout}" if graph == "six" else f"period {layout} {hours}")
    w, _, px = _pixels(line)
    start = NOW - hours * 3600
    return lambda t: (t - start) * w // (hours * 3600), px


def _dot(x_of, px, t: int) -> list[tuple[int, int]]:
    x = x_of(t)
    return [(a, b) for (a, b), c in px.items() if c == LINE and abs(a - x) <= 3]


@LAYOUTS
@GRAPHS
def test_a_single_reading_between_two_gaps_is_a_dot(panel, graph, layout):
    base = NOW - 5 * 3600
    readings = [(base + i * 300, 120) for i in range(6)]
    alone = base + 2 * 3600
    readings += [(alone, 290)] + [(base + 4 * 3600 + i * 300, 120) for i in range(6)]
    x_of, px = _graph(panel, graph, layout, readings)
    assert len(_dot(x_of, px, alone)) == 12  # 4 x 4 pixels without the corners


@LAYOUTS
@GRAPHS
def test_a_single_reading_between_two_stretches_is_a_dot(panel, graph, layout):
    """LO, one measured reading, LO: the stretches are not gaps, and the reading still stands alone."""
    t = NOW - 2 * 3600
    readings = [(t - 7200 + i * 300, 80) for i in range(5)] + [(t, 62)] + [(t + 6000 + i * 300, 80) for i in range(4)]
    runs = [(t - 5700, t, LO), (t + 300, t + 6000, LO)]
    x_of, px = _graph(panel, graph, layout, readings, runs)
    assert len(_dot(x_of, px, t)) == 12


@LAYOUTS
@GRAPHS
def test_the_only_reading_is_a_dot(panel, graph, layout):
    t = NOW - 3600
    x_of, px = _graph(panel, graph, layout, [(t, 110)])
    assert len(_dot(x_of, px, t)) == 12 == len(px)


@LAYOUTS
@GRAPHS
def test_the_line_breaks_across_a_short_stretch_and_goes_on_after_it(panel, graph, layout):
    """A 10-minute stretch between readings every 5 minutes is no gap: the line breaks between the readings on both
    sides of it, and nowhere else. The stretch ends at the time of the first measured reading after it."""
    first = NOW - 4 * 3600
    times = [first + i * 300 for i in range(40)]
    before, after = times[19], times[22]
    readings = [(t, 100) for t in times if not before < t < after]
    x_of, px = _graph(panel, graph, layout, readings, [(times[20], after, LO)])
    white = _columns(px, LINE)
    line = set(range(x_of(first), x_of(times[-1]) + 1))
    missing = line - white
    assert missing and missing <= set(range(x_of(before) + 1, x_of(after)))
    # without the stretch the line has no break
    x_of, px = _graph(panel, graph, layout, readings)
    assert line <= _columns(px, LINE)

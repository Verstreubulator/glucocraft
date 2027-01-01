# License: AGPL-3.0-only (LICENSE).
"""The CGM Report's curves where data are missing, on the page (www/glucocraft-report.js) and in the PDF
(report_pdf.py).

Rules under test:
  * the glucose profile's percentile bands end where its median line ends: nothing is drawn across the bins without
    data;
  * a bin alone between two gaps is drawn, in the glucose profile over its 15 minutes and in a daily profile as a short
    mark, and never outside the chart;
  * the glucose profile's grid and frame lie over the light 70 to 180 mg/dL background.
"""

from __future__ import annotations

import re
from itertools import pairwise

import pytest

from node_runner import needs_node
from test_report_outputs import _data, _page

pytest.importorskip("reportlab")
from glucocraft import report_pdf as P

PERCENTILES = {"p5": 80.0, "p25": 100.0, "p50": 120.0, "p75": 150.0, "p95": 200.0}


def _profile(bins) -> dict:
    """A glucose profile with values in the given 15-minute bins only."""
    return {k: [v + i % 2 if i in bins else None for i in range(96)] for k, v in PERCENTILES.items()}


def _shapes(path: str) -> list[list[float]]:
    """The x positions of each part of an SVG path."""
    return [[float(p.split(",")[0]) for p in part.rstrip("Z").split("L")] for part in path.split("M")[1:]]


# ------------------------------------------------------------------------------------------------ the page
def _page_profile(bins) -> dict:
    """The paths of the page's glucose profile and the order of its background, grid and frame."""
    return _page(
        "rSetZones(data.zones); RT_THR = data.thresholds;"
        "const svg = card.agp({ profile: data.p }, 'Glucose Profile');"
        'const g = svg.match(/<g clip-path[^>]*><path d="([^"]*)"[^>]*><path d="([^"]*)"[^>]*><path d="([^"]*)"/);'
        "return { outer: g[1], inner: g[2], median: g[3], width: card.chartW(),"
        " back: svg.indexOf('var(--gcr-band)'), grid: svg.indexOf('var(--gcr-grid)') };",
        {**_data(14, False), "p": _profile(bins)},
    )


@needs_node
def test_page_bands_and_median_end_at_the_same_gaps():
    out = _page_profile({*range(36), *range(64, 96)})  # no data from 9:00 to 16:00
    bin_w = (out["width"] - 84) / 96
    assert [len(xs) for xs in _shapes(out["median"])] == [36, 32]
    for band in (out["outer"], out["inner"]):
        assert band.count("Z") == 2
        shapes = _shapes(band)
        assert [len(xs) for xs in shapes] == [72, 64]  # there and back
        assert all(abs(b - a) < bin_w + 0.2 for xs in shapes for a, b in pairwise(xs))


@needs_node
@pytest.mark.parametrize("alone", [0, 40, 95])
def test_page_draws_a_bin_alone_over_its_15_minutes(alone):
    out = _page_profile({alone})
    bin_w = (out["width"] - 84) / 96
    left = 40 + alone * bin_w
    for path in (out["outer"], out["inner"], out["median"]):
        (xs,) = _shapes(path)
        assert min(xs) == pytest.approx(left, abs=0.1) and max(xs) == pytest.approx(left + bin_w, abs=0.1)


@needs_node
def test_page_grid_lies_over_the_background():
    out = _page_profile(set(range(96)))
    assert 0 < out["back"] < out["grid"]


@needs_node
def test_page_daily_profile_draws_a_value_between_two_gaps():
    day = [None] * 144
    day[0], day[60], day[143] = 100.0, 62.0, 120.0  # each alone: empty bins around it
    day[90:93] = [110.0, 210.0, 115.0]  # one bin above 180, and a gap before bin 92
    data = {
        **_data(14, False),
        "r": {"daily": [day], "daily_labels": ["Mon"], "daily_breaks": [[92]], "daily_weekdays": [0]},
    }
    paths = _page(
        "rSetZones(data.zones); RT_THR = data.thresholds;"
        "return [...card.dailyProfiles(data.r, 'Daily', [], 'x').matchAll(/<path d=\"([^\"]*)\"/g)].map((m) => m[1]);",
        data,
    )
    line, high, low = [_shapes(p) for p in paths]
    assert [len(xs) for xs in line] == [2] * 5 and len(high) == 1 and len(low) == 1
    assert all(0 <= min(xs) and max(xs) <= 100 and max(xs) - min(xs) >= 0.6 for xs in [*line, *high, *low])


# ------------------------------------------------------------------------------------------------ the PDF
class _Canvas:
    """Record what a chart draws: ("fill" / "stroke", the parts of the path), ("rect", ...) and ("line", ...)."""

    def __init__(self, canvas, calls):
        self._canvas, self._calls = canvas, calls

    def __getattr__(self, name):
        return getattr(self._canvas, name)

    def drawPath(self, path, stroke=1, fill=0, **kw):
        parts = []
        for x, y, op in re.findall(r"(\S+) (\S+) ([ml])(?=\s|$)", path.getCode()):
            if op == "m":
                parts.append([])
            parts[-1].append((float(x), float(y)))
        self._calls.append(("fill" if fill else "stroke", parts))
        return self._canvas.drawPath(path, stroke=stroke, fill=fill, **kw)

    def rect(self, x, y, w, h, stroke=1, fill=0):
        self._calls.append(("background" if fill else "frame", (x, w)))
        return self._canvas.rect(x, y, w, h, stroke=stroke, fill=fill)

    def line(self, *a):
        self._calls.append(("line", a))
        return self._canvas.line(*a)


def _drawn(monkeypatch, add) -> list:
    """What the figures that add(report) lays out draw."""
    calls = []
    monkeypatch.setattr(P.Report, "outline", lambda *a: None)  # the bookmarks need the headings before this one
    rp = P.Report({**_data(14, False), "sources": ["CGM"]}, True)
    rp.new_page()
    add(rp)
    rp.c = _Canvas(rp.c, calls)
    for fn in rp.pages[-1]:
        fn()
    return calls


@pytest.mark.parametrize("bins, points", [({*range(36), *range(64, 96)}, [36, 32]), ({0}, [2]), ({40}, [2])])
def test_pdf_bands_and_median_end_at_the_same_gaps(monkeypatch, bins, points):
    calls = _drawn(monkeypatch, lambda rp: rp.agp_curve({"profile": _profile(bins)}, "Glucose Profile"))
    (x, w) = next(a for kind, a in calls if kind == "frame")
    fills, strokes = [p for k, p in calls if k == "fill"], [p for k, p in calls if k == "stroke"]
    assert fills and strokes
    for path in fills:
        assert [len(part) for part in path] == [2 * n for n in points]
    for path in strokes:
        assert [len(part) for part in path] == points
    for path in [*fills, *strokes]:
        for part in path:
            assert all(abs(a[0] - b[0]) < w / 96 + 0.01 for a, b in pairwise(part))
            assert all(x - 0.01 <= px <= x + w + 0.01 for px, _y in part)


def test_pdf_grid_and_frame_lie_over_the_background(monkeypatch):
    calls = _drawn(monkeypatch, lambda rp: rp.agp_curve({"profile": _profile(set(range(96)))}, "Glucose Profile"))
    kinds = [kind for kind, _ in calls]
    assert kinds.count("background") == 1
    assert kinds.index("background") < kinds.index("line") < kinds.index("frame")


def test_pdf_daily_profile_draws_a_value_between_two_gaps(monkeypatch):
    day = [None] * 144
    day[0], day[60], day[143] = 100.0, 62.0, 120.0
    day[90:93] = [110.0, 210.0, 115.0]
    r = {"daily": [day], "daily_labels": ["Mon"], "daily_breaks": [[92]], "daily_weekdays": [0]}
    calls = _drawn(monkeypatch, lambda rp: rp.daily_profiles(r, "Daily", ()))
    (x, w) = next(a for kind, a in calls if kind == "frame")
    line, high, low = [p for k, p in calls if k == "stroke"]
    assert [len(part) for part in line] == [2] * 5 and len(high) == 1 and len(low) == 1
    for part in [*line, *high, *low]:
        assert part[1][0] - part[0][0] >= w / 144 - 0.01
        assert x - 0.01 <= part[0][0] and part[1][0] <= x + w + 0.01

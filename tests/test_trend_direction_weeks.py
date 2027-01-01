# License: AGPL-3.0-only (LICENSE).
"""The direction on the weekly trend pages (coordinator._directions): which weeks it compares.

Rule under test: the last 4 weeks with exactly the 4 weeks before them. Weeks further back change nothing, and each of
the 8 weeks counts.
"""

from __future__ import annotations

import types

import pytest
from glucocraft import coordinator as co


def _direction(values, make_stats):
    """The Time in Range page's direction for the weeks' values, the newest week first."""
    ns = types.SimpleNamespace(trend_week_values=co.GlucoCraftCoordinator.trend_week_values, trend_gmi14=[])
    weeks = [make_stats(pct_time_in_target_range=v) for v in values]
    return co.GlucoCraftCoordinator._directions(ns, weeks, [])["tir"]


@pytest.mark.parametrize("older", [20.0, 95.0])
def test_weeks_further_back_do_not_count(make_stats, older):
    assert _direction([70.0] * 8 + [older] * 4, make_stats) == "Stable"


@pytest.mark.parametrize("week", range(8))
def test_each_of_the_8_weeks_counts(make_stats, week):
    values = [70.0] * 12
    values[week] = 90.0
    assert _direction(values, make_stats) == ("Increasing" if week < 4 else "Decreasing")

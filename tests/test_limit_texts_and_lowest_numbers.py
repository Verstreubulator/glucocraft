# License: AGPL-3.0-only (LICENSE).
"""limits.classify at the lower end: a text that names a limit no sensor has, and the lowest numbers.

Rules under test:
- "<60": a reading below the measurement range. 60 is none of the sensors' lower limits (LOWER_CHOICES), so nothing is
  learned from it and the reading is LO at the source's own lower limit.
- A number below 13 mg/dL is an error code, no reading; from 13 mg/dL to the lower limit it is LO, both also with a
  fraction.
"""

from __future__ import annotations

import pytest
from glucocraft.limits import classify


@pytest.mark.parametrize("lower", [40, 50])
def test_a_text_with_a_limit_no_sensor_has_is_lo_at_the_source_s_limit(lower):
    c = classify("<60", None, lower)
    assert (c.kind, c.value, c.learned_lower) == ("low", float(lower), None)


@pytest.mark.parametrize(
    ("number", "kind"),
    [("1", "none"), ("12", "none"), ("12.5", "none"), ("12.9", "none"), ("13", "low"), ("13.5", "low")],
)
def test_the_lowest_numbers_are_error_codes_below_13_and_lo_from_13(number, kind):
    assert classify(number, None).kind == classify(float(number), None).kind == kind

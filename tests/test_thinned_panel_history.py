# License: AGPL-3.0-only (LICENSE).
"""panel_feed._thin: the readings of a long history that go into the panel file.

Rule under test: exactly as many readings as there is room for, in time order and without a repeated one, with and
without long intervals whose two readings are kept: one more would not fit the panel's buffer, one fewer leaves room
unused.
"""

from __future__ import annotations

import pytest
from glucocraft.panel_feed import _thin


@pytest.mark.parametrize("long_after", [(), (3000,), (1, 2500, 5998)])
@pytest.mark.parametrize("room", [1000, 1999, 2000])
def test_as_many_readings_as_there_is_room_for(long_after, room):
    """6000 readings a minute apart; after the ones named, an interval of 18 minutes more."""
    rows = [(60 * i + 1100 * sum(i > k for k in long_after), 100) for i in range(6000)]
    out = _thin(rows, room)
    assert len(out) == room
    assert out == sorted(set(out)) and set(out) <= set(rows)
    assert {rows[i] for k in long_after for i in (k, k + 1)} <= set(out)

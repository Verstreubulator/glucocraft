# License: AGPL-3.0-only (LICENSE).
"""The display colors (one set for the glucose value and the graph bands), the graph range colors of earlier versions,
the two backgrounds, the text color on them and the contrast note of the settings screen.

Rules under test (docs/DISPLAY_CONTRACT.md, docs/ACCESSIBILITY.md rules 2 and 8):
- ONE set of seven display colors (const.ZONE_COLORS, by default the CGM Report's time-in-ranges colors, the table the
  PDF's colors are built from) colors the glucose value and the graphs' range bands alike, so that a value always has
  the color of the band it lies in. The attribute band_colors is still published, equal to zone_colors, for older
  wall-panel firmware.
- A graph range color stored by an earlier version (band_color_<zone>, const.LEGACY_BAND_COLOR_KEYS) is carried over:
  const.zone_colors reads a valid one first, then color_<zone>, then the default; settings.known_entry_data copies a
  valid one into color_<zone> and drops the old key; a color saved on the Display card and wall panels screen replaces
  it (config_flow._async_finish drops the old keys first). A value that is not a color is ignored.
- card_background ("theme" or "#RRGGBB") and panel_background ("#RRGGBB"), black by default; card_foreground and
  panel_foreground are black or white, whichever contrasts more (None with the theme).
- Every stored value is read through settings.py: a value that is not valid is the default.
- The Display card and wall panels screen: the seven display colors, the card background as the theme or a color, the
  wall panel background, and the contrast note of the saved colors in one sentence: the display colors and the text
  color on each background, and the white graph labels on each color as drawn in its band (60 % over the graph's black
  area, the same on every background, so each band is listed once). It is accepted that the default very-low color
  is below 3:1 on black (2.58:1): the note says so, and the background, Outline text and the user's own colors are the
  remedy.
"""

from __future__ import annotations

import asyncio
import time
import types

import pytest
from glucocraft import config_flow as cf
from glucocraft import const as C
from glucocraft import contrast as K
from glucocraft import report_pdf as P
from glucocraft import settings as S

from test_config_flow_options import (
    OPTIONS,
    _defaults_input,
    _options_flow,
    _screen,
    _stored,
    schemas,  # noqa: F401 (the fixture)
)
from test_settings_harness import build, entry, tz_patch  # noqa: F401 (the fixture)

pytestmark = pytest.mark.usefixtures("tz_patch")

DEFAULT_ZONES = {z: c.upper() for z, c in C.ZONE_COLORS.items()}
# the default display colors with the two defaults that are below a minimum on black replaced, so that the tests below
# see only the colors they change: a lighter very low (#C62828, 3.74:1 on black; the default #9B1C1F is 2.58:1) and a
# darker amber high (#D9A31A, 5.36:1 under the white graph labels; the default #FCC21B is 4.11:1). Both are tested on
# their own.
ZONES_MET = {**DEFAULT_ZONES, "very_low": "#C62828", "high": "#D9A31A"}
LEGACY = C.LEGACY_BAND_COLOR_KEYS


# ------------------------------------------------------------------------------------------------ the defaults
def test_the_defaults_are_published(tmp_path):
    cfg = build(tmp_path).config()
    assert cfg["zone_colors"] == DEFAULT_ZONES  # the build contract (tests/test_accessibility_checks.py)
    assert cfg["band_colors"] == cfg["zone_colors"]  # one set: the bands have the value's colors
    assert (cfg["card_background"], cfg["card_foreground"]) == ("#000000", "#FFFFFF")
    assert (cfg["panel_background"], cfg["panel_foreground"]) == ("#000000", "#FFFFFF")


def test_the_default_range_colors_are_the_cgm_reports():
    """The AGP / CGM Report time-in-ranges palette, written out by hand; both in-range zones outside the tight range
    share one color, as in the report."""
    assert C.ZONE_COLORS == {
        "very_low": "#9B1C1F",
        "low": "#E5352B",
        "near_low": "#1F8F45",
        "tight_range": "#52B964",
        "near_high": "#1F8F45",
        "high": "#FCC21B",
        "very_high": "#F08A4B",
    }
    assert not hasattr(C, "BAND_COLORS") and not hasattr(C, "CONF_BAND_COLORS")  # no second set
    assert not hasattr(S, "band_colors")


def test_the_report_and_the_displays_share_one_table():
    assert P.AGP == {
        "vlow": C.ZONE_COLORS["very_low"],
        "low": C.ZONE_COLORS["low"],
        "target": C.ZONE_COLORS["near_low"],
        "tight": C.ZONE_COLORS["tight_range"],
        "high": C.ZONE_COLORS["high"],
        "vhigh": C.ZONE_COLORS["very_high"],
    }
    assert C.ZONE_COLORS["near_low"] == C.ZONE_COLORS["near_high"]  # in range outside the tight range: one color
    assert tuple(C.ZONE_COLORS) == C.ZONES and tuple(C.CONF_ZONE_COLORS) == C.ZONES == tuple(LEGACY)


# ------------------------------------------------------------------------------------------------ one set of colors
@pytest.mark.parametrize("zone", C.ZONES)
def test_a_values_color_is_its_bands_color(tmp_path, zone):
    """The user's color of one zone is the color of the value in that zone and of that zone's band: zone_colors and the
    band_colors kept for older panel firmware are the same mapping."""
    cfg = build(tmp_path, entry(**{C.CONF_ZONE_COLORS[zone]: "#12ab3c"})).config()
    assert cfg["zone_colors"][zone] == "#12AB3C"  # upper case for every consumer
    assert all(cfg["zone_colors"][z] == DEFAULT_ZONES[z] for z in C.ZONES if z != zone)
    assert cfg["band_colors"] == cfg["zone_colors"]


def test_the_range_colors_never_change_the_data(tmp_path, monkeypatch):
    """Both builds on one fixed clock: the panel file's header carries times derived from the time of the build."""
    fixed = float(int(time.time()))
    monkeypatch.setattr(time, "time", lambda: fixed)
    a = build(tmp_path / "a")
    b = build(tmp_path / "b", entry(**{LEGACY[z]: "#123456" for z in C.ZONES}))
    assert a.feed_bytes() == b.feed_bytes() and a.api_stats() == b.api_stats() and a.daily() == b.daily()


# ------------------------------------------------------------------------------------------------ earlier graph colors
def test_a_legacy_graph_color_comes_first():
    """The graph color the user chose in an earlier version, which the bands showed, stays the bands' color and is now
    the value's too: before the zone's own color, which comes before the default."""
    stored = {LEGACY["high"]: "#12ab3c", C.CONF_ZONE_COLORS["high"]: "#ABCDEF", C.CONF_ZONE_COLORS["low"]: "#FF00AA"}
    assert C.zone_colors(stored) == {**DEFAULT_ZONES, "high": "#12AB3C", "low": "#FF00AA"}
    assert C.zone_colors({LEGACY["very_low"]: "#7f1d1d"})["very_low"] == "#7F1D1D"  # without a zone color of its own


@pytest.mark.parametrize("value", ["red", "#12345", "#GGGGGG", 0x52B964, [82, 185, 100], None, True])
def test_an_invalid_legacy_graph_color_is_ignored(value):
    """A stored graph color that is not "#RRGGBB" counts as none: the zone's own color, else the default."""
    assert C.zone_colors({LEGACY["tight_range"]: value}) == DEFAULT_ZONES
    with_own = {LEGACY["tight_range"]: value, C.CONF_ZONE_COLORS["tight_range"]: "#abcdef"}
    assert C.zone_colors(with_own) == {**DEFAULT_ZONES, "tight_range": "#ABCDEF"}
    kept = S.known_entry_data(with_own)
    assert kept == {C.CONF_ZONE_COLORS["tight_range"]: "#abcdef"}  # the own color as stored, the old key dropped


def test_a_save_carries_a_legacy_graph_color_over():
    """settings.known_entry_data (every writer of the entry's data saves through it): a valid graph color of an earlier
    version becomes the zone's color, upper case, over a zone color stored beside it; no band_color_ key is written
    back, so the colors in use before and after the save are the same."""
    stored = {
        C.CONF_GLUCOSE_ENTITY: "sensor.cgm",
        LEGACY["low"]: "#12ab3c",
        C.CONF_ZONE_COLORS["low"]: "#ABCDEF",
        LEGACY["high"]: "#123456",
        LEGACY["very_high"]: "blue",
        C.CONF_ZONE_COLORS["near_low"]: "#FF00AA",
    }
    kept = S.known_entry_data(stored)
    assert kept == {
        C.CONF_GLUCOSE_ENTITY: "sensor.cgm",
        C.CONF_ZONE_COLORS["low"]: "#12AB3C",
        C.CONF_ZONE_COLORS["high"]: "#123456",
        C.CONF_ZONE_COLORS["near_low"]: "#FF00AA",
    }
    assert C.zone_colors(kept) == C.zone_colors(stored)
    assert S.known_entry_data(kept) == kept  # a second save changes nothing


def test_a_legacy_graph_color_is_published_for_the_value_and_the_bands(tmp_path):
    cfg = build(tmp_path, entry(**{LEGACY["high"]: "#123456", C.CONF_ZONE_COLORS["high"]: "#ABCDEF"})).config()
    assert cfg["zone_colors"] == cfg["band_colors"] == {**DEFAULT_ZONES, "high": "#123456"}


def _finish(stored: dict, updates: dict) -> dict:
    """The real config_flow._async_finish of a Configure screen that saved `updates` on an entry with `stored`: the
    entry data written."""
    saved = []

    async def reload(entry_id):
        return True

    flow = cf.GlucoCraftOptionsFlow(types.SimpleNamespace(data=dict(stored), entry_id="t"))
    flow.hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_update_entry=lambda e, data: saved.append(data), async_reload=reload)
    )
    flow._updates = dict(updates)
    flow.async_create_entry = lambda **kw: ("entry", kw)
    asyncio.run(flow._async_finish())
    return saved[-1]


@pytest.mark.usefixtures("schemas")
def test_the_display_screen_shows_a_legacy_graph_color_and_keeps_it_unchanged():
    stored = {**_stored(), LEGACY["high"]: "#123456", C.CONF_ZONE_COLORS["high"]: "#ABCDEF"}
    flow, shown, _ = _options_flow(stored)
    fields = {k.key: k.default for k in _screen(flow, shown, "displays") if hasattr(k, "default")}
    assert fields[C.CONF_ZONE_COLORS["high"]] == [18, 52, 86]  # #123456, the color the bands showed
    updates = _save({}, stored)
    assert updates[C.CONF_ZONE_COLORS["high"]] == "#123456"
    data = _finish(stored, updates)
    assert data[C.CONF_ZONE_COLORS["high"]] == "#123456" and not set(LEGACY.values()) & set(data)


@pytest.mark.usefixtures("schemas")
def test_a_color_saved_on_the_display_screen_wins_over_a_legacy_key():
    """The user changes the high color: the new choice is stored and the old graph color still in the entry is dropped
    first, so that settings.known_entry_data does not carry it over it again."""
    stored = {**_stored(), LEGACY["high"]: "#123456", LEGACY["low"]: "#654321"}
    updates = _save({C.CONF_ZONE_COLORS["high"]: [1, 2, 3]}, stored)
    data = _finish(stored, updates)
    assert data[C.CONF_ZONE_COLORS["high"]] == "#010203"
    assert data[C.CONF_ZONE_COLORS["low"]] == "#654321"  # shown as the zone's color and saved unchanged
    assert not set(LEGACY.values()) & set(data)
    assert C.zone_colors(data) == {**DEFAULT_ZONES, "high": "#010203", "low": "#654321"}
    # back to the default color: no color of its own, and no old graph color in its place
    data = _finish(stored, _save({C.CONF_ZONE_COLORS["high"]: [252, 194, 27]}, stored))
    assert C.CONF_ZONE_COLORS["high"] not in data and C.zone_colors(data)["high"] == "#FCC21B"
    # the reset: every zone at its default, every old graph color gone
    data = _finish(stored, _save({"colors_reset": True}, stored))
    assert C.zone_colors(data) == DEFAULT_ZONES and not set(LEGACY.values()) & set(data)


def test_another_screen_carries_a_legacy_graph_color_over():
    """A save of a screen without the colors (here the report's printer) stores the old graph color as the zone's."""
    stored = {C.CONF_GLUCOSE_ENTITY: "sensor.p", LEGACY["high"]: "#123456", C.CONF_ZONE_COLORS["high"]: "#ABCDEF"}
    data = _finish(stored, {C.CONF_PRINTER: "ipp://printer.local"})
    assert data == {
        C.CONF_GLUCOSE_ENTITY: "sensor.p",
        C.CONF_ZONE_COLORS["high"]: "#123456",
        C.CONF_PRINTER: "ipp://printer.local",
    }


# ------------------------------------------------------------------------------------------------ backgrounds
@pytest.mark.parametrize(
    "background, foreground",
    [("#000000", "#FFFFFF"), ("#ffffff", "#000000"), ("#777777", "#000000"), ("#1565C0", "#FFFFFF")],
)
def test_card_and_panel_background_and_their_text_color(tmp_path, background, foreground):
    cfg = build(tmp_path, entry(card_background=background, panel_background=background)).config()
    assert (cfg["card_background"], cfg["card_foreground"]) == (background.upper(), foreground)
    assert (cfg["panel_background"], cfg["panel_foreground"]) == (background.upper(), foreground)


def test_card_background_theme_has_no_text_color_of_its_own(tmp_path):
    cfg = build(tmp_path, entry(card_background="theme")).config()
    assert (cfg["card_background"], cfg["card_foreground"]) == ("theme", None)
    assert cfg["panel_background"] == "#000000"


@pytest.mark.parametrize("value", ["Theme", "white", "#FFF", None, 0, ["theme"]])
def test_card_background_invalid_value_is_black(value):
    assert S.setting({C.CONF_CARD_BACKGROUND: value}, C.CONF_CARD_BACKGROUND) == "#000000"


@pytest.mark.parametrize("value", ["theme", "black", [0, 0, 0], None])
def test_panel_background_invalid_value_is_black(value):
    assert S.setting({C.CONF_PANEL_BACKGROUND: value}, C.CONF_PANEL_BACKGROUND) == "#000000"


def test_black_or_white_text_meets_4_5_to_1_on_every_background():
    """One of black and white always reaches at least 4.58:1 (ACCESSIBILITY.md rule 2): every gray, and a grid of
    colors."""
    colors = [f"#{v:02X}{v:02X}{v:02X}" for v in range(256)]
    colors += [
        f"#{r:02X}{g:02X}{b:02X}" for r in range(0, 256, 15) for g in range(0, 256, 15) for b in range(0, 256, 15)
    ]
    worst = min(K.contrast_ratio(K.foreground(c), c) for c in colors)
    assert worst >= 4.58


def test_contrast_follows_the_wcag_definition():
    assert K.contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    # the default very-low color on black, by hand: R 155 -> 0.3277, G 28 -> 0.0116, B 31 -> 0.0137 (linear), so
    # L = 0.2126 * 0.3277 + 0.7152 * 0.0116 + 0.0722 * 0.0137 = 0.0790 and (0.0790 + 0.05) / 0.05 = 2.58
    assert round(K.contrast_ratio("#9B1C1F", "#000000"), 2) == 2.58
    assert round(K.contrast_ratio("#C62828", "#000000"), 2) == 3.74  # the lighter very low of ZONES_MET
    assert K.contrast_ratio("#123456", "#123456") == 1.0


# ------------------------------------------------------------------------------------------------ the contrast note
def _note(zones=None, card="#000000", panel="#000000"):
    return K.contrast_note({**ZONES_MET, **(zones or {})}, card, panel)


def test_contrast_note_default_colors_on_black():
    """With the default colors on the default black: of the display colors only very low is listed (2.58:1, written
    rounded down as 2.5:1, so that a ratio below a minimum never reads as more), which is accepted; and the white
    graph labels on the default high band (4.11:1). Every other default meets its minimum."""
    note = K.contrast_note(DEFAULT_ZONES, "#000000", "#000000")
    assert note == (
        "Very low on black: 2.5:1, below the 3:1 minimum for large text; "
        "White graph text on the high band: 4.1:1, below the 4.5:1 minimum for text."
    )
    assert _note() == "All colors meet the minimum contrast on this background."


def test_the_default_range_colors_on_black_and_on_white():
    """The value's colors as large text (3:1): on black only very low is below (2.58:1); on white tight range (2.48:1),
    high (1.63:1) and very high (2.49:1)."""
    below = {bg: {z for z, c in DEFAULT_ZONES.items() if K.contrast_ratio(c, bg) < 3} for bg in ("#000000", "#FFFFFF")}
    assert below == {"#000000": {"very_low"}, "#FFFFFF": {"tight_range", "high", "very_high"}}


def test_the_white_labels_on_each_band_as_drawn():
    """60 % of the band color over the graph's #0A0A0A: the measure of the accessibility checks and ACCESSIBILITY.md.
    The bands have the display colors."""
    ratios = {zone: K.band_label_contrast(color) for zone, color in C.ZONE_COLORS.items()}
    assert round(ratios["high"], 2) == 4.11
    assert min(r for zone, r in ratios.items() if zone != "high") >= 4.5
    assert round(ratios["very_low"], 2) == 12.91
    assert round(K.band_label_contrast("#FFFFFF"), 2) == round(K.contrast_ratio("#FFFFFF", "#9D9D9D"), 2)  # 0.6*255+4


def test_each_band_is_listed_once_on_two_backgrounds():
    note = _note({"low": "#FFFF80", "near_high": "#FFFFFF"}, card="#FFFFFF", panel="#000000")
    assert note.count("White graph text on the low band: ") == 1
    assert "White graph text on the in-range band above the tight range: " in note
    assert "the in-range band below the tight range" not in note  # #1F8F45: 8.30:1
    assert note.endswith("below the 4.5:1 minimum for text.") and note.count(". ") == 0


def test_contrast_note_lists_each_color_below_the_minimum():
    ratio = K.contrast_ratio("#7F1D1D", "#000000")
    assert ratio < 3
    expected = f"Very low on black: {int(ratio * 10) / 10:.1f}:1, below the 3:1 minimum for large text."
    assert _note({"very_low": "#7F1D1D"}) == expected


def test_contrast_note_on_white():
    note = _note(card="#FFFFFF", panel="#FFFFFF")
    assert "Tight range on white: 2.4:1, below the 3:1 minimum for large text" in note  # #52B964 2.48:1
    assert "High on white: 2.2:1" in note and "Very high on white: 2.4:1" in note  # #D9A31A 2.28:1, #F08A4B 2.49:1
    assert "Very low" not in note and "In range" not in note and "Low on" not in note  # 5.62:1, 4.14:1, 4.31:1
    assert note.endswith(".") and "\n" not in note and note.count(". ") == 0  # one sentence, the items joined by ";"


def test_contrast_note_names_the_display_when_the_backgrounds_differ():
    note = _note(card="#FFFFFF", panel="#000000")
    assert "on white (display card)" in note and "(wall panels)" not in note
    assert _note(card="#000000", panel="#123456").startswith("Very low on #123456 (wall panels): ")
    assert _note(card="#000000", panel="#101010") == "All colors meet the minimum contrast on both backgrounds."


def test_contrast_note_with_the_theme():
    theme = " The display card follows the Home Assistant theme, so its contrast depends on the theme."
    assert _note(card="theme") == "All colors meet the minimum contrast on the wall panel background." + theme
    note = _note(card="theme", panel="#FFFFFF")
    assert note.startswith("Tight range on white (wall panels): 2.4:1") and note.endswith(theme)


def test_contrast_note_rounds_down():
    """A ratio below a minimum never reads as that minimum."""
    assert K._ratio_text(2.96) == "2.9:1" and K._ratio_text(4.499) == "4.4:1" and K._ratio_text(3.0) == "3.0:1"
    assert K._ratio_text(K.contrast_ratio("#9B1C1F", "#000000")) == "2.5:1"  # 2.58


# ------------------------------------------------------------------------------------------------ the settings screen
@pytest.mark.usefixtures("schemas")
def test_the_screen_shows_the_note_of_the_saved_colors():
    stored = {**_stored(), C.CONF_CARD_BACKGROUND: "#FFFFFF", C.CONF_PANEL_BACKGROUND: "#FFFFFF"}
    flow, shown, _ = _options_flow(stored)
    _screen(flow, shown, "displays")
    assert shown[-1]["description_placeholders"]["contrast_note"] == K.contrast_note(
        DEFAULT_ZONES, "#FFFFFF", "#FFFFFF"
    )
    assert "{contrast_note}" in OPTIONS["displays"]["description"]


def _save(changes: dict, stored: dict | None = None):
    """Save the Display card and wall panels screen with its defaults and `changes`; return the updates saved."""
    flow, shown, saved = _options_flow(stored or _stored())
    user_input = _defaults_input(_screen(flow, shown, "displays"))
    user_input.update(changes)
    assert asyncio.run(flow.async_step_displays(user_input))[0] == "done"
    return saved[-1]


@pytest.mark.usefixtures("schemas")
def test_saving_unchanged_stores_the_defaults():
    updates = _save({})
    assert all(updates[k] is None for k in C.CONF_ZONE_COLORS.values())  # removed on saving: the default
    assert updates[C.CONF_CARD_BACKGROUND] == "#000000" and updates[C.CONF_PANEL_BACKGROUND] == "#000000"
    assert cf.FIELD_CARD_BACKGROUND_COLOR not in updates
    assert not {"graph_colors", "band_colors_reset", *LEGACY.values()} & set(updates)  # no second set of colors


@pytest.mark.usefixtures("schemas")
def test_saving_a_range_color_and_the_reset():
    updates = _save({C.CONF_ZONE_COLORS["high"]: [18, 52, 86]})
    assert updates[C.CONF_ZONE_COLORS["high"]] == "#123456"
    assert updates[C.CONF_ZONE_COLORS["low"]] is None
    stored = {**_stored(), C.CONF_ZONE_COLORS["high"]: "#123456"}
    flow, shown, _ = _options_flow(stored)
    fields = {k.key: k.default for k in _screen(flow, shown, "displays") if hasattr(k, "default")}
    assert fields[C.CONF_ZONE_COLORS["high"]] == [18, 52, 86]
    reset = _save({"colors_reset": True}, stored)
    assert all(reset[k] is None for k in C.CONF_ZONE_COLORS.values())


@pytest.mark.usefixtures("schemas")
def test_saving_the_card_background():
    assert _save({C.CONF_CARD_BACKGROUND: "theme"})[C.CONF_CARD_BACKGROUND] == "theme"
    colored = _save({C.CONF_CARD_BACKGROUND: "color", cf.FIELD_CARD_BACKGROUND_COLOR: [255, 255, 255]})
    assert colored[C.CONF_CARD_BACKGROUND] == "#FFFFFF"
    # a stored theme shows "Home Assistant theme" and the black default in the color picker
    flow, shown, _ = _options_flow({**_stored(), C.CONF_CARD_BACKGROUND: "theme"})
    fields = {k.key: k.default for k in _screen(flow, shown, "displays") if hasattr(k, "default")}
    assert fields[C.CONF_CARD_BACKGROUND] == "theme" and fields[cf.FIELD_CARD_BACKGROUND_COLOR] == [0, 0, 0]


@pytest.mark.usefixtures("schemas")
def test_saving_the_panel_background():
    assert _save({C.CONF_PANEL_BACKGROUND: [240, 240, 240]})[C.CONF_PANEL_BACKGROUND] == "#F0F0F0"

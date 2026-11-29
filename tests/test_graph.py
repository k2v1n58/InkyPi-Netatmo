from datetime import timezone

from netatmo_plugin import helpers as h
from netatmo_plugin.graph import build_graph

NOW = 1_800_000_000 - 1_800_000_000 % 3600 + 1200  # hh:20 UTC


def _graph(**kw):
    past = [(NOW - 3600 * i, 5.0 + i % 3) for i in range(24, 0, -1)] + [(NOW, 7.5)]
    future = [(NOW + 3600 * i, 8.0 + i % 4) for i in range(1, 25)]
    hourly = [
        {"ts": NOW - NOW % 3600 + 3600 * k, "temp": 6, "precip": 0, "code": 3, "is_day": 8 <= (k % 24) <= 16}
        for k in range(-25, 26)
    ]
    return build_graph(past, future, NOW, timezone.utc, hourly=hourly, days_abbr=list("MTWTFSS"), **kw)


def test_now_sits_in_the_middle_with_the_live_reading():
    g = _graph()
    now = next(m for m in g["marks"] if m["kind"] == "now")
    assert now["x"] == 50.0 and now["label"] == "8°"  # 7.5 rounded
    assert g["has_past"] and g["has_future"]
    assert any(c.get("now") and c["x"] == 50.0 for c in g["hours"])


def test_markers_stay_within_padded_edges_and_avoid_duplicates():
    g = _graph()
    assert all(2.0 <= m["x"] <= 98.0 for m in g["marks"])
    # Step marks stay spaced apart from every other mark
    steps = [m for m in g["marks"] if m["kind"] == "step"]
    others = [m for m in g["marks"] if m["kind"] != "step"]
    for s in steps:
        assert all(abs(s["x"] - o["x"]) > 8.0 for o in others)


def test_icons_and_day_night_cover_both_halves():
    g = _graph()
    xs = [c["x"] for c in g["icons"]]
    assert min(xs) < 10 and max(xs) > 90 and len(xs) == 16  # every 3h over 48h
    assert {s["kind"] for s in g["day_night"]} == {"day", "night"}
    assert abs(sum(s["width"] for s in g["day_night"]) - 100) < 0.5
    assert 'id="tg-past"' in g["svg"] and 'id="tg-future"' in g["svg"]


def test_icon_step_and_hide_icons():
    g6 = _graph(icon_step=6)
    g12 = _graph(icon_step=12)
    g_off = _graph(show_icons=False)
    assert len(g6["icons"]) == 8
    assert len(g12["icons"]) == 4
    assert g_off["icons"] == []


def test_rain_one_label_per_spell_and_split_at_now():
    g = _graph(
        rain_past=[(NOW - 7200, 0.4), (NOW - 3600, 1.0)],
        rain_future=[(NOW + 3600, 2.0), (NOW + 7200, 0.0), (NOW + 36000, 0.05)],
        rain_fmt=lambda mm: f"{mm:.1f}",
    )
    assert [r["label"] for r in g["rain_labels"]] == ["1.4", "2.0"]  # 0.05 mm is ignored


def test_forecast_skips_points_before_or_too_close_to_now():
    past = [(NOW - 3600, 5.0), (NOW, 6.0)]
    future = [(NOW - 1800, 4.0), (NOW + 600, 12.0), (NOW + 3600, 7.0), (NOW + 7200, 8.0)]
    g = build_graph(past, future, NOW, timezone.utc)
    assert g and g["has_past"] and g["has_future"]
    # Point at NOW + 10 min (12.0°) is skipped to avoid a vertical cliff right at Now
    assert all(m["label"] != "12°" for m in g["marks"])


def test_nothing_to_plot():
    assert build_graph([], [], NOW, timezone.utc) is None


def test_hourly_series_and_current_values():
    data = {
        "utc_offset_seconds": 0,
        "timezone": "GMT",
        "hourly": {
            "time": ["2026-11-21T10:00", "2026-11-21T11:00"],
            "temperature_2m": [5, 6],
            "precipitation": [0, 0.3],
            "weather_code": [3, 61],
            "is_day": [1, 0],
            "visibility": [24140, 800],
        },
        "hourly_units": {"visibility": "m"},
        "daily": {"sunrise": ["2026-11-21T08:08"], "sunset": ["2026-11-21T17:03"]},
    }
    s = h.hourly_series(data)
    assert [e["code"] for e in s] == [3, 61] and s[1]["ts"] - s[0]["ts"] == 3600 and s[1]["is_day"] is False
    assert h.daily_clock(data, "sunrise", "%H:%M") == "08:08"
    assert h.daily_clock(data, "sunset", "%I:%M") == "5:03"
    assert h.daily_clock({}, "sunset", "%H:%M") is None

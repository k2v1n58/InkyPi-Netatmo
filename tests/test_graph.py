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


def test_icons_and_gradients_cover_both_halves():
    g = _graph()
    xs = [c["x"] for c in g["icons"]]
    assert min(xs) < 10 and max(xs) > 90 and len(xs) == 16  # every 3h over 48h
    assert 'id="tg-past"' in g["svg"] and 'id="tg-future"' in g["svg"]


def test_icon_step_and_hide_icons():
    g2 = _graph(icon_step=2)
    g3 = _graph(icon_step=3)
    g4 = _graph(icon_step=4)
    g6 = _graph(icon_step=6)
    g12 = _graph(icon_step=12)
    g_off = _graph(show_icons=False)
    assert len(g6["icons"]) == 8
    assert len(g12["icons"]) == 4
    assert g_off["icons"] == []
    # Every non-Now hour label aligns exactly with an icon when icon_step is 2, 3, or 4
    for g in (g2, g3, g4):
        icon_xs = {c["x"] for c in g["icons"]}
        hour_xs = [c["x"] for c in g["hours"] if not c.get("now") and not c.get("dot")]
        assert hour_xs and all(x in icon_xs for x in hour_xs)
    # At 2h icons, clock labels are spaced every 4h (1 label per 2 icons) and midpoint dots align on odd 2h icons
    assert len([c for c in g2["hours"] if not c.get("now") and not c.get("dot")]) == len([c for c in g4["hours"] if not c.get("now") and not c.get("dot")])
    g2_mid_dots = [c["x"] for c in g2["hours"] if c.get("dot") and c.get("mid")]
    assert g2_mid_dots and all(x in {c["x"] for c in g2["icons"]} for x in g2_mid_dots)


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


def test_zero_reference_and_negative_fill():
    past_pos = [(NOW - 3600 * i, 12.0 + i % 3) for i in range(6, 0, -1)] + [(NOW, 14.0)]
    future_pos = [(NOW + 3600 * i, 15.0 + i % 2) for i in range(1, 7)]
    g_pos = build_graph(past_pos, future_pos, NOW, timezone.utc)
    assert g_pos["zero_y"] is None
    assert 'clip-pos' not in g_pos["svg"]
    assert 'url(#tg-past)' in g_pos["svg"] and 'url(#tg-past-neg)' not in g_pos["svg"]

    past_neg = [(NOW - 3600 * i, -6.0 + i % 3) for i in range(6, 0, -1)] + [(NOW, -4.0)]
    future_neg = [(NOW + 3600 * i, -5.0 + i % 2) for i in range(1, 7)]
    g_neg = build_graph(past_neg, future_neg, NOW, timezone.utc)
    assert g_neg["zero_y"] is None
    assert 'url(#tg-past-neg)' in g_neg["svg"] and 'url(#tg-future-neg)' in g_neg["svg"]

    past_cross = [(NOW - 3600 * i, -3.0 + i) for i in range(6, 0, -1)] + [(NOW, 1.0)]
    future_cross = [(NOW + 3600 * i, 2.0 - i) for i in range(1, 7)]
    g_cross = build_graph(past_cross, future_cross, NOW, timezone.utc)
    assert g_cross["zero_y"] is not None and g_cross["zero_label"] == "0°"
    assert 'clip-pos' in g_cross["svg"] and 'clip-neg' in g_cross["svg"]
    assert 'url(#tg-past)' in g_cross["svg"] and 'url(#tg-past-neg)' in g_cross["svg"]


def test_asymmetric_past_and_future_hours():
    # -6h / +24h -> 30h total, Now sits at 6/30 = 20% from the left
    g = _graph(past_hours=6, future_hours=24)
    assert g["now_x"] == 20.0
    now_mark = next(m for m in g["marks"] if m["kind"] == "now")
    now_tick = next(c for c in g["hours"] if c.get("now"))
    assert now_mark["x"] == 20.0 and now_tick["x"] == 20.0
    # Future markers between 20% and 50% are tagged as future (blue), not past
    mid_future = [m for m in g["marks"] if 25.0 < m["x"] < 50.0]
    assert mid_future and all(m["fut"] for m in mid_future)

    # Forecast-only (0h past, 24h future)
    g_fut = _graph(past_hours=0, future_hours=24)
    assert g_fut["now_x"] == 0.0 and not g_fut["has_past"] and g_fut["has_future"]
    assert next(m for m in g_fut["marks"] if m["kind"] == "now")["pos"] == "upright"

    # History-only (24h past, 0h future)
    g_past = _graph(past_hours=24, future_hours=0)
    assert g_past["now_x"] == 100.0 and g_past["has_past"] and not g_past["has_future"]
    assert next(m for m in g_past["marks"] if m["kind"] == "now")["pos"] == "upleft"

    # Both 0h -> nothing to plot
    assert _graph(past_hours=0, future_hours=0) is None

    # Hour ticks stay aligned with icons on asymmetric windows for 2h, 3h, 4h, 6h
    for step in (2, 3, 4, 6):
        ga = _graph(past_hours=6, future_hours=24, icon_step=step)
        icon_xs = {c["x"] for c in ga["icons"]}
        hour_xs = [c["x"] for c in ga["hours"] if not c.get("now") and not c.get("dot")]
        assert hour_xs and all(x in icon_xs for x in hour_xs)
    ga2 = _graph(past_hours=6, future_hours=24, icon_step=2)
    ga4 = _graph(past_hours=6, future_hours=24, icon_step=4)
    assert len([c for c in ga2["hours"] if not c.get("now") and not c.get("dot")]) == len([c for c in ga4["hours"] if not c.get("now") and not c.get("dot")])
    # Midpoint dots appear between hour labels even when icons are hidden
    assert any(c.get("dot") for c in ga2["hours"])
    assert any(c.get("dot") for c in _graph(past_hours=6, future_hours=24, show_icons=False)["hours"])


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

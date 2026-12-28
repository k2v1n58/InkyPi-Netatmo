"""Configurable past/future temperature and rain graph for Netatmo + Open-Meteo.

Left side (past_hours -> Now): outdoor temperatures measured by the Netatmo
outdoor module (or Open-Meteo fallback) and measured rain from the Netatmo rain
gauge.
Right side (Now -> future_hours): hourly temperature and precipitation forecast
from Open-Meteo.
Hourly weather icons come from Open-Meteo hourly data (past hours included),
and clock ticks align automatically with the chosen icon interval.
When temperatures cross freezing (0°C / 32°F), a dashed zero line is drawn and
the gradient fill inverts above the curve for sub-zero values.

The SVG only holds vector paths and is stretched inside its container
(preserveAspectRatio=none); temperature labels, rain totals, icons, zero label,
and clock ticks are returned as percentages and positioned in HTML so text is
never distorted.
"""

from datetime import datetime

from .icons import weather_icon_name

COLOR_PAST = "#d9480f"       # Measured (Netatmo)
COLOR_PAST_FILL = "#fccc05"  # Warm yellow fill under past curve (like InkyPi weather)
COLOR_FUTURE = "#1c5fd4"     # Forecast (Open-Meteo)
COLOR_RAIN = "#1c5fd4"

W, H = 760, 122
TEMP_TOP, TEMP_BOTTOM = 26, 88
RAIN_MAX = 30                # Tallest rain bar


def _smooth_path(points):
    """Smooth curve (Catmull-Rom -> Bezier) without vertical overshoot."""
    if len(points) < 2:
        return ""
    d = [f"M {points[0][0]:.1f},{points[0][1]:.1f}"]
    n = len(points)
    for i in range(n - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1, p2 = points[i], points[i + 1]
        p3 = points[i + 2] if i + 2 < n else p2
        lo, hi = min(p1[1], p2[1]), max(p1[1], p2[1])
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, min(max(p1[1] + (p2[1] - p0[1]) / 6, lo), hi))
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, min(max(p2[1] - (p3[1] - p1[1]) / 6, lo), hi))
        d.append(f"C {c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(d)


def _interp(points, ts):
    """Linear interpolation in a sorted (ts, value) list; None outside it."""
    if not points or ts < points[0][0] or ts > points[-1][0]:
        return None
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= ts <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (ts - t0) / (t1 - t0)
    return points[-1][1]


def _label_position(y_prev, y, y_next):
    """Side of a point where its label will not cover the curve (y downwards)."""
    if y_prev is None or y_next is None:
        return "up"
    if (y <= y_prev and y <= y_next) or (y >= y_prev and y >= y_next):  # peak or valley
        return "up"
    slope = y_next - y_prev
    if abs(slope) < 1.5:
        return "up"
    return "upleft" if slope < 0 else "upright"  # rising: curve is lower on the left


def _fmt_temp(v):
    return f"{round(v)}°"


def build_graph(past, future, now_ts, tz, hourly=None, rain_past=None, rain_future=None,
                rain_fmt=None, hour_fmt="%H:00", days_abbr=None, now_label="Now",
                span_hours=24, past_hours=None, future_hours=None,
                icon_step=3, show_icons=True, zero=0.0):
    """Builds graph data for template.html, or returns None if nothing to plot.

    past / future: sorted [(ts, temp)] in display units; `past` ends with the live
    reading at `now_ts`.
    hourly: helpers.hourly_series() entries for weather icons.
    rain_past / rain_future: [(ts, mm)] rain measurements and forecasts.
    rain_fmt: callable mm -> formatted string in display units.
    past_hours / future_hours: hours before/after Now (0..24 each; default `span_hours`).
    icon_step: place weather icons every N hours (2, 3, 4, 6, 12).
    zero: freezing/zero reference value in display units (0.0 for °C, 32.0 for °F).
    """
    past_h = span_hours if past_hours is None else max(0, min(int(past_hours), 24))
    future_h = span_hours if future_hours is None else max(0, min(int(future_hours), 24))
    total_hours = past_h + future_h
    if total_hours <= 0:
        return None
    start, end = now_ts - past_h * 3600, now_ts + future_h * 3600
    now_pct = round(past_h / total_hours * 100, 2)
    icon_step = max(int(icon_step or 3), 1)

    past_all = sorted((ts, v) for ts, v in past if v is not None and ts <= now_ts)
    past = [(ts, v) for ts, v in past_all if ts >= start]
    # Anchor left edge at `start` (interpolate if data exists before `start`, or
    # extend cleanly if the oldest hourly reading is within 2h of `start`).
    if past_h > 0 and past and past[0][0] > start:
        v_start = _interp(past_all, start)
        if v_start is not None:
            past = [(start, v_start)] + past
        elif past[0][0] - start <= 7200:
            past = [(start, past[0][1])] + past

    # Skip forecast points too close (< 30 min) to `now_ts` when bridging from live
    # Netatmo reading, preventing a sharp vertical step right at "Now".
    future_all = sorted((ts, v) for ts, v in future if v is not None and ts > now_ts)
    future_in = [(ts, v) for ts, v in future_all if ts <= end] if future_h > 0 else []
    if future_h > 0 and future_in and past and past[-1][0] == now_ts:
        bridged = [p for p in future_in if p[0] >= now_ts + 1800]
        future = [past[-1]] + (bridged or future_in)
    else:
        future = future_in
    # Anchor right edge at `end` (interpolate if forecast extends past `end`, or
    # extend cleanly if the last forecast hour is within 2h of `end`).
    if future_h > 0 and future and future[-1][0] < end:
        v_end = _interp(future_all, end)
        if v_end is not None:
            future = future + [(end, v_end)]
        elif end - future[-1][0] <= 7200:
            future = future + [(end, future[-1][1])]

    allpts = past + [p for p in future if not past or p[0] > past[-1][0]]
    if len(allpts) < 2:
        return None

    temps = [v for _, v in allpts]
    tmin, tmax = min(temps), max(temps)
    trange = max(tmax - tmin, 2.0)

    def x_of(ts):
        return (ts - start) / (end - start) * W

    def y_of(v):
        return TEMP_TOP + (1 - (v - tmin) / trange) * (TEMP_BOTTOM - TEMP_TOP)

    def pct(val, total):
        return round(val / total * 100, 2)

    # Positive vs negative fill orientation around `zero`:
    # - All positive (tmin >= zero): fill hangs below the curve down to the baseline (H).
    # - All negative (tmax <= zero): fill hangs above the curve up to the top (0).
    # - Crossing zero (tmin < zero < tmax): fill meets the horizontal zero line (below
    #   the curve for positive values, above the curve for negative values).
    crosses_zero = tmin < zero < tmax
    all_negative = tmax <= zero
    y_zero = y_of(zero) if crosses_zero else (0.0 if all_negative else float(H))
    pos_y2 = y_zero if crosses_zero else float(H)
    neg_y1 = y_zero if crosses_zero else 0.0

    # Gradients inspired by InkyPi's built-in weather plugin (warm yellow under measured,
    # soft blue under forecast, blue fade on rain bars; vertically inverted below zero).
    defs = [
        f'<linearGradient id="tg-past" gradientUnits="userSpaceOnUse" x1="0" y1="{TEMP_TOP}" x2="0" y2="{pos_y2:.1f}">'
        f'<stop offset="0" stop-color="{COLOR_PAST_FILL}" stop-opacity="0.72"/>'
        f'<stop offset="1" stop-color="{COLOR_PAST_FILL}" stop-opacity="0"/>'
        f'</linearGradient>',
        f'<linearGradient id="tg-future" gradientUnits="userSpaceOnUse" x1="0" y1="{TEMP_TOP}" x2="0" y2="{pos_y2:.1f}">'
        f'<stop offset="0" stop-color="{COLOR_FUTURE}" stop-opacity="0.34"/>'
        f'<stop offset="1" stop-color="{COLOR_FUTURE}" stop-opacity="0"/>'
        f'</linearGradient>',
        f'<linearGradient id="tg-past-neg" gradientUnits="userSpaceOnUse" x1="0" y1="{neg_y1:.1f}" x2="0" y2="{TEMP_BOTTOM}">'
        f'<stop offset="0" stop-color="{COLOR_PAST_FILL}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{COLOR_PAST_FILL}" stop-opacity="0.72"/>'
        f'</linearGradient>',
        f'<linearGradient id="tg-future-neg" gradientUnits="userSpaceOnUse" x1="0" y1="{neg_y1:.1f}" x2="0" y2="{TEMP_BOTTOM}">'
        f'<stop offset="0" stop-color="{COLOR_FUTURE}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{COLOR_FUTURE}" stop-opacity="0.34"/>'
        f'</linearGradient>',
        f'<linearGradient id="rg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{COLOR_RAIN}" stop-opacity="0.92"/>'
        f'<stop offset="1" stop-color="{COLOR_RAIN}" stop-opacity="0.25"/>'
        f'</linearGradient>',
    ]
    if crosses_zero:
        defs.append(
            f'<clipPath id="clip-pos"><rect x="0" y="0" width="{W}" height="{y_zero:.1f}"/></clipPath>'
            f'<clipPath id="clip-neg"><rect x="0" y="{y_zero:.1f}" width="{W}" height="{H - y_zero:.1f}"/></clipPath>'
        )
    parts = [f'<defs>{"".join(defs)}</defs>']

    # ---- Temperature area fills (drawn behind rain bars & curves)
    past_pts = [(x_of(t), y_of(v)) for t, v in past]
    future_pts = [(x_of(t), y_of(v)) for t, v in future]
    past_path = _smooth_path(past_pts) if len(past_pts) >= 2 else ""
    future_path = _smooth_path(future_pts) if len(future_pts) >= 2 else ""

    for path, pts, grad_pos, grad_neg in (
        (past_path, past_pts, "tg-past", "tg-past-neg"),
        (future_path, future_pts, "tg-future", "tg-future-neg"),
    ):
        if not path:
            continue
        area = f'{path} L {pts[-1][0]:.1f},{y_zero:.1f} L {pts[0][0]:.1f},{y_zero:.1f} Z'
        if crosses_zero:
            parts.append(f'<path d="{area}" fill="url(#{grad_pos})" clip-path="url(#clip-pos)" stroke="none"/>')
            parts.append(f'<path d="{area}" fill="url(#{grad_neg})" clip-path="url(#clip-neg)" stroke="none"/>')
        else:
            grad = grad_neg if all_negative else grad_pos
            parts.append(f'<path d="{area}" fill="url(#{grad})" stroke="none"/>')

    if crosses_zero:
        parts.append(
            f'<line x1="0" y1="{y_zero:.1f}" x2="{W}" y2="{y_zero:.1f}" '
            f'stroke="#333" stroke-width="0.8" stroke-dasharray="4,4" vector-effect="non-scaling-stroke"/>'
        )

    # ---- Rain bars (measured on the left, forecast on the right)
    # Snap hourly past rain buckets to exact hours so Netatmo bars align with hour ticks/dots
    def _snap_hour(ts):
        return int(round(ts / 3600) * 3600)

    rain = ([(_snap_hour(ts), mm, "past") for ts, mm in (rain_past or []) if start <= ts <= now_ts and mm]
            + [(ts, mm, "future") for ts, mm in (rain_future or []) if now_ts < ts <= end and mm])
    rain = [(ts, mm, side) for ts, mm, side in rain if start <= ts <= end]
    rain.sort()
    rain_labels = []
    wet = [(ts, mm, side) for ts, mm, side in rain if mm >= 0.1]
    if wet:
        scale = max(1.0, max(mm for _, mm, _ in wet))
        bar_w = min(max(W / total_hours - 2, 4.0), 34.0)
        for ts, mm, _side in wet:
            bh = max(mm / scale * RAIN_MAX, 3.0)
            rx = x_of(ts) - bar_w / 2
            ry = H - bh
            parts.append(
                f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                f'rx="2" fill="url(#rg)"/>'
                f'<line x1="{rx:.1f}" y1="{ry:.1f}" x2="{rx + bar_w:.1f}" y2="{ry:.1f}" '
                f'stroke="{COLOR_RAIN}" stroke-width="1.0" vector-effect="non-scaling-stroke"/>'
            )
        # One total label per rainy spell, centered over its peak hour
        runs, cur = [], []
        for item in wet:
            if cur and (item[0] - cur[-1][0] > 3900 or item[2] != cur[-1][2]):
                runs.append(cur)
                cur = []
            cur.append(item)
        runs.append(cur)
        for run in runs:
            peak = max(run, key=lambda r: r[1])
            x = pct(x_of(peak[0]), W)
            if rain_labels and abs(x - rain_labels[-1]["x"]) < 3.5:
                continue
            total = sum(mm for _, mm, _ in run)
            top = max(peak[1] / scale * RAIN_MAX, 3.0)
            rain_labels.append({
                "x": x,
                "bottom": pct(top, H),
                "label": rain_fmt(total) if rain_fmt else f"{total:.1f}",
            })

    # ---- Temperature curves + vertical "Now" divider
    stroke = 'stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"'
    if past_path:
        parts.append(
            f'<path d="{past_path}" fill="none" stroke="{COLOR_PAST}" stroke-width="1.6" {stroke}/>'
        )
    if future_path:
        parts.append(
            f'<path d="{future_path}" fill="none" stroke="{COLOR_FUTURE}" stroke-width="1.5" '
            f'stroke-dasharray="5,3.5" {stroke}/>'
        )
    if 0 < now_pct < 100:
        nx = x_of(now_ts)
        parts.append(
            f'<line x1="{nx:.1f}" y1="0" x2="{nx:.1f}" y2="{H}" stroke="#000" stroke-width="1.0" '
            f'stroke-dasharray="4,3" vector-effect="non-scaling-stroke"/>'
        )

    svg = (
        f'<svg class="fg-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="none" '
        f'xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>'
    )

    # ---- Temperature markers: Now, Max, Min, then intermediate steps (de-duplicated)
    def mark(kind, ts, v, pos=None, clamp=True):
        y = y_of(v)
        if pos is None:
            yp, yn = _interp(allpts, ts - 3600), _interp(allpts, ts + 3600)
            pos = _label_position(
                y_of(yp) if yp is not None else None,
                y,
                y_of(yn) if yn is not None else None,
            )
        x_raw = pct(x_of(ts), W)
        x = round(min(max(x_raw, 2.5), 97.5), 2) if clamp else x_raw
        return {
            "kind": kind,
            "x": x,
            "y": pct(y, H),
            "label": _fmt_temp(v),
            "pos": pos,
            "fut": ts > now_ts,
        }

    marks = []
    now_val = _interp(allpts, now_ts)
    if now_val is not None:
        if now_pct < 10:
            now_pos = "upright"
        elif now_pct > 90:
            now_pos = "upleft"
        else:
            yp, yn = _interp(allpts, now_ts - 3600), _interp(allpts, now_ts + 3600)
            now_pos = "upleft" if (yp is None or yn is None or yn >= yp) else "upright"
        marks.append(mark("now", now_ts, now_val, now_pos, clamp=False))

    i_max, i_min = temps.index(tmax), temps.index(tmin)
    for kind, i in (("max", i_max), ("min", i_min)):
        ts = allpts[i][0]
        x_pct = pct(x_of(ts), W)
        if any(abs(x_pct - m["x"]) < 5.5 for m in marks):
            continue
        pos = "down" if kind == "max" else "up"
        marks.append(mark(kind, ts, allpts[i][1], pos))

    # ---- Clock labels (aligned with icon_step) + hourly dots on unlabeled hours
    hour_step = 3 if not show_icons else (4 if icon_step == 2 else (6 if icon_step >= 12 else icon_step))
    mark_step = 2 if total_hours <= 12 else (3 if total_hours <= 24 else 6)
    now_pill_x = round(min(max(now_pct, 3.0), 97.0), 2)
    hours, icons = [], []
    label_xs = []
    first_hour = (start // 3600 + 1) * 3600
    for ts in range(int(first_hour), int(end), 3600):
        local = datetime.fromtimestamp(ts, tz)
        x = pct(x_of(ts), W)
        if local.hour % mark_step == 0 and all(abs(x - m["x"]) > 8.5 for m in marks):
            v = _interp(allpts, ts)
            if v is not None:
                marks.append(mark("step", ts, v))
        if local.hour % hour_step == 0 and 2.5 <= x <= 97.5 and abs(x - now_pill_x) > 5.4:
            is_minor = (hour_step < 6) and (local.hour % (hour_step * 2) != 0)
            label_xs.append(x)
            if local.hour == 0 and days_abbr:
                hours.append({"x": x, "label": days_abbr[local.weekday()], "day": True,
                              "minor": False, "near": abs(x - now_pill_x) < 9.5})
            else:
                text = local.strftime(hour_fmt)
                hours.append({
                    "x": x,
                    "label": text.lstrip("0") if "%I" in hour_fmt else text,
                    "day": False,
                    "minor": is_minor,
                    "near": abs(x - now_pill_x) < 9.5,
                })
    # Hourly dots for unlabeled hours: show every 1h when spacing allows (>3.1%, <=32h),
    # otherwise only exact-hour midpoints (e.g. +2h between 4h labels, +3h between 6h labels)
    show_all_hourly = (100.0 / total_hours) > 3.1
    for ts in range(int(first_hour), int(end), 3600):
        local_h = datetime.fromtimestamp(ts, tz).hour
        if local_h % hour_step == 0:
            continue
        is_mid = (hour_step % 2 == 0) and (local_h % (hour_step // 2) == 0)
        if not show_all_hourly and not is_mid:
            continue
        dx = pct(x_of(ts), W)
        if not (2.0 <= dx <= 98.0) or abs(dx - now_pill_x) <= 3.6:
            continue
        if any(abs(dx - lx) <= 3.0 for lx in label_xs):
            continue
        hours.append({"x": dx, "label": "", "day": False, "dot": True, "mid": is_mid,
                      "minor": True, "near": abs(dx - now_pill_x) < 9.5})
    hours.append({"x": now_pill_x, "label": now_label, "day": True, "now": True, "minor": False})

    # ---- Weather icons (every `icon_step` hours) from Open-Meteo hourly data
    if show_icons:
        for e in hourly or []:
            ts = e["ts"]
            if not (start < ts < end) or e.get("code") is None:
                continue
            local_h = datetime.fromtimestamp(ts, tz).hour
            ix = pct(x_of(ts), W)
            if local_h % icon_step == 0 and 1.2 <= ix <= 98.8:
                icons.append({
                    "x": ix,
                    "icon": weather_icon_name(e["code"], is_day=e.get("is_day", True)),
                    "minor": (icon_step < 6) and (local_h % (icon_step * 2) != 0),
                })

    return {
        "svg": svg,
        "marks": marks,
        "hours": hours,
        "icons": icons,
        "rain_labels": rain_labels,
        "zero_y": pct(y_zero, H) if crosses_zero else None,
        "zero_label": _fmt_temp(zero) if crosses_zero else None,
        "now_x": now_pct,
        "has_past": len(past) >= 2,
        "has_future": len(future) >= 2,
    }

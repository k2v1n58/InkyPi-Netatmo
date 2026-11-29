"""Pure utility functions (formatting, units, moon, dew point, Open-Meteo).

No dependencies on InkyPi here: this module is isolated and unit-testable.
"""

import logging
import math
from datetime import datetime, timedelta, timezone

import requests

from .icons import weather_icon_name
from .moon import moon_illumination

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

TREND_SYMBOLS = {"up": "↑", "down": "↓", "stable": "→"}

# Display units. Netatmo API always returns metric values;
# unit conversion is handled here.
UNIT_LABELS = {
    "metric": {"temp": "°C", "wind": "km/h", "pressure": "hPa", "rain": "mm"},
    "imperial": {"temp": "°F", "wind": "mph", "pressure": "inHg", "rain": "in"},
}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def is_enabled(settings, key, default=False):
    """Interprets a form checkbox ('true'/'false', bool, missing)."""
    val = settings.get(key)
    if val is None:
        return default
    return str(val).strip().lower() in ("true", "1", "yes", "on")


def setting_str(settings, key):
    """String value of a setting, never None."""
    val = settings.get(key)
    return str(val).strip() if val is not None else ""


def parse_coordinates(lat, lon):
    """Returns (lat, lon) as floats or None if invalid / out of bounds."""
    try:
        lat_f = float(str(lat).strip().replace(",", "."))
        lon_f = float(str(lon).strip().replace(",", "."))
    except (ValueError, TypeError):
        return None
    if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
        return None
    return lat_f, lon_f


def station_coordinates(device):
    """Coordinates (lat, lon) of the Netatmo station, or None.

    The API returns `place.location` in GeoJSON format: [longitude, latitude].
    """
    location = ((device or {}).get("place") or {}).get("location")
    if isinstance(location, (list, tuple)) and len(location) >= 2:
        return parse_coordinates(location[1], location[0])
    return None


# ---------------------------------------------------------------------------
# Formatting, conversions, and semantic status helpers
# ---------------------------------------------------------------------------

def to_float(val):
    """float(val) or None."""
    if val is None:
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def fmt_float(val, precision=1, fallback="--"):
    f = to_float(val)
    return fallback if f is None else f"{f:.{precision}f}"


def fmt_int(val, fallback="--"):
    f = to_float(val)
    return fallback if f is None else str(int(round(f)))


def resolve_units(setting, device=None):
    """'metric' or 'imperial'. 'auto' follows Netatmo account preferences."""
    if setting in ("metric", "imperial"):
        return setting
    admin = (device or {}).get("administrative") or {}
    return "imperial" if admin.get("unit") == 1 else "metric"


def conv_temp(celsius, units):
    c = to_float(celsius)
    if c is None:
        return None
    return c * 9 / 5 + 32 if units == "imperial" else c


def conv_wind(kmh, units):
    v = to_float(kmh)
    if v is None:
        return None
    return v * 0.621371 if units == "imperial" else v


def conv_pressure(hpa, units):
    v = to_float(hpa)
    if v is None:
        return None
    return v * 0.02953 if units == "imperial" else v


def conv_rain(mm, units):
    v = to_float(mm)
    if v is None:
        return None
    return v / 25.4 if units == "imperial" else v


def fmt_pressure(hpa, units):
    v = conv_pressure(hpa, units)
    if v is None:
        return "--"
    return f"{v:.2f}" if units == "imperial" else str(int(round(v)))


def fmt_rain(mm, units):
    v = conv_rain(mm, units)
    if v is None:
        return "--"
    return f"{v:.2f}" if units == "imperial" else f"{v:.1f}"


def co2_status(co2):
    """good / fair / poor / unknown depending on CO2 ppm level."""
    c = to_float(co2)
    if c is None:
        return "unknown"
    if c < 800:
        return "good"
    if c <= 1100:
        return "fair"
    return "poor"


def aqi_status(aqi):
    """good / fair / moderate / poor / unknown for European AQI."""
    v = to_float(aqi)
    if v is None:
        return "unknown"
    if v < 40:
        return "good"
    if v < 60:
        return "fair"
    if v < 80:
        return "moderate"
    return "poor"


def uv_status(uv):
    """good / fair / moderate / poor / unknown for UV index."""
    v = to_float(uv)
    if v is None:
        return "unknown"
    if v < 3:
        return "good"
    if v < 6:
        return "fair"
    if v < 8:
        return "moderate"
    return "poor"


def calculate_dew_point(temp_c, humidity):
    """Dew point in °C (Magnus-Tetens formula), None if calculation fails."""
    t = to_float(temp_c)
    rh = to_float(humidity)
    if t is None or rh is None or rh <= 0 or rh > 100:
        return None
    a, b = 17.27, 237.7
    alpha = (a * t) / (b + t) + math.log(rh / 100.0)
    return round((b * alpha) / (a - alpha), 1)


def feels_like(temp_c, humidity=None, wind_kmh=None):
    """Apparent temperature in °C (wind chill or heat index).

    - Cold and windy (T <= 10 °C, wind > 4.8 km/h): wind chill formula
      used by Environment Canada and NOAA.
    - Hot and humid (T >= 27 °C, RH >= 40%): Rothfusz heat index (NOAA).
    - Otherwise: measured temperature.
    """
    t = to_float(temp_c)
    if t is None:
        return None
    v = to_float(wind_kmh)
    rh = to_float(humidity)
    if v is not None and t <= 10 and v > 4.8:
        p = v ** 0.16
        return 13.12 + 0.6215 * t - 11.37 * p + 0.3965 * t * p
    if rh is not None and t >= 27 and rh >= 40:
        f = t * 9 / 5 + 32
        hi = (-42.379 + 2.04901523 * f + 10.14333127 * rh - 0.22475541 * f * rh
              - 0.00683783 * f * f - 0.05481717 * rh * rh + 0.00122874 * f * f * rh
              + 0.00085282 * f * rh * rh - 0.00000199 * f * f * rh * rh)
        return (hi - 32) * 5 / 9
    return t


def get_cardinal(degrees, cardinals):
    """Angle in degrees -> cardinal wind direction (16 points)."""
    deg = to_float(degrees)
    if deg is None or deg < 0 or not cardinals or len(cardinals) < 16:  # -1 = calm wind
        return ""
    return cardinals[int((deg % 360 + 11.25) / 22.5) % 16]


# ---------------------------------------------------------------------------
# Moon
# ---------------------------------------------------------------------------

SYNODIC_MONTH = 29.53058770576


def get_moon_phase(dt=None, moon_phases=None):
    """Lunar phase: name, illumination (%), and age in days."""
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    illum, elongation, _ = moon_illumination(dt)
    age = elongation / 360.0 * SYNODIC_MONTH

    name = "Moon"
    for item in moon_phases or []:
        name = item.get("name", name)
        if age <= item.get("threshold", 0):
            break
    return {"name": name, "illumination": int(round(illum * 100)), "age": age}


# ---------------------------------------------------------------------------
# Open-Meteo
# ---------------------------------------------------------------------------

def fetch_open_meteo(lat, lon, units="metric", timeout=10):
    """Queries Open-Meteo for current weather (fallback when Netatmo modules are
    absent/disabled), daily forecast, sunrise/sunset, visibility, and hourly series
    covering -25h to +26h for the -24h / +24h graph.

    Wind speeds remain in km/h, precipitation in mm, and pressure in hPa so they
    match Netatmo's native metric base units; temperatures follow `units`.
    Returns raw JSON or None on failure.
    """
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": ("temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "surface_pressure,weather_code,is_day,"
                    "wind_speed_10m,wind_gusts_10m,wind_direction_10m,precipitation"),
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        "hourly": "temperature_2m,precipitation,weather_code,is_day,visibility",
        "timezone": "auto",
        "forecast_days": 5,
        "past_hours": 25,
        "forecast_hours": 26,
    }
    if units == "imperial":
        params["temperature_unit"] = "fahrenheit"
    try:
        res = requests.get(OPEN_METEO_URL, params=params, timeout=timeout)
        res.raise_for_status()
        return res.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        logger.warning("Open-Meteo unavailable: %s", e)
        return None


def parse_forecast(data, days_abbr, weather_codes, today_label="Today", bar_days=4):
    """Transforms Open-Meteo JSON into forecast day structures.

    Temperatures remain in the units requested from the API.
    Includes relative temperature range bars `(left_pct, right_pct)` across
    the upcoming `bar_days` forecast days.
    Returns (days_list, current_icon_or_None).
    """
    daily = (data or {}).get("daily") or {}
    times = daily.get("time") or []
    codes = daily.get("weather_code") or []
    maxs = daily.get("temperature_2m_max") or []
    mins = daily.get("temperature_2m_min") or []
    probs = daily.get("precipitation_probability_max") or []

    def at(seq, i):
        return seq[i] if i < len(seq) else None

    days = []
    for i, date_str in enumerate(times):
        if i == 0:
            label = today_label
        else:
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                abbr = days_abbr[dt.weekday()] if days_abbr and dt.weekday() < len(days_abbr) else ""
                label = abbr or date_str
            except ValueError:
                label = date_str
        code = at(codes, i)
        code_str = str(int(code)) if to_float(code) is not None else "0"
        prob = to_float(at(probs, i))
        lo_raw = to_float(at(mins, i))
        hi_raw = to_float(at(maxs, i))
        days.append({
            "date_label": label,
            "weather": weather_codes.get(code_str, ""),
            "icon": weather_icon_name(code_str),
            "temp_min_raw": lo_raw,
            "temp_max_raw": hi_raw,
            "temp_min": fmt_int(lo_raw),
            "temp_max": fmt_int(hi_raw),
            "rain_prob": int(round(prob)) if prob is not None else None,
            "bar": (0, 100),
        })

    # Compute relative temperature range bars over the displayed upcoming forecast days
    upcoming = days[1:1 + bar_days] if len(days) > 1 else days
    span = [d for d in upcoming if d["temp_min_raw"] is not None and d["temp_max_raw"] is not None]
    if span:
        lo_all = min(d["temp_min_raw"] for d in span)
        hi_all = max(d["temp_max_raw"] for d in span)
        rng = max(hi_all - lo_all, 1.0)
        for d in days:
            if d["temp_min_raw"] is not None and d["temp_max_raw"] is not None:
                d["bar"] = (
                    max(0, min(100, round((d["temp_min_raw"] - lo_all) / rng * 100))),
                    max(0, min(100, round((d["temp_max_raw"] - lo_all) / rng * 100))),
                )

    current = (data or {}).get("current") or {}
    code = current.get("weather_code")
    current_icon = None
    if to_float(code) is not None:
        current_icon = weather_icon_name(code, is_day=bool(current.get("is_day", 1)))
    return days, current_icon


def _zone(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name) if name else None
    except Exception:  # Unknown timezone or tzdata missing
        return None


def _local_to_utc_ts(local, zone, offset):
    """Naive local datetime -> UTC timestamp, taking DST into account."""
    if zone is not None:
        return int(local.replace(tzinfo=zone).timestamp())
    return int((local.replace(tzinfo=timezone.utc) - timedelta(seconds=offset)).timestamp())


def upcoming_hourly(data, hours=24):
    """Hourly forecast starting from current hour (not midnight).

    Returns (list of (timestamp_utc, temp), list of (timestamp_utc, mm)).
    """
    hourly = (data or {}).get("hourly") or {}
    times = hourly.get("time") or []
    temps = hourly.get("temperature_2m") or []
    precs = hourly.get("precipitation") or []
    offset = int((data or {}).get("utc_offset_seconds") or 0)

    now_local = datetime.now(timezone.utc) + timedelta(seconds=offset)
    start = now_local.strftime("%Y-%m-%dT%H:00")

    first = next((i for i, t in enumerate(times) if t >= start), None)
    if first is None:
        return [], []
    zone = _zone((data or {}).get("timezone"))

    temp_pts, precip = [], []
    for i in range(first, min(first + hours, len(times))):
        try:
            local = datetime.strptime(times[i], "%Y-%m-%dT%H:%M")
        except ValueError:
            continue
        ts = _local_to_utc_ts(local, zone, offset)
        t = to_float(temps[i]) if i < len(temps) else None
        if t is not None:
            temp_pts.append((ts, t))
        p = to_float(precs[i]) if i < len(precs) else None
        if p is not None:
            precip.append((ts, p))
    return temp_pts, precip


def fetch_air_quality(lat, lon, timeout=10):
    """UV index and European AQI (hourly). {} if unavailable: never blocking."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "timezone": "auto",
        "forecast_days": 1,
        "hourly": "european_aqi,uv_index",
    }
    try:
        res = requests.get(AIR_QUALITY_URL, params=params, timeout=timeout)
        res.raise_for_status()
        return res.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        logger.warning("Open-Meteo air quality unavailable: %s", e)
        return {}


def current_hour_value(data, key):
    """Hourly value of `key` for the location's current hour, or None."""
    hourly = (data or {}).get("hourly") or {}
    offset = int((data or {}).get("utc_offset_seconds") or 0)
    target = (datetime.now(timezone.utc) + timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:00")
    times, values = hourly.get("time") or [], hourly.get(key) or []
    for i, t in enumerate(times):
        if t == target and i < len(values):
            return to_float(values[i])
    return None


def hourly_series(data):
    """All hourly Open-Meteo entries with UTC timestamps (DST-aware).

    Returns a list of dicts: ts, temp, precip (mm), code, is_day.
    """
    hourly = (data or {}).get("hourly") or {}
    times = hourly.get("time") or []
    offset = int((data or {}).get("utc_offset_seconds") or 0)
    zone = _zone((data or {}).get("timezone"))

    def at(key, i):
        seq = hourly.get(key) or []
        return seq[i] if i < len(seq) else None

    out = []
    for i, t in enumerate(times):
        try:
            local = datetime.strptime(t, "%Y-%m-%dT%H:%M")
        except (TypeError, ValueError):
            continue
        code = at("weather_code", i)
        out.append({
            "ts": _local_to_utc_ts(local, zone, offset),
            "temp": to_float(at("temperature_2m", i)),
            "precip": to_float(at("precipitation", i)),
            "code": int(code) if to_float(code) is not None else None,
            "is_day": bool(at("is_day", i)) if at("is_day", i) is not None else None,
        })
    return out


def daily_clock(data, key, time_fmt):
    """Today's sunrise / sunset ("2026-11-21T08:08") formatted, or None."""
    vals = ((data or {}).get("daily") or {}).get(key) or []
    try:
        text = datetime.strptime(vals[0], "%Y-%m-%dT%H:%M").strftime(time_fmt)
    except (IndexError, TypeError, ValueError):
        return None
    return text.lstrip("0") if "%I" in time_fmt else text


def visibility_km(data):
    """Current visibility in km (Open-Meteo returns ft when imperial is requested)."""
    vis = current_hour_value(data, "visibility")
    if vis is None:
        return None
    unit = (((data or {}).get("hourly_units") or {}).get("visibility") or "m").lower()
    return vis * 0.0003048 if unit in ("ft", "feet") else vis / 1000.0


def merge_current_reading(history, now_ts, current, guard=1800):
    """Bridges hourly history with live instantaneous reading placed at 'Now'.

    `getmeasure` (1hour scale) returns hourly averages: the latest is 0 to 60 min old
    and differs from the real-time temperature shown on cards. We strip averages
    from the last `guard` seconds and append the live module value at the current
    timestamp, ensuring the chart point aligns with the card reading right at 'Now'.
    """
    merged = [(ts, v) for ts, v in history if v is not None and ts <= now_ts - guard]
    if current is not None:
        merged.append((now_ts, current))
    return merged

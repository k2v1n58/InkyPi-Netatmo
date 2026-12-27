"""InkyPi plugin: Netatmo weather station + Open-Meteo forecast."""

import logging
import os
import time
from datetime import datetime, timedelta, timezone

import pytz

from plugins.base_plugin.base_plugin import (
    BASE_PLUGIN_RENDER_DIR,
    STATIC_DIR,
    BasePlugin,
)
from utils.app_utils import get_fonts
from utils.image_utils import take_screenshot_html

from . import helpers as h
from .budget import CallBudget, DataCache
from .graph import build_graph
from .i18n import LANGUAGES, load_translations
from .icons import moon_icon_name
from .netatmo_api import NetatmoBudgetError, NetatmoClient, NetatmoError

logger = logging.getLogger(__name__)

# --- Netatmo API calls: maximum 20 per rolling hour (including token refresh).
# Netatmo's account-wide rate limit moves to 100 calls/user/hour on March 1st, 2027.
# Target schedule: station every 10 min (~6/h, matching Netatmo's upload cadence),
# rain history every 1 h, temperature history every 2 h, token every 3 h (~8 calls/h
# steady-state), leaving plenty of headroom for other integrations on the same account.
MAX_CALLS_PER_HOUR = 20
STATION_INTERVAL = 10 * 60        # matches Netatmo's ~10 min sensor upload interval
TEMP_HISTORY_INTERVAL = 2 * 3600  # in-between, history is supplemented by live station readings
RAIN_HISTORY_INTERVAL = 1 * 3600
STALE_BANNER_AGE = 30 * 60        # "offline" banner shown beyond this age
STALE_MAX_AGE = 3 * 3600          # beyond this, no more cached data: raise error
FORECAST_DAYS = 4                 # Upcoming forecast days shown beside indoor sensors

TREND = h.TREND_SYMBOLS


class Netatmo(BasePlugin):
    """Displays Netatmo weather station readings, -24h/+24h graph, 4-day forecast, and indoor sensors."""

    def __init__(self, config, **dependencies):
        super().__init__(config, **dependencies)
        plugin_dir = self.get_plugin_dir()
        self._budget = CallBudget(os.path.join(plugin_dir, "call_budget.json"), max_calls=MAX_CALLS_PER_HOUR)
        self._cache = DataCache(os.path.join(plugin_dir, "data_cache.json"))
        self._client = NetatmoClient(
            os.path.join(plugin_dir, "token_cache.json"),
            env_path_finder=self._find_env_path,
            budget=self._budget,
        )

    # ------------------------------------------------------------ InkyPi API

    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params["api_key"] = {
            "required": True,
            "service": "Netatmo",
            "expected_key": "NETATMO_CLIENT_ID, NETATMO_CLIENT_SECRET, NETATMO_REFRESH_TOKEN",
        }
        template_params["languages"] = LANGUAGES
        return template_params

    def _find_env_path(self, device_config):
        base_dir = getattr(device_config, "BASE_DIR", None)
        candidates = []
        if base_dir:
            candidates.append(os.path.join(base_dir, "..", ".env"))
        candidates.append(os.path.join(self.get_plugin_dir(), "..", "..", "..", ".env"))
        for path in candidates:
            path = os.path.abspath(path)
            if os.path.isfile(path):
                return path
        return None

    def render_image(self, dimensions, html_file, css_file=None, template_params=None):
        """Like BasePlugin.render_image, but independent of encoding.

        InkyPi's base template lacks a <meta charset>: depending on browser and
        OS, non-ASCII characters (accented letters, °, ₂...) can render incorrectly. All
        non-ASCII characters are therefore converted to HTML entities.
        """
        params = dict(template_params or {})
        css_files = [os.path.join(BASE_PLUGIN_RENDER_DIR, "plugin.css")]
        if css_file:
            css_files.append(os.path.join(self.render_dir, css_file))
        params.update(
            style_sheets=css_files,
            width=dimensions[0],
            height=dimensions[1],
            font_faces=get_fonts(),
            static_dir=STATIC_DIR,
        )
        html = self.env.get_template(html_file).render(params)
        image = take_screenshot_html(html.encode("ascii", "xmlcharrefreplace").decode("ascii"), dimensions)
        if image is None:
            raise RuntimeError("Failed to render the Netatmo display (screenshot failed, see logs).")
        return image

    # ------------------------------------------------------------- Data fetching

    def _fetch_station(self, device_config, station_name):
        """Station data: at most one request every 10 minutes.

        Returns (device, is_stale). Between two requests, or if Netatmo is
        unreachable / call budget reached, the last cached response is reused;
        it is only marked 'offline' after 30 minutes.
        """
        key = f"station:{station_name.strip().lower()}"
        age = self._cache.age(key)
        if age is not None and age < STATION_INTERVAL:
            return self._cache.get(key)["value"], False
        try:
            device = self._client.get_station(device_config, station_name)
            self._cache.put(key, device)
            self._record_live_temperature(device)
            return device, False
        except NetatmoError as e:
            if age is not None and age < STALE_MAX_AGE:
                level = logging.INFO if isinstance(e, NetatmoBudgetError) else logging.WARNING
                logger.log(level, "Netatmo: using cached data (%s)", e)
                return self._cache.get(key)["value"], age > STALE_BANNER_AGE
            raise

    def _next_station_due(self):
        """Timestamp of the next planned station refresh."""
        entries = [e for k, e in ((k, self._cache.get(k)) for k in self._cache.keys()) if k.startswith("station:") and e]
        last = max((float(e["ts"]) for e in entries), default=time.time())
        return max(last + STATION_INTERVAL, time.time())

    def _record_live_temperature(self, device):
        """Appends the outdoor temperature reading to the local 24h history."""
        module = self._first_module(device.get("modules") or [], "NAModule1")
        dash = (module or {}).get("dashboard_data") or {}
        ts, temp = dash.get("time_utc"), h.to_float(dash.get("Temperature"))
        if ts is None or temp is None:
            return
        entry = self._cache.get("live_temp")
        points = [p for p in (entry["value"] if entry else []) if p[0] > time.time() - 26 * 3600 and p[0] != ts]
        self._cache.put("live_temp", points + [[int(ts), temp]])

    def _history(self, key, interval, fetch):
        """Cached history, refreshed at most every `interval` seconds.

        The station has priority: history is only requested if, after this
        call, at least one slot remains available at the station's next
        scheduled refresh time. Otherwise it waits; hard cap is guaranteed by CallBudget.
        """
        age = self._cache.age(key)
        if (age is None or age >= interval) and self._budget.remaining() >= 1 \
                and self._budget.remaining_at(self._next_station_due(), extra=1) >= 1:
            points = fetch()
            if points is not None:
                self._cache.put(key, points)
        entry = self._cache.get(key)
        return [tuple(p) for p in entry["value"]] if entry else []

    def _temperature_history(self, device_config, device, module):
        """24h history: Netatmo records (refreshed every 2h) + live local readings."""
        fetched = self._history(
            f"temp_hist:{module.get('_id')}", TEMP_HISTORY_INTERVAL,
            lambda: self._client.get_temperature_history(device_config, device.get("_id"), module.get("_id")))
        live = self._cache.get("live_temp")
        merged = {int(ts): v for ts, v in fetched}
        for ts, v in (live["value"] if live else []):
            # A local reading does not replace an hourly Netatmo average
            if all(abs(ts - other) > 1800 for other in merged):
                merged[int(ts)] = v
        cutoff = time.time() - 26 * 3600
        return sorted((ts, v) for ts, v in merged.items() if ts >= cutoff)

    def _rain_history(self, device_config, device, module):
        cutoff = time.time() - 26 * 3600
        points = self._history(
            f"rain_hist:{module.get('_id')}", RAIN_HISTORY_INTERVAL,
            lambda: self._client.get_rain_history(device_config, device.get("_id"), module.get("_id")))
        return [(ts, mm) for ts, mm in points if ts >= cutoff]

    @staticmethod
    def _first_module(modules, module_type):
        return next((m for m in modules if m.get("type") == module_type), None)

    @staticmethod
    def _name(settings, key, module, fallback):
        return h.setting_str(settings, key) or (module or {}).get("module_name") or fallback

    # --------------------------------------------------------------- Rendering

    def generate_image(self, settings, device_config):
        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        lang = settings.get("language")
        lang = lang if lang in LANGUAGES else "en"
        tr = load_translations(lang)
        t = tr.get("labels", {})

        flag = lambda key, default=True: h.is_enabled(settings, key, default)  # noqa: E731
        use_netatmo_outdoor = flag("show_outdoor")
        use_netatmo_wind = flag("show_wind")
        use_netatmo_rain = flag("show_rain")
        show_moon, show_forecast, show_graph = flag("show_moon"), flag("show_forecast"), flag("show_graph")

        # Coordinates: manual input takes precedence, otherwise use Netatmo station coordinates.
        manual_coords = h.parse_coordinates(settings.get("latitude"), settings.get("longitude"))
        if (h.setting_str(settings, "latitude") or h.setting_str(settings, "longitude")) and not manual_coords:
            raise RuntimeError("Latitude and longitude must be valid numbers (lat -90..90, lon -180..180).")

        try:
            tz = pytz.timezone(device_config.get_config("timezone", default="UTC"))
        except pytz.UnknownTimeZoneError:
            tz = pytz.utc
        now = datetime.now(tz)
        now_ts = int(time.time())
        time_fmt = "%H:%M" if device_config.get_config("time_format", default="24h") == "24h" else "%I:%M %p"

        # ---- Netatmo station
        try:
            device, stale = self._fetch_station(device_config, h.setting_str(settings, "station_name"))
        except NetatmoError as e:
            raise RuntimeError(str(e)) from e
        modules = device.get("modules") or []
        coords = manual_coords or h.station_coordinates(device)
        units = h.resolve_units(h.setting_str(settings, "units") or "auto", device)
        ulabels = h.UNIT_LABELS[units]
        main_dash = device.get("dashboard_data") or {}

        # ---- Open-Meteo (forecast, sunrise/sunset, hourly series, and current fallbacks)
        forecast, current_icon = [], None
        future_pts, future_precip, hourly = [], [], []
        om, om_cur = None, {}
        if coords:
            om = h.fetch_open_meteo(coords[0], coords[1], units)
            if om:
                om_cur = om.get("current") or {}
                forecast, current_icon = h.parse_forecast(
                    om, tr.get("days_abbr", []), tr.get("weather_codes", {}),
                    t.get("today", "Today"))
                future_pts, future_precip = h.upcoming_hourly(om, hours=26)
                hourly = h.hourly_series(om)

        outdoor_module = self._first_module(modules, "NAModule1")
        wind_module = self._first_module(modules, "NAModule2")
        rain_module = self._first_module(modules, "NAModule3")
        outdoor_dash = (outdoor_module or {}).get("dashboard_data") or {}
        wind_dash = (wind_module or {}).get("dashboard_data") or {}
        rain_dash = (rain_module or {}).get("dashboard_data") or {}

        # ---- Wind: Netatmo wind gauge if enabled & reporting, else Open-Meteo current wind
        wind_kmh = None
        wind = None
        if use_netatmo_wind and wind_dash.get("WindStrength") is not None:
            wind_kmh = h.to_float(wind_dash.get("WindStrength"))
            wind = {
                "speed": h.fmt_int(h.conv_wind(wind_kmh, units)),
                "gust": h.fmt_int(h.conv_wind(wind_dash.get("GustStrength"), units)),
                "dir": h.get_cardinal(wind_dash.get("WindAngle"), tr.get("cardinals", [])),
            }
        elif om_cur.get("wind_speed_10m") is not None:
            wind_kmh = h.to_float(om_cur.get("wind_speed_10m"))
            wind = {
                "speed": h.fmt_int(h.conv_wind(wind_kmh, units)),
                "gust": h.fmt_int(h.conv_wind(om_cur.get("wind_gusts_10m"), units)),
                "dir": h.get_cardinal(om_cur.get("wind_direction_10m"), tr.get("cardinals", [])),
            }

        # ---- Outdoor: Netatmo outdoor module if enabled & reporting, else Open-Meteo current
        outdoor = None
        if use_netatmo_outdoor and outdoor_dash.get("Temperature") is not None:
            temp, hum = outdoor_dash.get("Temperature"), outdoor_dash.get("Humidity")
            dew = h.calculate_dew_point(temp, hum)
            # Use Netatmo wind if available, otherwise Open-Meteo wind speed for accurate wind chill
            effective_wind = wind_kmh if wind_kmh is not None else h.to_float(om_cur.get("wind_speed_10m"))
            outdoor = {
                "temp": h.fmt_float(h.conv_temp(temp, units)),
                "trend": TREND.get(outdoor_dash.get("temp_trend"), ""),
                "trend_dir": outdoor_dash.get("temp_trend") or "stable",
                "min": h.fmt_float(h.conv_temp(outdoor_dash.get("min_temp"), units)),
                "max": h.fmt_float(h.conv_temp(outdoor_dash.get("max_temp"), units)),
                "humidity": h.fmt_int(hum),
                "dew_point": h.fmt_float(h.conv_temp(dew, units)),
                "icon": current_icon or (forecast[0]["icon"] if forecast else None),
                "feels_like": h.fmt_float(h.conv_temp(h.feels_like(temp, hum, effective_wind), units)),
                "condition": forecast[0]["weather"] if forecast else "",
            }
        elif om_cur.get("temperature_2m") is not None:
            om_temp = h.to_float(om_cur.get("temperature_2m"))  # already in display units
            om_hum = h.to_float(om_cur.get("relative_humidity_2m"))
            temp_c = (om_temp - 32) * 5 / 9 if (units == "imperial" and om_temp is not None) else om_temp
            dew_c = h.calculate_dew_point(temp_c, om_hum)
            today_fc = forecast[0] if forecast else {}
            outdoor = {
                "temp": h.fmt_float(om_temp),
                "trend": "",
                "trend_dir": "stable",
                "min": h.fmt_float(today_fc.get("temp_min_raw")) if today_fc else "--",
                "max": h.fmt_float(today_fc.get("temp_max_raw")) if today_fc else "--",
                "humidity": h.fmt_int(om_hum),
                "dew_point": h.fmt_float(h.conv_temp(dew_c, units)),
                "icon": current_icon or today_fc.get("icon"),
                "feels_like": h.fmt_float(om_cur.get("apparent_temperature", om_temp)),
                "condition": today_fc.get("weather", ""),
            }

        # ---- Pressure: Netatmo main station if enabled & reporting, else Open-Meteo surface pressure
        pressure = None
        if flag("show_main_indoor") and main_dash.get("Pressure") is not None:
            pressure = {
                "value": h.fmt_pressure(main_dash.get("Pressure"), units),
                "trend": TREND.get(main_dash.get("pressure_trend"), ""),
                "trend_dir": main_dash.get("pressure_trend") or "stable",
            }
        elif om_cur.get("surface_pressure") is not None:
            pressure = {
                "value": h.fmt_pressure(om_cur.get("surface_pressure"), units),
                "trend": "",
                "trend_dir": "stable",
            }

        # ---- Rain: Netatmo rain gauge if enabled & reporting, else Open-Meteo precipitation
        rain = None
        if use_netatmo_rain and rain_dash:
            rain_1h = rain_dash.get("sum_rain_1")
            if rain_1h is None:
                rain_1h = rain_dash.get("Rain")
            rain = {
                "rain_1h": h.fmt_rain(rain_1h, units),
                "rain_24h": h.fmt_rain(rain_dash.get("sum_rain_24"), units),
            }
        elif om:
            past_24h_mm = sum(e["precip"] for e in hourly if e["precip"] and now_ts - 86400 <= e["ts"] <= now_ts)
            cur_mm = h.to_float(om_cur.get("precipitation")) or 0.0
            rain = {
                "rain_1h": h.fmt_rain(cur_mm, units),
                "rain_24h": h.fmt_rain(past_24h_mm, units),
            }

        # ---- Metric tiles (4x2 balanced grid: Sunrise, Sunset, Wind, Rain, Humidity, Pressure, UV, Air)
        tiles = self._build_tiles(om, outdoor, wind, rain, pressure, coords, units, time_fmt, tr, t)

        # ---- Graph (configurable -past_hours Netatmo/fallback to +future_hours Open-Meteo)
        graph = None
        if show_graph:
            def _clamp_hours(key, default=24):
                raw = settings.get(key)
                if raw is None or str(raw).strip() == "":
                    return default
                try:
                    return max(0, min(int(raw), 24))
                except (TypeError, ValueError):
                    return default

            past_hours = _clamp_hours("graphPastHours", 24)
            future_hours = _clamp_hours("graphFutureHours", 24)

            past = []
            if use_netatmo_outdoor and outdoor_dash.get("Temperature") is not None:
                raw = self._temperature_history(device_config, device, outdoor_module) if past_hours > 0 else []
                past = h.merge_current_reading(
                    [(ts, h.conv_temp(v, units)) for ts, v in raw],
                    now_ts,
                    h.conv_temp(outdoor_dash.get("Temperature"), units),
                )
            elif hourly:
                past = ([(e["ts"], e["temp"]) for e in hourly if e["temp"] is not None and now_ts - 26 * 3600 <= e["ts"] <= now_ts]
                        if past_hours > 0 else [])
                om_now_t = h.to_float(om_cur.get("temperature_2m"))
                if om_now_t is not None:
                    past = h.merge_current_reading(past, now_ts, om_now_t)

            rain_future = list(future_precip) if future_hours > 0 else []
            if past_hours <= 0:
                rain_past = []
            elif use_netatmo_rain and rain_dash:
                rain_past = self._rain_history(device_config, device, rain_module)
            else:
                rain_past = [(e["ts"], e["precip"]) for e in hourly if e["precip"] and e["ts"] <= now_ts]

            try:
                icon_step = max(int(settings.get("graphIconStep") or 3), 2)
            except (TypeError, ValueError):
                icon_step = 3
            show_icons = flag("displayGraphIcons")
            graph = build_graph(
                past, future_pts, now_ts, now.tzinfo,
                hourly=hourly, rain_past=rain_past, rain_future=rain_future,
                rain_fmt=lambda mm: h.fmt_rain(mm, units),
                hour_fmt="%I %p" if "%I" in time_fmt else "%H:00",
                days_abbr=tr.get("days_abbr"),
                now_label=t.get("now", "Now"),
                past_hours=past_hours,
                future_hours=future_hours,
                icon_step=icon_step,
                show_icons=show_icons,
                zero=32.0 if units == "imperial" else 0.0,
            )

        # ---- 4-day forecast (from tomorrow; today is shown in the hero) + local moon
        days = []
        if show_forecast and forecast:
            daily_times = ((om or {}).get("daily") or {}).get("time") or []
            offset = int((om or {}).get("utc_offset_seconds") or 0)
            lat = coords[0] if coords else None
            for i, d in enumerate(forecast[1:1 + FORECAST_DAYS], start=1):
                moon_info = None
                if show_moon and i < len(daily_times):
                    try:
                        noon = datetime.strptime(daily_times[i], "%Y-%m-%d").replace(hour=12, tzinfo=timezone.utc)
                        phase = h.get_moon_phase(noon - timedelta(seconds=offset))
                        moon_info = {"icon": moon_icon_name(phase["age"], lat), "illumination": phase["illumination"]}
                    except ValueError:
                        pass
                days.append({**d, "moon": moon_info})

        # Header moon fallback when forecast is disabled but moon is enabled
        header_moon = None
        if show_moon and not days:
            phase = h.get_moon_phase(now)
            lat = coords[0] if coords else None
            header_moon = {"icon": moon_icon_name(phase["age"], lat), "illumination": phase["illumination"]}

        # ---- Indoor sensors (Main station + up to 3 extra indoor modules)
        indoor = []
        if flag("show_main_indoor"):
            indoor.append(self._indoor_sensor(
                self._name(settings, "name_main_indoor", device, t.get("indoor", "Indoor")),
                main_dash, units))
        extra = [m for m in modules if m.get("type") == "NAModule4"]
        for i in range(3):
            if flag(f"show_indoor_{i + 1}") and i < len(extra):
                indoor.append(self._indoor_sensor(
                    self._name(settings, f"name_indoor_{i + 1}", extra[i], f"{t.get('indoor', 'Indoor')} {i + 1}"),
                    extra[i].get("dashboard_data") or {}, units))

        abbr = tr.get("days_abbr") or []
        day_name = abbr[now.weekday()] if len(abbr) == 7 else now.strftime("%a")
        date_text = (f"{day_name} {now.month}/{now.day}"
                     if tr.get("language_name") == "English"
                     else f"{day_name} {now.day:02d}/{now.month:02d}")

        template_params = {
            "t": t,
            "units": ulabels,
            "stale": stale,
            "station_name": h.setting_str(settings, "station_name") or device.get("station_name") or t.get("station_fallback", "Netatmo"),
            "date_text": date_text,
            "show_refresh_time": flag("displayRefreshTime"),
            "refresh_clock": now.strftime(time_fmt),
            "header_moon": header_moon,
            "outdoor": outdoor,
            "tiles": tiles,
            "graph": graph,
            "days": days,
            "indoor": indoor,
            "icons_dir": self.get_plugin_dir("icons").replace("\\", "/"),
            "plugin_settings": settings,
        }
        return self.render_image(dimensions, "template.html", "template.css", template_params)

    # --------------------------------------------------------------- Helpers

    @staticmethod
    def _build_tiles(om, outdoor, wind, rain, pressure, coords, units, time_fmt, tr, t):
        """Builds up to 8 balanced metric tiles (4x2 grid):
        Row 1: Sunrise, UV, Humidity, Pressure
        Row 2: Sunset, Air Quality, Rain 24h, Wind
        (Visibility fills in if an optional tile is unavailable.)
        """
        ulabels = h.UNIT_LABELS[units]
        clock_fmt = "%I:%M" if "%I" in time_fmt else "%H:%M"

        sunrise = h.daily_clock(om, "sunrise", clock_fmt)
        sunset = h.daily_clock(om, "sunset", clock_fmt)
        air = h.fetch_air_quality(coords[0], coords[1]) if coords and om else {}
        uv = h.current_hour_value(air, "uv_index")
        aqi = h.current_hour_value(air, "european_aqi")

        t_sunrise = {
            "icon": "sunrise",
            "label": t.get("sunrise", "Sunrise"),
            "value": sunrise,
            "tone": "warm",
        } if sunrise else None

        t_uv = {
            "icon": "uvi",
            "label": t.get("uv", "UV"),
            "value": h.fmt_float(uv, 1),
            "tone": h.uv_status(uv),
            "color_value": True,
        } if uv is not None else None

        t_humidity = {
            "icon": "humidity",
            "label": t.get("humidity", "Humidity"),
            "value": outdoor["humidity"],
            "unit": "%",
            "extra": f"{t.get('dew_short', 'Dew')} {outdoor['dew_point']}°",
            "tone": "cool",
        } if outdoor else None

        t_rain = {
            "icon": "09d",
            "label": f"{t.get('rain', 'Rain')} 24h",
            "value": rain["rain_24h"],
            "unit": ulabels["rain"],
            "extra": f"1h {rain['rain_1h']}",
            "tone": "rain",
        } if rain else None

        t_sunset = {
            "icon": "sunset",
            "label": t.get("sunset", "Sunset"),
            "value": sunset,
            "tone": "warm",
        } if sunset else None

        t_aqi = None
        if aqi is not None:
            scale = tr.get("aqi_scale") or ["Good", "Fair", "Moderate", "Poor", "Very poor", "Extreme"]
            t_aqi = {
                "icon": "aqi",
                "label": t.get("air", "Air"),
                "value": h.fmt_int(aqi),
                "extra": scale[min(int(aqi // 20), len(scale) - 1)],
                "tone": h.aqi_status(aqi),
                "color_value": True,
            }

        t_pressure = {
            "icon": "pressure",
            "label": t.get("pressure", "Pressure"),
            "value": pressure["value"],
            "unit": ulabels["pressure"],
            "trend": pressure["trend"],
            "trend_dir": pressure["trend_dir"],
            "tone": "neutral",
        } if pressure else None

        t_wind = None
        if wind:
            extra = " · ".join(x for x in (wind["dir"], f"{t.get('gust_short', 'gust')} {wind['gust']}") if x)
            t_wind = {
                "icon": "wind",
                "label": t.get("wind", "Wind"),
                "value": wind["speed"],
                "unit": ulabels["wind"],
                "extra": extra,
                "tone": "cool",
            }

        slots = [t_sunrise, t_uv, t_humidity, t_pressure, t_sunset, t_aqi, t_rain, t_wind]

        # Fill first missing slot with visibility if available (keeps column pairing intact)
        if any(s is None for s in slots):
            km = h.visibility_km(om) if om else None
            if km is not None:
                if units == "imperial":
                    vis, vunit, cap = km * 0.621371, "mi", 6.2
                else:
                    vis, vunit, cap = km, "km", 10
                t_vis = {
                    "icon": "visibility",
                    "label": t.get("visibility", "Visibility"),
                    "value": ("≥" if vis >= cap else "") + f"{min(vis, cap):.0f}",
                    "unit": vunit,
                    "tone": "neutral",
                }
                slots[slots.index(None)] = t_vis

        return [s for s in slots if s is not None]

    @staticmethod
    def _indoor_sensor(name, dash, units):
        co2 = dash.get("CO2")
        return {
            "name": name,
            "temp": h.fmt_float(h.conv_temp(dash.get("Temperature"), units)),
            "humidity": h.fmt_int(dash.get("Humidity")),
            "co2": h.fmt_int(co2),
            "co2_status": h.co2_status(co2),
            "trend": TREND.get(dash.get("temp_trend"), ""),
            "trend_dir": dash.get("temp_trend") or "stable",
        }

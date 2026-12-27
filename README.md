# InkyPi-Netatmo

*Netatmo* is a plugin for [InkyPi](https://github.com/fatihak/InkyPi) that displays the live readings of your [Netatmo](https://www.netatmo.com/) weather station alongside a −24h / +24h temperature & rain graph, a 4-day forecast, local moon phases, and all indoor sensors in a crisp, E-Ink optimized layout (no grey fills, Spectra 6 ready).

![Landscape view](docs/screenshot-landscape.png)

<img src="docs/screenshot-portrait.png" alt="Portrait view" width="240">

**Development status:** actively maintained.

## Features

- **Outdoor hero (Netatmo + Open-Meteo)**: live outdoor temperature with trend, min/max of the day, apparent temperature (feels like, using Netatmo wind or Open-Meteo wind fallback), and current weather condition/icon.
- **Metric tiles (4×2 grid)**: sunrise, UV index, humidity & dew point, barometric pressure with trend, sunset, European Air Quality Index (with semantic color coding), rain (24h cumulative + 1h rate), and wind (speed, gusts, direction). Any disabled or missing Netatmo outdoor/wind/rain/pressure module automatically falls back to Open-Meteo.
- **Configurable past/future graph (up to −24h / +24h)**: measured Netatmo outdoor temperature & rain gauge history on the left, Open-Meteo hourly forecast & rain on the right, proportional `NOW` marker (e.g. `−6h / +24h` places `NOW` at 6/30 of the width), freezing (`0°C` / `32°F`) reference line with inverted gradient below freezing, configurable weather icons (every 2, 3, 4, 6, or 12 hours), and clock ticks aligned to the icon interval.
- **4-day forecast (Open-Meteo + local moon)**: crisp framed day cards with weather icon, colored min/max temperatures, and locally computed moon phase (Jean Meeus algorithm).
- **Indoor sensors (Netatmo)**: main station + up to 3 extra indoor modules showing temperature with trend, humidity, and color-coded CO₂ level (green / orange / red badge). Uses side-by-side column cards for 1–2 sensors (or for all 1–4 sensors when the forecast is hidden) and compact rows for 3–4 sensors beside the forecast.
- **Location from your station**: latitude/longitude are read from Netatmo automatically; you can override them manually.
- **Units**: automatic (follows your Netatmo account), metric, or imperial.
- **5 languages** (English, Français, Español, Italiano, Deutsch), any resolution, landscape and portrait.
- **Resilient**: the OAuth refresh token is renewed and stored automatically, and the last readings are shown (with an "offline" badge) if Netatmo is temporarily unreachable.

## Installation

On your InkyPi:

```bash
inkypi plugin install netatmo https://github.com/k2v1n58/InkyPi-Netatmo
```

Or manually: copy the [`netatmo`](netatmo) folder into `InkyPi/src/plugins/` and restart the service (`sudo systemctl restart inkypi.service`). Update by running the install command again. No extra Python dependency is required.

## External APIs

| API | Used for | Key | Cost / limits |
|---|---|---|---|
| [Netatmo Connect – Weather](https://dev.netatmo.com/apidocumentation/weather) | Your station's readings, history and location | Yes (OAuth2, see below) | Free for personal use. **The plugin caps itself at 20 Netatmo calls per hour** (~8 calls/h in normal use), staying well within Netatmo's 100 calls/user/hour limit (effective March 1st, 2027) and leaving room for other integrations. |
| [Open-Meteo Forecast](https://open-meteo.com/en/docs) | 4-day & hourly forecast, sunrise/sunset, visibility, and automatic fallback for hidden/absent Netatmo outdoor, wind, rain, or pressure sensors | No | Free for non-commercial use, 10 000 calls/day. |
| [Open-Meteo Air Quality](https://open-meteo.com/en/docs/air-quality-api) | UV index and European AQI (optional, non-blocking) | No | Same as above. |

### Getting your Netatmo credentials

1. Sign in on <https://dev.netatmo.com/> with your usual Netatmo account.
2. **My Apps → Create** an app (any name, e.g. `InkyPi`). Note the **Client ID** and **Client Secret**.
3. In the app page, open **Token generator**, tick the scope **`read_station`** and click **Generate Token**.
4. Copy the **Refresh Token**.
5. In the InkyPi web UI open **API Keys** and add:
   - `NETATMO_CLIENT_ID`
   - `NETATMO_CLIENT_SECRET`
   - `NETATMO_REFRESH_TOKEN`

> **Token handling.** Netatmo issues a new refresh token on each renewal and invalidates the old one. The plugin keeps the current token in `token_cache.json` (inside the plugin folder) **and** writes it back to your `.env`. If you ever generate a new token yourself, just paste it in **API Keys**: it takes precedence over the cache.

### API usage

Netatmo stations upload new readings about every 10 minutes, and Netatmo's account-wide rate limit moves from 500 to **100 calls/user/hour** on March 1st, 2027. The plugin therefore uses about **8 calls/hour** in normal operation and caps itself at **20 calls per rolling hour** (leaving ample quota for Home Assistant or other apps sharing your Netatmo account):

- station data at most every 10 minutes (matching Netatmo's sensor upload cadence);
- temperature history re-synced every 2 hours, and filled in between with the live station readings;
- measured rain history every 1 hour; token renewal every 3 hours;
- on HTTP 429 or when the cap is reached, the last data is shown (an "offline" badge appears only if it is older than 30 minutes).

## Settings

| Setting | Description |
|---|---|
| Language / Units | Display language; automatic, metric, or imperial units. |
| Latitude / Longitude | Optional. Empty = location of your Netatmo station. Fill both to override. Used for forecast and moon orientation. |
| Display | Refresh time, 4-day forecast, temperature graph (configurable past/future hours from 0 to 24h each, icon interval), moon phase. |
| Netatmo modules | Show/hide outdoor, wind, rain, main indoor, and 3 extra indoor modules. |
| Station name | Optional display title (also selects the matching station if your account has several). |
| Custom module names | Rename any indoor module (defaults to the names set in the Netatmo app). |

Without GPS coordinates and without station location, the forecast and moon phase are simply hidden.

## Troubleshooting

- *"Netatmo credentials missing"*: add the three keys on the API Keys page.
- *"token refresh failed (400…)"*: the refresh token was revoked or the scope is wrong; generate a new one with scope `read_station`.
- Missing module: it must be reachable in the Netatmo app, and the matching switch must be on.
- The generated image is blank or errors with a screenshot failure: check that Chromium is installed (see InkyPi's troubleshooting guide).

## Development

```bash
pip install pytest requests pytz
pytest
```

Structure: `netatmo/netatmo.py` (plugin), `netatmo_api.py` (OAuth + API client), `helpers.py` (units, moon, forecast, air quality), `graph.py` (−24h/+24h SVG graph), `moon.py` (Jean Meeus astronomical calculation), `icons.py`, `budget.py`, `i18n/` (translations), `render/` (`template.html`, `template.css`), `settings.html`.

## Credits

Weather and moon icons are from InkyPi's weather plugin. Forecast and air quality data by [Open-Meteo](https://open-meteo.com/) (CC BY 4.0). The moon phase uses Jean Meeus' *Astronomical Algorithms*.

## License

This project is licensed under the GNU GPL v3, like InkyPi, because it reuses InkyPi's icons. See [LICENSE](LICENSE).

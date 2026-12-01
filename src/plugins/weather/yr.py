"""Yr (MET Norway Locationforecast 2.0) support for the Weather plugin.

API docs: https://api.met.no/weatherapi/locationforecast/2.0/documentation
Terms:    https://api.met.no/doc/TermsOfService

The API always answers in metric units and UTC timestamps; everything is
converted here into the same template params the other providers produce.
"""

import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from astral import Observer
from astral.sun import sun

from plugins.weather.i18n import WeatherLocale
from utils.http_client import get_http_session

logger = logging.getLogger(__name__)

YR_FORECAST_URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"

# Number of daily entries returned: today + up to 7 forecast days.
FORECAST_DAYS = 8
HOURLY_ENTRIES = 24
# Max distinct locations whose forecasts are kept in memory.
MAX_CACHE_ENTRIES = 4

# (lat, lon) -> {"data": dict, "expires": datetime | None, "last_modified": str | None}
_cache = {}


def _parse_http_date(value):
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None


def fetch_yr_forecast(lat, long):
    """Fetch the Locationforecast "complete" product, honouring Expires/Last-Modified.

    met.no asks clients to round coordinates to 4 decimals, not to re-request
    before the Expires header and to use If-Modified-Since afterwards.
    """
    key = (round(lat, 4), round(long, 4))
    entry = _cache.get(key)
    now = datetime.now(timezone.utc)
    if entry and entry["expires"] and now < entry["expires"]:
        logger.debug("Using cached Yr forecast until %s", entry["expires"])
        return entry["data"]

    headers = {}
    if entry and entry["last_modified"]:
        headers["If-Modified-Since"] = entry["last_modified"]

    response = get_http_session().get(
        YR_FORECAST_URL, params={"lat": key[0], "lon": key[1]}, headers=headers, timeout=30)

    if response.status_code == 304 and entry:
        entry["expires"] = _parse_http_date(response.headers.get("Expires"))
        return entry["data"]
    if not 200 <= response.status_code < 300:
        logger.error(f"Failed to retrieve Yr weather data: {response.content}")
        raise RuntimeError("Failed to retrieve Yr weather data.")
    if response.status_code == 203:
        logger.warning("Yr Locationforecast 2.0 is deprecated, the Weather plugin needs updating.")

    data = response.json()
    _cache.pop(key, None)
    while len(_cache) >= MAX_CACHE_ENTRIES:
        _cache.pop(next(iter(_cache)))
    _cache[key] = {
        "data": data,
        "expires": _parse_http_date(response.headers.get("Expires")),
        "last_modified": response.headers.get("Last-Modified"),
    }
    return data


def yr_symbol_to_icon(symbol, allow_night=True):
    """Map a Yr symbol code (e.g. "lightrainshowers_night") to a plugin icon name."""
    if not symbol:
        return "01d"
    base, _, variant = symbol.partition("_")

    if "thunder" in base:
        icon = "11d"
    elif base == "clearsky":
        icon = "01d"
    elif base == "fair":
        icon = "022d"
    elif base == "partlycloudy":
        icon = "02d"
    elif base == "cloudy":
        icon = "04d"
    elif base == "fog":
        icon = "50d"
    elif "sleet" in base:
        icon = "56d" if base.startswith("light") else "57d"
    elif "snow" in base:
        icon = "71d" if base.startswith("light") else "13d" if base.startswith("heavy") else "73d"
    elif "rain" in base:
        icon = "51d" if base.startswith("light") else "09d" if base.startswith("heavy") else "53d"
    else:
        icon = "01d"

    if allow_night and variant in ("night", "polartwilight") and icon in ("01d", "022d", "02d"):
        icon = icon[:-1] + "n"
    return icon


def _convert_temp(celsius, units):
    if units == "imperial":
        return celsius * 9 / 5 + 32
    if units == "standard":
        return celsius + 273.15
    return celsius


def _convert_speed(ms, units):
    return ms * 2.236936 if units == "imperial" else ms


def _convert_precip(mm, units):
    return mm / 25.4 if units == "imperial" else mm


def _entry_time(entry):
    return datetime.fromisoformat(entry["time"].replace("Z", "+00:00"))


def _symbol(entry, period):
    return entry.get("data", {}).get(period, {}).get("summary", {}).get("symbol_code")


def _current_index(timeseries, now):
    """Index of the latest entry that is not in the future (falls back to 0)."""
    index = 0
    for i, entry in enumerate(timeseries):
        if _entry_time(entry) <= now:
            index = i
        else:
            break
    return index


def parse_yr_data(plugin, weather_data, aqi_data, tz, units, time_format, lat, long, now=None, locale=None):
    locale = locale or WeatherLocale()
    timeseries = weather_data.get("properties", {}).get("timeseries", [])
    if not timeseries:
        raise RuntimeError("Yr response contained no timeseries.")

    now = now or datetime.now(timezone.utc)
    start = _current_index(timeseries, now)
    current = timeseries[start]
    details = current["data"]["instant"]["details"]

    current_symbol = (_symbol(current, "next_1_hours") or _symbol(current, "next_6_hours")
                      or _symbol(current, "next_12_hours"))
    current_icon = yr_symbol_to_icon(current_symbol)
    temperature = details.get("air_temperature", 0)
    feels_like = details.get("apparent_air_temperature", temperature)
    local_now = now.astimezone(tz)

    data = {
        "current_date": locale.header_date(local_now),
        "current_day_icon": plugin.get_plugin_dir(f"icons/{current_icon}.png"),
        "current_temperature": str(round(_convert_temp(temperature, units))),
        "feels_like": str(round(_convert_temp(feels_like, units))),
        "temperature_unit": plugin.UNITS[units]["temperature"],
        "units": units,
        "time_format": time_format,
    }
    data["forecast"] = parse_yr_forecast(plugin, timeseries, tz, units, lat, local_now.date(), locale)
    data["hourly_forecast"] = parse_yr_hourly(plugin, timeseries[start:], tz, units, time_format)
    data["data_points"] = parse_yr_data_points(plugin, details, aqi_data, tz, units, time_format,
                                               lat, long, local_now)
    return data


def parse_yr_forecast(plugin, timeseries, tz, units, lat, today, locale=None):
    locale = locale or WeatherLocale()
    days = {}
    for entry in timeseries:
        t = _entry_time(entry)
        local = t.astimezone(tz)
        day = local.date()
        if day < today:
            continue
        bucket = days.setdefault(day, {"temps": [], "symbols": []})
        entry_data = entry.get("data", {})

        temp = entry_data.get("instant", {}).get("details", {}).get("air_temperature")
        if temp is not None:
            bucket["temps"].append(temp)

        # Pick the symbol whose period is centred closest to local noon;
        # 6-hour summaries are preferred over 1- and 12-hour ones.
        for period, hours, penalty in (("next_6_hours", 6, 0), ("next_1_hours", 1, 24),
                                       ("next_12_hours", 12, 48)):
            block = entry_data.get(period)
            if not block:
                continue
            if period == "next_6_hours":
                # Count the period min/max only when it lies within this local day.
                if (t + timedelta(hours=6, seconds=-1)).astimezone(tz).date() == day:
                    block_details = block.get("details", {})
                    for k in ("air_temperature_max", "air_temperature_min"):
                        if block_details.get(k) is not None:
                            bucket["temps"].append(block_details[k])
            symbol = block.get("summary", {}).get("symbol_code")
            if symbol:
                mid = local + timedelta(hours=hours / 2)
                distance = abs(mid.hour + mid.minute / 60 - 12) + penalty
                bucket["symbols"].append((distance, symbol))

    forecast = []
    for day in sorted(days)[:FORECAST_DAYS]:
        bucket = days[day]
        if not bucket["temps"]:
            continue
        symbol = min(bucket["symbols"])[1] if bucket["symbols"] else None
        icon = yr_symbol_to_icon(symbol, allow_night=False)
        moon_pct, moon_icon = plugin.get_moon_phase(day, lat)
        forecast.append({
            "day": locale.forecast_day(day),
            "high": int(_convert_temp(max(bucket["temps"]), units)),
            "low": int(_convert_temp(min(bucket["temps"]), units)),
            "icon": plugin.get_plugin_dir(f"icons/{icon}.png"),
            "moon_phase_pct": moon_pct,
            "moon_phase_icon": moon_icon,
        })
    return forecast


def parse_yr_hourly(plugin, timeseries, tz, units, time_format):
    hourly = []
    for entry in timeseries:
        if len(hourly) >= HOURLY_ENTRIES:
            break
        entry_data = entry.get("data", {})
        next_1 = entry_data.get("next_1_hours")
        if not next_1:
            # Past the hourly part of the forecast (6-hourly steps from here on).
            break
        dt = _entry_time(entry).astimezone(tz)
        temp = entry_data.get("instant", {}).get("details", {}).get("air_temperature", 0)
        next_1_details = next_1.get("details", {})
        # Precipitation probability is only provided around the Nordic countries.
        probability = next_1_details.get("probability_of_precipitation", 0) or 0
        icon = yr_symbol_to_icon(next_1.get("summary", {}).get("symbol_code"))
        hourly.append({
            "time": plugin.format_time(dt, time_format, hour_only=True),
            "temperature": int(_convert_temp(temp, units)),
            "precipitation": probability / 100,
            "rain": round(_convert_precip(next_1_details.get("precipitation_amount", 0) or 0, units), 2),
            "icon": plugin.get_plugin_dir(f"icons/{icon}.png"),
        })
    return hourly


def parse_yr_data_points(plugin, details, aqi_data, tz, units, time_format, lat, long, local_now):
    data_points = []

    try:
        sun_times = sun(Observer(latitude=lat, longitude=long), date=local_now.date(), tzinfo=tz)
    except ValueError:
        sun_times = {}
        logger.error("Sunrise/sunset not available, this is expected for polar areas in "
                     "midnight sun and polar night periods.")
    for key, label in (("sunrise", "Sunrise"), ("sunset", "Sunset")):
        dt = sun_times.get(key)
        if dt:
            data_points.append({
                "label": label,
                "measurement": plugin.format_time(dt, time_format, include_am_pm=False),
                "unit": "" if time_format == "24h" else dt.strftime("%p"),
                "icon": plugin.get_plugin_dir(f"icons/{key}.png"),
            })

    wind_speed = details.get("wind_speed")
    data_points.append({
        "label": "Wind",
        "measurement": round(_convert_speed(wind_speed, units), 1) if wind_speed is not None else "N/A",
        "unit": plugin.UNITS[units]["speed"],
        "icon": plugin.get_plugin_dir("icons/wind.png"),
        "arrow": plugin.get_wind_arrow(details.get("wind_from_direction", 0)),
    })

    humidity = details.get("relative_humidity")
    data_points.append({
        "label": "Humidity",
        "measurement": round(humidity) if humidity is not None else "N/A",
        "unit": "%",
        "icon": plugin.get_plugin_dir("icons/humidity.png"),
    })

    pressure = details.get("air_pressure_at_sea_level")
    data_points.append({
        "label": "Pressure",
        "measurement": round(pressure) if pressure is not None else "N/A",
        "unit": "hPa",
        "icon": plugin.get_plugin_dir("icons/pressure.png"),
    })

    uvi = details.get("ultraviolet_index_clear_sky")
    data_points.append({
        "label": "UV Index",
        "measurement": round(uvi, 1) if uvi is not None else "N/A",
        "unit": "",
        "icon": plugin.get_plugin_dir("icons/uvi.png"),
    })

    # Yr has no visibility data, so that tile is left out.
    data_points.append(plugin.open_meteo_aqi_data_point(aqi_data, tz))
    return data_points

"""Tests for the Yr (MET Norway) weather provider. No network access."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import pytz

from plugins.weather import yr
from plugins.weather.weather import Weather
from plugins.weather.weather_render import render_weather

FIXTURES = Path(__file__).parent / "fixtures"
# Both fixtures were captured at 2026-11-30 ~13:05 UTC.
NOW = datetime(2026, 11, 30, 13, 5, tzinfo=timezone.utc)
OSLO = (59.9139, 10.7522, "Europe/Oslo")
NEW_YORK = (40.7128, -74.006, "America/New_York")


def load(name):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def plugin():
    return Weather({"id": "weather"})


def parse(plugin, fixture, place, units="metric", time_format="24h", aqi=None):
    lat, long, tz_name = place
    return yr.parse_yr_data(plugin, load(fixture), aqi or {}, pytz.timezone(tz_name), units,
                            time_format, lat, long, now=NOW)


@pytest.mark.parametrize("symbol, icon", [
    ("clearsky_day", "01d"), ("clearsky_night", "01n"), ("clearsky_polartwilight", "01n"),
    ("fair_night", "022n"), ("partlycloudy_day", "02d"), ("cloudy", "04d"), ("fog", "50d"),
    ("lightrain", "51d"), ("rainshowers_night", "53d"), ("heavyrain", "09d"),
    ("lightsleetshowers_day", "56d"), ("heavysleet", "57d"), ("lightsnow", "71d"),
    ("snowshowers_day", "73d"), ("heavysnow", "13d"), ("rainandthunder", "11d"),
    ("lightssnowshowersandthunder_day", "11d"), (None, "01d"),
])
def test_symbol_mapping(symbol, icon):
    assert yr.yr_symbol_to_icon(symbol) == icon


def test_day_forecast_icons_never_use_night_variant():
    assert yr.yr_symbol_to_icon("clearsky_night", allow_night=False) == "01d"


def test_parse_oslo_metric(plugin):
    data = parse(plugin, "yr_oslo.json", OSLO)
    assert data["current_temperature"] == "3"
    assert data["temperature_unit"] == "°C"
    assert data["current_date"] == "Monday, November 30"

    hourly = data["hourly_forecast"]
    assert len(hourly) == 24
    assert hourly[0]["time"] == "14:00"  # 13:00 UTC in Oslo
    assert hourly[0]["precipitation"] == pytest.approx(0.071)  # Nordic data has probabilities

    forecast = data["forecast"]
    assert len(forecast) == 8
    assert forecast[0]["day"] == "Mon"
    assert [d["day"] for d in forecast[:3]] == ["Mon", "Tue", "Wed"]
    assert all(d["high"] >= d["low"] for d in forecast)

    labels = [p["label"] for p in data["data_points"]]
    assert labels == ["Sunrise", "Sunset", "Wind", "Humidity", "Pressure", "UV Index", "Air Quality"]
    humidity = next(p for p in data["data_points"] if p["label"] == "Humidity")
    assert humidity["measurement"] == 97


def test_parse_new_york_imperial_without_probabilities(plugin):
    data = parse(plugin, "yr_new_york.json", NEW_YORK, units="imperial", time_format="12h")
    assert data["current_temperature"] == "51"  # 10.7 °C
    assert data["feels_like"] == "48"  # 9.1 °C
    assert data["hourly_forecast"][0]["time"] == "8 AM"
    assert all(h["precipitation"] == 0 for h in data["hourly_forecast"])
    assert data["hourly_forecast"][0]["rain"] == pytest.approx(0.6 / 25.4, abs=0.01)
    wind = next(p for p in data["data_points"] if p["label"] == "Wind")
    assert wind["unit"] == "mph"
    assert wind["measurement"] == pytest.approx(3.5 * 2.236936, abs=0.1)


def test_standard_units_are_kelvin(plugin):
    data = parse(plugin, "yr_oslo.json", OSLO, units="standard")
    assert data["current_temperature"] == "276"
    assert data["forecast"][1]["low"] > 200


def test_days_are_bucketed_in_local_time(plugin):
    tz = pytz.timezone("Pacific/Auckland")  # UTC+13 in November
    base = datetime(2026, 11, 30, 0, tzinfo=timezone.utc)

    def entry(hours, temp):
        return {"time": (base + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "data": {"instant": {"details": {"air_temperature": temp}},
                         "next_1_hours": {"summary": {"symbol_code": "cloudy"}, "details": {}}}}

    # 10:00 UTC is 23:00 local on Nov 30; 11:00 UTC is 00:00 local on Dec 1.
    series = [entry(10, 5.0), entry(11, 20.0), entry(12, 21.0)]
    forecast = yr.parse_yr_forecast(plugin, series, tz, "metric", -36.8, datetime(2026, 11, 30).date())
    assert [(d["day"], d["high"], d["low"]) for d in forecast] == [("Mon", 5, 5), ("Tue", 21, 20)]


def test_polar_night_skips_sun_times(plugin):
    data = yr.parse_yr_data(plugin, load("yr_oslo.json"), {}, pytz.timezone("Arctic/Longyearbyen"),
                            "metric", "24h", 78.22, 15.65, now=NOW)
    labels = [p["label"] for p in data["data_points"]]
    assert "Sunrise" not in labels and "Wind" in labels


def test_air_quality_from_open_meteo(plugin):
    tz = pytz.timezone("Europe/Oslo")
    hour = datetime.now(tz).strftime("%Y-%m-%dT%H:00")
    offset = int(datetime.now(tz).utcoffset().total_seconds())
    aqi = {"utc_offset_seconds": offset,
           "hourly": {"time": ["2020-01-01T00:00", hour], "european_aqi": [99, 45.0]}}
    point = plugin.open_meteo_aqi_data_point(aqi, tz)
    assert point["measurement"] == 45.0 and point["unit"] == "Moderate"
    assert plugin.open_meteo_aqi_data_point({}, tz)["measurement"] == "N/A"


def test_parsed_yr_data_renders(plugin):
    data = parse(plugin, "yr_oslo.json", OSLO)
    data.update(title="Oslo", last_refresh_time="2026-11-30 14:05")
    settings = {"displayMetrics": "true", "displayGraph": "true", "displayGraphIcons": "true",
                "displayRain": "true", "displayForecast": "true", "forecastDays": "7",
                "moonPhase": "true", "displayRefreshTime": "true"}
    img = render_weather((800, 480), data, settings)
    assert img.size == (800, 480)


def _response(status, body=None, headers=None):
    response = MagicMock(status_code=status, headers=headers or {}, content=b"")
    response.json.return_value = body
    return response


def test_fetch_honours_expires_and_last_modified(monkeypatch):
    yr._cache.clear()
    session = MagicMock()
    monkeypatch.setattr(yr, "get_http_session", lambda: session)
    future = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    past = "Mon, 30 Nov 2026 00:00:00 GMT"

    session.get.return_value = _response(200, {"v": 1}, {"Expires": future, "Last-Modified": "LM1"})
    assert yr.fetch_yr_forecast(59.913912345, 10.75229876) == {"v": 1}
    assert session.get.call_args.kwargs["params"] == {"lat": 59.9139, "lon": 10.7523}

    # Not expired: no new request.
    assert yr.fetch_yr_forecast(59.9139, 10.7523) == {"v": 1}
    assert session.get.call_count == 1

    # Expired: conditional request, 304 keeps the cached body.
    yr._cache[(59.9139, 10.7523)]["expires"] = yr._parse_http_date(past)
    session.get.return_value = _response(304, headers={"Expires": future})
    assert yr.fetch_yr_forecast(59.9139, 10.7523) == {"v": 1}
    assert session.get.call_args.kwargs["headers"] == {"If-Modified-Since": "LM1"}

    session.get.return_value = _response(500)
    yr._cache.clear()
    with pytest.raises(RuntimeError):
        yr.fetch_yr_forecast(1.0, 2.0)


# ------------------------------------------------------------------ language
def test_estonian_dates(plugin):
    from plugins.weather.i18n import WeatherLocale
    lat, long, tz_name = OSLO
    data = yr.parse_yr_data(plugin, load("yr_oslo.json"), {}, pytz.timezone(tz_name), "metric", "24h",
                            lat, long, now=NOW, locale=WeatherLocale("et"))
    assert data["current_date"] == "Esmaspäev, 30. november"
    assert [d["day"] for d in data["forecast"]][:3] == ["E", "T", "K"]
    # labels stay English keys; translation happens when drawing
    assert "Wind" in [p["label"] for p in data["data_points"]]


def test_unknown_or_missing_language_falls_back_to_english(plugin):
    from plugins.weather.i18n import WeatherLocale, translate
    assert WeatherLocale(None).language == "en"
    assert WeatherLocale("xx").language == "en"
    assert WeatherLocale("xx").header_date(NOW) == "Monday, November 30"
    assert translate("Wind", "en") == "Wind"
    assert translate("Wind", "et") == "Tuul"
    assert translate("Something new", "et") == "Something new"


def test_estonian_render_uses_translated_labels(plugin, monkeypatch):
    from plugins.weather import weather_render
    lat, long, tz_name = OSLO
    from plugins.weather.i18n import WeatherLocale
    data = yr.parse_yr_data(plugin, load("yr_oslo.json"), {}, pytz.timezone(tz_name), "metric", "24h",
                            lat, long, now=NOW, locale=WeatherLocale("et"))
    data.update(title="Oslo", last_refresh_time="2026-11-30 14:05", language="et")
    drawn = []
    original = weather_render.PluginCanvas.line

    def spy(self, x, y, text, *args, **kwargs):
        drawn.append(text)
        return original(self, x, y, text, *args, **kwargs)

    monkeypatch.setattr(weather_render.PluginCanvas, "line", spy)
    settings = {"displayMetrics": "true", "displayForecast": "true", "forecastDays": "7",
                "displayRefreshTime": "true", "language": "et"}
    img = render_weather((800, 480), data, settings)
    assert img.size == (800, 480)
    assert "Tuul" in drawn and "Päikesetõus" in drawn and "Wind" not in drawn
    assert any(t.startswith("Tajutav ") for t in drawn)
    assert any(t.startswith("Uuendatud: ") for t in drawn)

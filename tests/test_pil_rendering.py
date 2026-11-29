"""Smoke tests for the Pillow based plugin rendering (no network, no Chromium)."""

import math
from datetime import datetime, timedelta

import pytest
import pytz
from PIL import Image

from plugins.calendar.calendar_render import render_calendar
from plugins.countdown.countdown import Countdown
from plugins.github.github_render import draw_contributions, draw_sponsors, draw_stars
from plugins.todo_list.todo_list import TodoList
from plugins.weather.weather_render import render_weather
from plugins.year_progress.year_progress import YearProgress
from utils.pil_render import PluginCanvas, fit_font, wrap_text

SIZES = [(800, 480), (480, 800), (250, 122)]
STYLE = {"selectedFrame": "Rectangle", "backgroundOption": "color", "backgroundColor": "#ffffff",
         "textColor": "#000000"}


def assert_image(img, size):
    assert isinstance(img, Image.Image)
    assert img.size == size
    # something was drawn: not a single flat color
    assert len(img.convert("L").getcolors(maxcolors=1 << 16) or []) > 1


@pytest.mark.parametrize("frame", ["None", "Rectangle", "Top and Bottom", "Corner"])
def test_canvas_content_box_inside_image(frame):
    canvas = PluginCanvas((800, 480), {"selectedFrame": frame, "topMargin": "20"})
    x0, y0, x1, y1 = canvas.box
    assert 0 < x0 < x1 < 800 and 20 <= y0 < y1 < 480


def test_wrap_and_fit():
    canvas = PluginCanvas((400, 300), {})
    font = canvas.font(20)
    lines = wrap_text(canvas.draw, "a fairly long sentence that has to wrap " * 3, font, 200)
    assert len(lines) > 1
    assert all(canvas.text_size(line, font)[0] <= 200 for line in lines)
    fitted = fit_font(canvas.draw, "Hello world", 100, 40)
    assert canvas.text_size("Hello world", fitted)[0] <= 100


@pytest.mark.parametrize("size", SIZES)
def test_simple_plugins(size):
    assert_image(YearProgress.draw_progress(size, STYLE, 2026, 91, 32), size)
    assert_image(Countdown.draw_countdown(size, STYLE, "Vacation", "June 20, 2027", 203, "Days Left"), size)
    lists = [{"title": "Groceries", "elements": [f"Item {i}" for i in range(20)]},
             {"title": "Chores", "elements": ["Laundry"]}]
    for style in ["disc", "square", "decimal", "lower-roman", "lower-alpha", "none"]:
        assert_image(TodoList.draw_lists(size, STYLE, "Weekend", lists, style, 1), size)


@pytest.mark.parametrize("size", SIZES)
def test_github_views(size):
    days = [{"contributionCount": i % 5, "date": "2026-01-01", "color": "#40c463"} for i in range(7)]
    grid = [list(days) for _ in range(53)]
    metrics = [{"title": "Contributions", "value": 1034}, {"title": "Current Streak", "value": 2},
               {"title": "Longest Streak", "value": 17}]
    assert_image(draw_contributions(size, STYLE, "octocat", grid, [{"name": "Feb", "index": 4}], metrics), size)
    assert_image(draw_stars(size, STYLE, "fatihak/InkyPi", 1234), size)
    assert_image(draw_sponsors(size, STYLE, "octocat", 20), size)


def _calendar_events(now):
    day = now.date()
    return [
        {"title": "All day", "start": day.isoformat(), "allDay": True,
         "backgroundColor": "#007BFF", "textColor": "#ffffff"},
        {"title": "Trip", "start": (day + timedelta(days=1)).isoformat(),
         "end": (day + timedelta(days=4)).isoformat(), "allDay": True,
         "backgroundColor": "#007BFF", "textColor": "#ffffff"},
        {"title": "Meeting", "start": now.replace(hour=10, minute=0).isoformat(),
         "end": now.replace(hour=11, minute=30).isoformat(), "allDay": False,
         "backgroundColor": "#ff0000", "textColor": "#ffffff"},
        {"title": "Overlap", "start": now.replace(hour=10, minute=30).isoformat(),
         "end": now.replace(hour=12, minute=0).isoformat(), "allDay": False,
         "backgroundColor": "#00ff00", "textColor": "#000000"},
    ]


@pytest.mark.parametrize("view", ["dayGridMonth", "dayGrid", "timeGridDay", "timeGridWeek", "timeGrid",
                                  "listMonth"])
@pytest.mark.parametrize("size", SIZES)
def test_calendar_views(view, size):
    tz = pytz.timezone("Europe/Helsinki")
    now = datetime.now(tz).replace(hour=12, minute=0, second=0, microsecond=0)
    settings = dict(STYLE, displayTitle="true", displayEventTime="true", displayWeekends="true",
                    displayNowIndicator="true", weekStartDay="1", startTimeInterval="07",
                    endTimeInterval="21", displayWeeks="3", language="en")
    img = render_calendar(size, view, _calendar_events(now), now, tz, settings, "24h", 1)
    assert_image(img, size)


def test_calendar_no_events_and_12h():
    tz = pytz.timezone("America/New_York")
    now = datetime.now(tz)
    for view in ["listMonth", "timeGridWeek"]:
        img = render_calendar((800, 480), view, [], now, tz, {"displayWeekends": "false"}, "12h", 1)
        assert img.size == (800, 480)


@pytest.mark.parametrize("size", SIZES)
def test_weather_dashboard(size):
    hourly = [{"time": f"{h:02d}:00", "temperature": h % 7, "precipitation": (h % 4) / 4,
               "rain": 0.2 if h % 3 == 0 else 0, "icon": ""} for h in range(24)]
    forecast = [{"day": d, "high": 5, "low": 1, "icon": "", "moon_phase_pct": "50",
                 "moon_phase_icon": ""} for d in ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]]
    params = {
        "title": "Helsinki", "current_date": "Sunday, November 29", "current_day_icon": "",
        "current_temperature": "2", "feels_like": "-5", "temperature_unit": "°C", "units": "metric",
        "forecast": forecast, "hourly_forecast": hourly, "last_refresh_time": "2026-11-29 20:00",
        "data_points": [{"label": "Wind", "measurement": 9.2, "unit": "m/s", "icon": "", "arrow": "↗"},
                        {"label": "Humidity", "measurement": 85, "unit": "%", "icon": ""}],
    }
    settings = dict(STYLE, displayMetrics="true", displayGraph="true", displayGraphIcons="true",
                    displayRain="true", displayForecast="true", forecastDays="5", moonPhase="true",
                    displayRefreshTime="true")
    assert_image(render_weather(size, params, settings), size)
    assert_image(render_weather(size, params, {"displayForecast": "true", "forecastDays": "3"}), size)


@pytest.mark.parametrize("machine, hidden", [("armv6l", True), ("armv7l", False), ("x86_64", False)])
def test_chromium_plugins_hidden_on_armv6(monkeypatch, machine, hidden):
    import platform
    from config import Config
    monkeypatch.setattr(platform, "machine", lambda: machine)
    ids = [p["id"] for p in Config.__new__(Config).read_plugins_list()]
    assert ("screenshot" not in ids) == hidden
    assert "weather" in ids and "calendar" in ids


@pytest.mark.parametrize("size", SIZES)
def test_clock_faces(size):
    import json
    import os
    from plugins.clock.clock import Clock
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    clock = Clock(json.load(open(os.path.join(src, "plugins", "clock", "plugin-info.json"))))
    for t in [datetime(2026, 11, 29, 10, 8, 30), datetime(2026, 11, 29, 12, 0, 0)]:
        for draw in (clock.draw_conic_clock, clock.draw_digital_clock, clock.draw_divided_clock,
                     clock.draw_word_clock):
            assert_image(draw(size, t, (219, 50, 70), (0, 0, 0)), size)


def test_conic_gradient_colors():
    from plugins.clock.clock import Clock
    # 12:00 -> full circle; gradient runs clockwise from 12 o'clock (start) back to it (end)
    angle = math.radians(90)
    img = Clock.draw_gradient_image(200, 200, angle, angle, (0, 0, 0), (255, 255, 255))
    just_after_start = img.getpixel((105, 10))   # a bit clockwise from 12 o'clock
    just_before_end = img.getpixel((95, 10))     # a bit counter-clockwise from 12 o'clock
    halfway = img.getpixel((100, 190))           # 6 o'clock
    assert just_after_start[0] < 30 and just_before_end[0] > 225
    assert 100 < halfway[0] < 155 and halfway[3] == 255


def test_wpotd_picks_smallest_covering_thumbnail():
    import json
    import os
    from plugins.wpotd.wpotd import Wpotd
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    plugin = Wpotd(json.load(open(os.path.join(src, "plugins", "wpotd", "plugin-info.json"))))
    calls = []

    def fake_request(params):
        calls.append(params)
        info = {"url": "https://up/orig.jpg", "width": 4000, "height": 1000}
        if "iiurlwidth" in params:
            info["thumburl"] = f"https://up/{params['iiurlwidth']}px.jpg"
        return {"query": {"pages": {"1": {"imageinfo": [info]}}}}

    plugin._make_request = fake_request
    # 4:1 panorama on 800x480: needs 480 * 4 = 1920px width to cover the height
    assert plugin._fetch_image_src("File:x.jpg", (800, 480)) == "https://up/1920px.jpg"
    # without dimensions the original is used and no thumbnail is requested
    calls.clear()
    assert plugin._fetch_image_src("File:x.jpg") == "https://up/orig.jpg" and len(calls) == 1

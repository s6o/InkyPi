"""Tests for the Calendar plugin's wall calendar (shown when no calendar URL is set)."""

from datetime import datetime
from unittest.mock import MagicMock

import pytest
import pytz

from plugins.calendar import calendar as calendar_module
from plugins.calendar.calendar import Calendar
from plugins.calendar.calendar_render import CalendarRenderer, render_calendar

TZ = pytz.timezone("Europe/Tallinn")
SETTINGS = {"displayTitle": "true", "displayWeekends": "true", "weekStartDay": "1", "language": "en",
            "selectedFrame": "None", "backgroundOption": "color", "backgroundColor": "#ffffff",
            "textColor": "#000000"}
SIZES = [(800, 480), (480, 800), (250, 122)]


def render(now, size=(800, 480), **overrides):
    return render_calendar(size, "wallMonth", [], TZ.localize(now), TZ, dict(SETTINGS, **overrides), "24h", 1)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("now", [datetime(2026, 11, 30, 12), datetime(2026, 8, 15, 12),  # 6 week rows
                                 datetime(2026, 2, 1, 12)])
def test_wall_calendar_renders(size, now):
    img = render(now, size)
    assert img.size == size
    assert len(img.convert("L").getcolors(maxcolors=1 << 16)) > 1


def test_today_is_inverted_rounded_square():
    """30 Nov 2026 is a Monday in the 6th row: its cell is filled with the text color."""
    img = render(datetime(2026, 11, 30, 12)).convert("L")
    # Sample the left half of the first column in the bottom row, away from the digits.
    width, height = img.size
    pixels = [img.getpixel((x, y)) for x in range(int(width * 0.065), int(width * 0.075))
              for y in range(int(height * 0.86), int(height * 0.94))]
    assert sum(p < 64 for p in pixels) / len(pixels) > 0.9
    # Another day's cell in the same column stays white around its number.
    assert img.getpixel((int(width * 0.07), int(height * 0.48))) > 200


def test_inverted_colors_follow_style_settings():
    img = render(datetime(2026, 11, 30, 12), backgroundColor="#000000", textColor="#ffffff").convert("L")
    width, height = img.size
    assert img.getpixel((int(width * 0.07), int(height * 0.90))) > 200


def test_hidden_weekends_drop_columns_and_empty_rows():
    renderer = CalendarRenderer((800, 480), "wallMonth", [], TZ.localize(datetime(2026, 8, 3, 12)), TZ,
                                dict(SETTINGS, displayWeekends="false"), "24h", 1)
    renderer.render()  # Aug 2026 starts on a Saturday: the first row would be empty
    img = renderer.c.image.convert("L")
    # The top of the grid (right under the header) holds the 3rd..7th of August, not a blank row.
    assert min(img.getpixel((x, y)) for x in range(0, 800, 2) for y in range(120, 170)) < 128


def _device_config():
    config = MagicMock()
    config.get_resolution.return_value = (800, 480)
    config.get_config.side_effect = lambda key, default=None: {"timezone": "Europe/Tallinn",
                                                               "time_format": "24h"}.get(key, default)
    return config


@pytest.mark.parametrize("urls", [None, [], [""], ["  ", ""]])
def test_no_calendar_urls_render_wall_calendar_without_network(monkeypatch, urls):
    monkeypatch.setattr(calendar_module, "get_http_session",
                        lambda: pytest.fail("no request expected without calendar URLs"))
    settings = dict(SETTINGS, viewMode="timeGridDay")
    if urls is not None:
        settings["calendarURLs[]"] = urls
        settings["calendarColors[]"] = ["#007BFF"] * len(urls)
    img = Calendar({"id": "calendar"}).generate_image(settings, _device_config())
    assert img.size == (800, 480)


def test_blank_urls_are_dropped_with_their_colors(monkeypatch):
    plugin = Calendar({"id": "calendar"})
    fetched = {}

    def fake_fetch(urls, colors, tz, start, end):
        fetched["pairs"] = list(zip(urls, colors))
        return []

    monkeypatch.setattr(plugin, "fetch_ics_events", fake_fetch)
    settings = dict(SETTINGS, viewMode="dayGridMonth",
                    **{"calendarURLs[]": ["", " https://example.com/a.ics "],
                       "calendarColors[]": ["#111111", "#222222"]})
    plugin.generate_image(settings, _device_config())
    assert fetched["pairs"] == [("https://example.com/a.ics", "#222222")]

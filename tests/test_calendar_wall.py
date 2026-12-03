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


# --------------------------------------------------------------- holiday calendar
from datetime import date  # noqa: E402

from PIL import Image  # noqa: E402

GOOGLE_FEED = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261225
SUMMARY:Jõululaupäev
DESCRIPTION:Riigipüha
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261225
DTEND;VALUE=DATE:20261226
SUMMARY:Esimene jõulupüha
DESCRIPTION:Riigipüha
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261108
DTEND;VALUE=DATE:20261109
SUMMARY:Isadepäev
DESCRIPTION:Tähtpäev\\nTähtpäevade peitmiseks ...
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260224
DTEND;VALUE=DATE:20260225
SUMMARY:Independence Day
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART:20261223T100000Z
DTEND:20261223T110000Z
SUMMARY:Timed event
DESCRIPTION:Riigipüha
END:VEVENT
END:VCALENDAR
"""

PLAIN_FEED = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261231
DTEND;VALUE=DATE:20270102
SUMMARY:Break
END:VEVENT
END:VCALENDAR
"""


def _parse(text):
    import icalendar
    return icalendar.Calendar.from_ical(text)


def test_public_holidays_keep_only_riigipuha_and_public_holiday():
    assert calendar_module.public_holidays(_parse(GOOGLE_FEED)) == {
        date(2026, 12, 24), date(2026, 12, 25), date(2026, 2, 24)}


def test_unlabelled_feed_counts_every_all_day_event_and_spans_days():
    assert calendar_module.public_holidays(_parse(PLAIN_FEED)) == {date(2026, 12, 31), date(2027, 1, 1)}


def _render_dec(now, holidays):
    return render_calendar((800, 480), "wallMonth", [], TZ.localize(now), TZ, SETTINGS, "24h", 1,
                           holidays=holidays).convert("L")


# December 2026: Tue 1st .. Thu 31st, 5 week rows; Dec 24 = Thu (col 3), Dec 25 = Fri (col 4), row 3.


def _changed_cell(before, after):
    """Centre and half side of the bounding box of the pixels that differ."""
    diff = [(x, y) for x in range(before.width) for y in range(before.height)
            if abs(before.getpixel((x, y)) - after.getpixel((x, y))) > 64]
    assert diff, "the holiday must change the drawing"
    xs, ys = [x for x, _ in diff], [y for _, y in diff]
    # Only Dec 24's cell changes (Thursday, column 4 of 7).
    assert 3 * before.width / 7 - 5 <= min(xs) and max(xs) <= 4 * before.width / 7 + 5
    return (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2, (max(xs) - min(xs)) // 2


def test_holiday_circle_outline_today_square_and_filled_holiday_today():
    plain = _render_dec(datetime(2026, 12, 3, 12), set())
    circled = _render_dec(datetime(2026, 12, 3, 12), {date(2026, 12, 24)})
    cx, cy, half = _changed_cell(plain, circled)
    # Outline circle: dark ring, white inside next to the number, and the cell's corner
    # stays white (a circle, not the rounded square).
    assert circled.getpixel((cx - half + 1, cy)) < 128
    assert circled.getpixel((cx - int(half * 0.75), cy)) > 200
    assert circled.getpixel((cx - half + 2, cy - half + 2)) > 200

    today_holiday = _render_dec(datetime(2026, 12, 24, 12), {date(2026, 12, 24)})
    assert today_holiday.getpixel((cx - int(half * 0.75), cy)) < 64     # filled circle
    assert today_holiday.getpixel((cx - half + 2, cy - half + 2)) > 200  # still round

    today_plain = _render_dec(datetime(2026, 12, 24, 12), set())
    assert today_plain.getpixel((cx - half + 4, cy - half + 4)) < 64     # rounded square


def test_holiday_number_is_bold():
    """Thursday's number is normal weight, but bold when it is a holiday."""
    plain = _render_dec(datetime(2026, 12, 3, 12), set())
    bold = _render_dec(datetime(2026, 12, 3, 12), {date(2026, 12, 24)})
    cx, cy, half = _changed_cell(plain, bold)
    # Inside the circle only, so the ring itself is not counted.
    box = (cx - int(half * 0.6), cy - int(half * 0.5), cx + int(half * 0.6), cy + int(half * 0.5))
    ink = [sum(im.crop(box).point(lambda p: 255 if p < 128 else 0).histogram()[255:]) for im in (plain, bold)]
    assert ink[0] > 0 and ink[1] > ink[0] * 1.1


def _plugin_settings(**extra):
    return dict(SETTINGS, viewMode="dayGridMonth", **extra)


def test_holiday_feed_is_fetched_cached_and_failure_tolerant(monkeypatch):
    calendar_module._holiday_cache.clear()
    plugin = Calendar({"id": "calendar"})
    calls = []

    def fetch(url):
        calls.append(url)
        if len(calls) > 1:
            raise RuntimeError("offline")
        return _parse(GOOGLE_FEED)

    seen = []
    monkeypatch.setattr(plugin, "fetch_calendar", fetch)
    monkeypatch.setattr(calendar_module, "render_calendar",
                        lambda *a, holidays=(), **k: seen.append(set(holidays)) or Image.new("RGB", (8, 8)))
    settings = _plugin_settings(holidayCalendarURL=" https://example.com/h.ics ")
    plugin.generate_image(settings, _device_config())
    plugin.generate_image(settings, _device_config())        # cached: no second fetch
    assert calls == ["https://example.com/h.ics"]
    assert date(2026, 12, 24) in seen[0] and seen[0] == seen[1]

    # Expired cache + failing fetch: keeps the last good dates.
    url = "https://example.com/h.ics"
    fetched_at, dates = calendar_module._holiday_cache[url]
    calendar_module._holiday_cache[url] = (fetched_at - calendar_module.HOLIDAY_CACHE_SECONDS - 1, dates)
    plugin.generate_image(settings, _device_config())
    assert len(calls) == 2 and seen[2] == seen[0]

    # No cache at all + failing fetch: still renders, without holidays.
    calendar_module._holiday_cache.clear()
    plugin.generate_image(settings, _device_config())
    assert seen[3] == set()
    calendar_module._holiday_cache.clear()


def test_holiday_feed_not_fetched_for_event_views(monkeypatch):
    plugin = Calendar({"id": "calendar"})
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: pytest.fail("holiday feed only for the wall view"))
    monkeypatch.setattr(plugin, "fetch_ics_events", lambda *a: [])
    plugin.generate_image(_plugin_settings(holidayCalendarURL="https://example.com/h.ics",
                                           **{"calendarURLs[]": ["https://example.com/a.ics"],
                                              "calendarColors[]": ["#000000"]}), _device_config())


REGIONAL_FEED = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261003
SUMMARY:Day of German Unity
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261101
SUMMARY:All Saints' Day
DESCRIPTION:Public holiday in Bavaria\\, Saxony
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261108
SUMMARY:Some day
DESCRIPTION:Observance in Bavaria
END:VEVENT
END:VCALENDAR
"""


def test_regional_holidays_are_not_circled():
    assert calendar_module.public_holidays(_parse(REGIONAL_FEED)) == {date(2026, 10, 3)}


@pytest.mark.parametrize("settings, url", [
    ({}, None),
    ({"holidayCalendar": "none", "holidayCalendarURL": "https://example.com/h.ics"}, None),
    ({"holidayCalendar": "EE"}, "https://calendar.google.com/calendar/ical/en.ee%23holiday%40group.v.calendar.google.com/public/basic.ics"),
    ({"holidayCalendar": "US", "holidayCalendarURL": "https://example.com/h.ics"},
     "https://calendar.google.com/calendar/ical/en.usa%23holiday%40group.v.calendar.google.com/public/basic.ics"),
    ({"holidayCalendar": "custom", "holidayCalendarURL": " https://example.com/h.ics "}, "https://example.com/h.ics"),
    ({"holidayCalendar": "custom", "holidayCalendarURL": ""}, None),
    ({"holidayCalendarURL": "https://example.com/h.ics"}, "https://example.com/h.ics"),  # saved before the list
    ({"holidayCalendar": "XX"}, None),
])
def test_holiday_calendar_url(settings, url):
    assert calendar_module.holiday_calendar_url(settings) == url


def test_country_list_in_settings_template():
    from plugins.calendar.holiday_calendars import GOOGLE_HOLIDAY_CALENDARS
    params = Calendar({"id": "calendar"}).generate_settings_template()
    names = [name for _, name in params["holiday_calendars"]]
    assert len(names) == len(GOOGLE_HOLIDAY_CALENDARS) > 200 and names == sorted(names)
    assert params["holiday_calendar_ids"]["EE"] == "ee" and params["holiday_calendar_ids"]["DE"] == "german"


def test_region_adds_its_regional_holidays():
    cal = _parse(REGIONAL_FEED)
    assert calendar_module.public_holidays(cal, "Saxony") == {date(2026, 10, 3), date(2026, 11, 1)}
    assert calendar_module.public_holidays(cal, "Berlin") == {date(2026, 10, 3)}
    # Observances in a region never count; regions come only from public holidays.
    assert calendar_module.holiday_regions(calendar_module.holiday_entries(calendar_module.feed_events(cal))) == ["Bavaria", "Saxony"]


def test_holiday_regions_api(monkeypatch):
    calendar_module._holiday_cache.clear()
    plugin = Calendar({"id": "calendar"})
    urls = []
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: urls.append(url) or _parse(REGIONAL_FEED))
    assert plugin.handle_api("holiday_regions", {"country": "DE"}, "GET") == ["Bavaria", "Saxony"]
    assert urls == [calendar_module.google_holiday_url("DE")]
    assert plugin.handle_api("holiday_regions", {"url": "https://example.com/h.ics"}, "GET") == ["Bavaria", "Saxony"]
    with pytest.raises(ValueError):
        plugin.handle_api("holiday_regions", {"country": "XX"}, "GET")
    with pytest.raises(NotImplementedError):
        plugin.handle_api("other", {}, "GET")

    calendar_module._holiday_cache.clear()
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: (_ for _ in ()).throw(RuntimeError("offline")))
    with pytest.raises(RuntimeError):
        plugin.handle_api("holiday_regions", {"country": "DE"}, "GET")
    calendar_module._holiday_cache.clear()


def test_region_setting_reaches_the_renderer(monkeypatch):
    calendar_module._holiday_cache.clear()
    plugin = Calendar({"id": "calendar"})
    seen = []
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: _parse(REGIONAL_FEED))
    monkeypatch.setattr(calendar_module, "render_calendar",
                        lambda *a, holidays=(), **k: seen.append(set(holidays)) or Image.new("RGB", (8, 8)))
    plugin.generate_image(_plugin_settings(holidayCalendar="DE", holidayRegion="Bavaria"), _device_config())
    assert seen == [{date(2026, 10, 3), date(2026, 11, 1)}]
    calendar_module._holiday_cache.clear()


# --------------------------------------------------------------- holiday names
EN_FEED = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
SUMMARY:Christmas Eve
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
SUMMARY:Some observance
DESCRIPTION:Observance
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261225
SUMMARY:Christmas Day
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261226
SUMMARY:Boxing Day
DESCRIPTION:Public holiday
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261226
SUMMARY:Regional day
DESCRIPTION:Public holiday in Bavaria
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261108
SUMMARY:Father's Day
DESCRIPTION:Observance
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261102
SUMMARY:All Souls' Day
DESCRIPTION:Observance
END:VEVENT
END:VCALENDAR
"""

# Same calendar in another language: other order, other labels.
LOCAL_FEED = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
SUMMARY:Irgendein Gedenktag
DESCRIPTION:Gedenktag
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
SUMMARY:Heiligabend
DESCRIPTION:Gesetzlicher Feiertag
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261225
SUMMARY:1. Weihnachtstag
DESCRIPTION:Gesetzlicher Feiertag
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261226
SUMMARY:Regionaler Tag
DESCRIPTION:Feiertag in Bayern
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261226
SUMMARY:2. Weihnachtstag
DESCRIPTION:Gesetzlicher Feiertag
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261108
SUMMARY:Vatertag
DESCRIPTION:Gedenktag
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261102
SUMMARY:Allerseelen
DESCRIPTION:Gedenktag
END:VEVENT
END:VCALENDAR
"""


def _events(text):
    return calendar_module.feed_events(_parse(text))


def test_localized_names_pair_by_date_skipping_observances():
    pairs = calendar_module.localized_names(_events(EN_FEED), _events(LOCAL_FEED))
    assert pairs[(date(2026, 12, 24), "Christmas Eve")] == "Heiligabend"
    assert pairs[(date(2026, 12, 25), "Christmas Day")] == "1. Weihnachtstag"
    # Two holidays on one day cannot be paired safely: they keep the English names.
    assert (date(2026, 12, 26), "Boxing Day") not in pairs


def test_holiday_names_join_and_translate():
    entries = calendar_module.holiday_entries(_events(EN_FEED))
    pairs = calendar_module.localized_names(_events(EN_FEED), _events(LOCAL_FEED))
    assert calendar_module.holiday_names(entries) == {
        date(2026, 12, 24): "Christmas Eve", date(2026, 12, 25): "Christmas Day", date(2026, 12, 26): "Boxing Day"}
    assert calendar_module.holiday_names(entries, "Bavaria", pairs)[date(2026, 12, 26)] == "Boxing Day / Regional day"
    assert calendar_module.holiday_names(entries, None, pairs)[date(2026, 12, 24)] == "Heiligabend"


@pytest.mark.parametrize("settings, url", [
    ({"holidayCalendar": "DE", "language": "de"}, None),                                  # names off
    ({"holidayCalendar": "DE", "language": "en-gb", "displayHolidayNames": "true"}, None),  # English
    ({"holidayCalendar": "custom", "language": "de", "displayHolidayNames": "true"}, None),
    ({"holidayCalendar": "DE", "language": "de-at", "displayHolidayNames": "true"},
     "https://calendar.google.com/calendar/ical/de.german%23holiday%40group.v.calendar.google.com/public/basic.ics"),
])
def test_holiday_names_url(settings, url):
    assert calendar_module.holiday_names_url(settings) == url


def test_generate_image_passes_localized_names(monkeypatch):
    calendar_module._holiday_cache.clear()
    plugin = Calendar({"id": "calendar"})
    feeds = {calendar_module.google_holiday_url("DE"): EN_FEED,
             calendar_module.google_holiday_url("DE", "de"): LOCAL_FEED}
    seen = []
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: _parse(feeds[url]))
    monkeypatch.setattr(calendar_module, "render_calendar",
                        lambda *a, holidays=(), **k: seen.append(holidays) or Image.new("RGB", (8, 8)))
    plugin.generate_image(_plugin_settings(holidayCalendar="DE", language="de", displayHolidayNames="true"),
                          _device_config())
    assert seen[0][date(2026, 12, 24)] == "Heiligabend"

    # The localized feed failing falls back to the English names.
    calendar_module._holiday_cache.clear()
    del feeds[calendar_module.google_holiday_url("DE", "de")]
    monkeypatch.setattr(plugin, "fetch_calendar", lambda url: _parse(feeds[url]))
    plugin.generate_image(_plugin_settings(holidayCalendar="DE", language="de", displayHolidayNames="true"),
                          _device_config())
    assert seen[1][date(2026, 12, 24)] == "Christmas Eve"
    calendar_module._holiday_cache.clear()


def test_holiday_names_are_drawn_under_the_number():
    holidays = {date(2026, 12, 24): "Jõululaupäev", date(2026, 12, 25): "Esimene jõulupüha"}
    now = TZ.localize(datetime(2026, 12, 3, 12))
    without = render_calendar((800, 480), "wallMonth", [], now, TZ, SETTINGS, "24h", 1,
                              holidays=holidays).convert("L")
    named = render_calendar((800, 480), "wallMonth", [], now, TZ, dict(SETTINGS, displayHolidayNames="true"),
                            "24h", 1, holidays=holidays).convert("L")
    assert without.tobytes() != named.tobytes()
    # Tiny displays skip the names but still render.
    tiny = render_calendar((250, 122), "wallMonth", [], now, TZ, dict(SETTINGS, displayHolidayNames="true"),
                           "24h", 1, holidays=holidays)
    assert tiny.size == (250, 122)


def test_common_remarks_are_stripped_from_names():
    feed = ["A (regional holiday)", "B (regional holiday)", "C (regional holiday)", "Day (special)", "X"]
    names = {date(2026, 1, 1): "A (regional holiday)", date(2026, 1, 2): "Day (special)",
             date(2026, 1, 3): "X / B (regional holiday)"}
    assert calendar_module.strip_common_suffixes(names, feed) == {
        date(2026, 1, 1): "A", date(2026, 1, 2): "Day (special)", date(2026, 1, 3): "X / B"}

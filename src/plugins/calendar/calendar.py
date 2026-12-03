import os
from utils.app_utils import resolve_path, get_font
from plugins.base_plugin.base_plugin import BasePlugin
from plugins.calendar.constants import LOCALE_MAP, FONT_SIZES
from plugins.calendar.calendar_render import render_calendar
from plugins.calendar.holiday_calendars import GOOGLE_HOLIDAY_CALENDARS, google_holiday_url
from PIL import Image, ImageColor, ImageDraw, ImageFont
from io import BytesIO
import logging
import requests
from utils.http_client import get_http_session
from datetime import date, datetime, timedelta
import time
import pytz

logger = logging.getLogger(__name__)

# Google's holiday calendars label each event on the first line of its DESCRIPTION:
# nationwide public holidays ("Public holiday" in the en feeds, "Riigipüha" in et),
# regional ones ("Public holiday in Bavaria") and observances ("Observance",
# "Tähtpäev"), which are working days. Only nationwide public holidays are circled.
PUBLIC_HOLIDAY_LABELS = ("public holiday", "riigipüha")
OBSERVANCE_LABELS = ("observance", "tähtpäev")
HOLIDAY_CACHE_SECONDS = 24 * 3600
HOLIDAY_RETRY_SECONDS = 3600
_holiday_cache = {}  # url -> (fetched_at monotonic, holiday entries)

class Calendar(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        template_params['locale_map'] = LOCALE_MAP
        template_params['holiday_calendars'] = sorted(
            ((code, name) for code, (name, _) in GOOGLE_HOLIDAY_CALENDARS.items()), key=lambda c: c[1])
        template_params['holiday_calendar_ids'] = {code: gid for code, (_, gid) in GOOGLE_HOLIDAY_CALENDARS.items()}
        return template_params

    def generate_image(self, settings, device_config):
        urls = settings.get('calendarURLs[]') or []
        colors = settings.get('calendarColors[]') or []
        colors = list(colors) + ['#007BFF'] * (len(urls) - len(colors))
        calendars = [(url.strip(), color) for url, color in zip(urls, colors) if url and url.strip()]
        view = settings.get("viewMode")

        # Without calendar URLs the plugin shows a plain wall calendar of the current month.
        if not calendars:
            view = "wallMonth"
        elif not view:
            raise RuntimeError("View is required")
        elif view not in ["timeGridDay", "timeGridWeek", "dayGrid", "dayGridMonth", "listMonth"]:
            raise RuntimeError("Invalid view")

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]
        
        timezone = device_config.get_config("timezone", default="America/New_York")
        time_format = device_config.get_config("time_format", default="12h")
        tz = pytz.timezone(timezone)

        current_dt = datetime.now(tz)
        holidays = set()
        holiday_url = holiday_calendar_url(settings)
        if view == "wallMonth" and holiday_url:
            holidays = self.get_holidays(holiday_url, (settings.get("holidayRegion") or "").strip() or None)
        events = []
        if calendars:
            start, end = self.get_view_range(view, current_dt, settings)
            logger.debug(f"Fetching events for {start} --> [{current_dt}] --> {end}")
            calendar_urls, calendar_colors = zip(*calendars)
            events = self.fetch_ics_events(calendar_urls, calendar_colors, tz, start, end)
            if not events:
                logger.warning("No events found for ics url")

        if view == 'timeGridWeek' and settings.get("displayPreviousDays") != "true":
            view = 'timeGrid'

        return render_calendar(dimensions, view, events, current_dt, tz, settings, time_format,
                               FONT_SIZES.get(settings.get("fontSize", "normal"), 1), holidays=holidays)

    def handle_api(self, action, args, method):
        """GET holiday_regions?country=XX (or ?url=...): regions the feed names."""
        if action != "holiday_regions" or method != "GET":
            raise NotImplementedError(action)
        url = holiday_calendar_url({"holidayCalendar": args.get("country") or "custom",
                                    "holidayCalendarURL": args.get("url")})
        if not url:
            raise ValueError("Unknown holiday calendar")
        return holiday_regions(self.get_holiday_entries(url, strict=True))

    def get_holidays(self, url, region=None):
        """Public holiday dates of a holiday calendar feed (nationwide plus `region`'s).

        A failed fetch draws the wall calendar without circles instead of failing.
        """
        return holiday_dates(self.get_holiday_entries(url), region)

    def get_holiday_entries(self, url, strict=False):
        """The feed's holiday entries (see holiday_entries), cached for a day.

        A failed fetch keeps the last good entries (retried after an hour) or returns
        none; with strict=True it raises RuntimeError when there are none.
        """
        now = time.monotonic()
        cached = _holiday_cache.get(url)
        if cached and now - cached[0] < HOLIDAY_CACHE_SECONDS:
            return cached[1]
        try:
            entries = holiday_entries(self.fetch_calendar(url))
        except Exception as e:
            logger.warning(f"Holiday calendar unavailable: {e}")
            if strict and not cached:
                raise RuntimeError(f"Holiday calendar unavailable: {e}")
            entries = cached[1] if cached else []
            _holiday_cache[url] = (now - HOLIDAY_CACHE_SECONDS + HOLIDAY_RETRY_SECONDS, entries)
            return entries
        _holiday_cache[url] = (now, entries)
        return entries

    def fetch_ics_events(self, calendar_urls, colors, tz, start_range, end_range):
        parsed_events = []

        for calendar_url, color in zip(calendar_urls, colors):
            import recurring_ical_events  # loaded lazily to speed up startup
            cal = self.fetch_calendar(calendar_url)
            events = recurring_ical_events.of(cal).between(start_range, end_range)
            contrast_color = self.get_contrast_color(color)

            for event in events:
                start, end, all_day = self.parse_data_points(event, tz)
                parsed_event = {
                    "title": str(event.get("summary")),
                    "start": start,
                    "backgroundColor": color,
                    "textColor": contrast_color,
                    "allDay": all_day
                }
                if end:
                    parsed_event['end'] = end

                parsed_events.append(parsed_event)

        return parsed_events
    
    def get_view_range(self, view, current_dt, settings):
        start = datetime(current_dt.year, current_dt.month, current_dt.day)
        if view == "timeGridDay":
            end = start + timedelta(days=1)
        elif view == "timeGridWeek":
            if settings.get("displayPreviousDays") == "true":
                week_start_day = int(settings.get("weekStartDay", 1))
                python_week_start = (week_start_day - 1) % 7
                offset = (current_dt.weekday() - python_week_start) % 7
                start = current_dt - timedelta(days=offset)
                start = datetime(start.year, start.month, start.day)
            end = start + timedelta(days=7)
        elif view == "dayGrid":
            start = current_dt - timedelta(weeks=1)
            end = current_dt + timedelta(weeks=int(settings.get("displayWeeks") or 4))
        elif view == "dayGridMonth":
            start = datetime(current_dt.year, current_dt.month, 1) - timedelta(weeks=1)
            end = datetime(current_dt.year, current_dt.month, 1) + timedelta(weeks=6)
        elif view == "listMonth":
            end = start + timedelta(weeks=5)
        return start, end
        
    def parse_data_points(self, event, tz):
        all_day = False
        dtstart = event.decoded("dtstart")
        if isinstance(dtstart, datetime):
            start = dtstart.astimezone(tz).isoformat()
        else:
            start = dtstart.isoformat()
            all_day = True

        end = None
        if "dtend" in event:
            dtend = event.decoded("dtend")
            if isinstance(dtend, datetime):
                end = dtend.astimezone(tz).isoformat()
            else:
                end = dtend.isoformat()
        elif "duration" in event:
            duration = event.decoded("duration")
            end = (dtstart + duration).isoformat()
        return start, end, all_day

    def fetch_calendar(self, calendar_url):
        # workaround for webcal urls
        if calendar_url.startswith("webcal://"):
            calendar_url = calendar_url.replace("webcal://", "https://")
        try:
            response = get_http_session().get(calendar_url, timeout=30)
            response.raise_for_status()
            import icalendar  # loaded lazily to speed up startup
            return icalendar.Calendar.from_ical(response.text)
        except Exception as e:
            raise RuntimeError(f"Failed to fetch iCalendar url: {str(e)}")

    def get_contrast_color(self, color):
        """
        Returns '#000000' (black) or '#ffffff' (white) depending on the contrast
        against the given color.
        """
        r, g, b = ImageColor.getrgb(color)
        # YIQ formula to estimate brightness
        yiq = (r * 299 + g * 587 + b * 114) / 1000

        return '#000000' if yiq >= 150 else '#ffffff'


def holiday_calendar_url(settings):
    """The holiday feed to use: a country's Google calendar, a custom URL, or None.

    Settings saved before the country list (only holidayCalendarURL) keep working.
    """
    choice = (settings.get("holidayCalendar") or "").strip()
    url = (settings.get("holidayCalendarURL") or "").strip()
    if choice == "none":
        return None
    if choice and choice != "custom":
        return google_holiday_url(choice)
    return url or None


def _label(event):
    """First line of the description ("Public holiday", "Public holiday in Bavaria, Saxony")."""
    return str(event.get("description") or "").strip().split("\n", 1)[0].strip()


def _kind(label):
    """(kind, regions) of a label: kind is "public", "observance" or None (unlabelled);
    regions is None for a nationwide label, else the regions it names."""
    lower = label.lower()
    for kind, labels in (("public", PUBLIC_HOLIDAY_LABELS), ("observance", OBSERVANCE_LABELS)):
        for name in labels:
            if lower == name:
                return kind, None
            if lower.startswith(name + " in "):
                regions = label[len(name) + 4:]
                return kind, frozenset(r.strip() for r in regions.split(",") if r.strip())
    return None, None


def holiday_entries(cal):
    """[(date, regions)] of the public holidays in a parsed holiday calendar.

    regions is None for a nationwide holiday, else the set of regions that observe
    it (Google labels those "Public holiday in Alberta, British Columbia, ...").
    Observances are left out. A feed without Google's labels (no event carries one)
    is taken as a list of holidays, so every all-day event counts as nationwide.
    Multi-day events give one entry per day.
    """
    events = [e for e in cal.walk("VEVENT")
              if "dtstart" in e and not isinstance(e.decoded("dtstart"), datetime)]
    kinds = [_kind(_label(e)) for e in events]
    labelled = any(kind for kind, _ in kinds)
    entries = []
    for event, (kind, regions) in zip(events, kinds):
        if labelled and kind != "public":
            continue
        start = event.decoded("dtstart")
        end = event.decoded("dtend") if "dtend" in event else start + timedelta(days=1)
        if isinstance(end, datetime) or end <= start:
            end = start + timedelta(days=1)
        day = start
        while day < end:
            entries.append((day, regions))
            day += timedelta(days=1)
    return entries


def holiday_dates(entries, region=None):
    """Dates of the nationwide holidays, plus those of `region` when given."""
    return {day for day, regions in entries if regions is None or (region and region in regions)}


def holiday_regions(entries):
    """Sorted names of the regions with regional holidays."""
    return sorted({r for _, regions in entries if regions for r in regions}, key=str.lower)


def public_holidays(cal, region=None):
    """Dates of the public holidays in a parsed holiday calendar (see holiday_entries)."""
    return holiday_dates(holiday_entries(cal), region)

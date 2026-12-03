import os
from utils.app_utils import resolve_path, get_font
from plugins.base_plugin.base_plugin import BasePlugin
from plugins.calendar.constants import LOCALE_MAP, FONT_SIZES
from plugins.calendar.calendar_render import render_calendar
from PIL import Image, ImageColor, ImageDraw, ImageFont
from io import BytesIO
import logging
import requests
from utils.http_client import get_http_session
from datetime import date, datetime, timedelta
import time
import pytz

logger = logging.getLogger(__name__)

# Google's holiday calendars label each event in its DESCRIPTION: public holidays
# ("Riigipüha" in the et feeds, "Public holiday" in the en feeds) and observances
# ("Tähtpäev" / "Observance"), which are working days. Only public holidays are circled.
PUBLIC_HOLIDAY_LABELS = ("riigipüha", "public holiday")
OBSERVANCE_LABELS = ("tähtpäev", "observance")
HOLIDAY_CACHE_SECONDS = 24 * 3600
HOLIDAY_RETRY_SECONDS = 3600
_holiday_cache = {}  # url -> (fetched_at monotonic, set of dates)

class Calendar(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        template_params['locale_map'] = LOCALE_MAP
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
        holiday_url = (settings.get("holidayCalendarURL") or "").strip()
        if view == "wallMonth" and holiday_url:
            holidays = self.get_holidays(holiday_url)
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

    def get_holidays(self, url):
        """Public holiday dates from a holiday calendar feed, cached for a day.

        A failed fetch keeps the last good dates (retried after an hour) or, without
        any, returns no holidays: the wall calendar is still drawn, just without circles.
        """
        now = time.monotonic()
        cached = _holiday_cache.get(url)
        if cached and now - cached[0] < HOLIDAY_CACHE_SECONDS:
            return cached[1]
        try:
            dates = public_holidays(self.fetch_calendar(url))
        except Exception as e:
            logger.warning(f"Holiday calendar unavailable: {e}")
            dates = cached[1] if cached else set()
            _holiday_cache[url] = (now - HOLIDAY_CACHE_SECONDS + HOLIDAY_RETRY_SECONDS, dates)
            return dates
        _holiday_cache[url] = (now, dates)
        return dates
    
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


def _label(event):
    return str(event.get("description") or "").strip().lower()


def public_holidays(cal):
    """Dates of the public holidays in a parsed holiday calendar.

    All-day events labelled as public holidays (see PUBLIC_HOLIDAY_LABELS) count.
    A feed without Google's labels (no event carries one) is taken as a list of
    holidays, so every all-day event counts. Multi-day events cover each day.
    """
    events = [e for e in cal.walk("VEVENT")
              if "dtstart" in e and not isinstance(e.decoded("dtstart"), datetime)]
    labelled = any(_label(e).startswith(PUBLIC_HOLIDAY_LABELS + OBSERVANCE_LABELS) for e in events)
    dates = set()
    for event in events:
        if labelled and not _label(event).startswith(PUBLIC_HOLIDAY_LABELS):
            continue
        start = event.decoded("dtstart")
        end = event.decoded("dtend") if "dtend" in event else start + timedelta(days=1)
        if isinstance(end, datetime) or end <= start:
            end = start + timedelta(days=1)
        day = start
        while day < end:
            dates.add(day)
            day += timedelta(days=1)
    return dates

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
import re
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
_holiday_cache = {}  # url -> (fetched_at monotonic, [FeedEvent])


class FeedEvent(tuple):
    """One day of an all-day event of a holiday feed: (day, label, name)."""
    __slots__ = ()

    def __new__(cls, day, label, name):
        return super().__new__(cls, (day, label, name))

    day = property(lambda self: self[0])
    label = property(lambda self: self[1])
    name = property(lambda self: self[2])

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
        holidays = {}
        holiday_url = holiday_calendar_url(settings)
        if view == "wallMonth" and holiday_url:
            holidays = self.get_holidays(holiday_url, (settings.get("holidayRegion") or "").strip() or None,
                                         names_url=holiday_names_url(settings))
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
        return holiday_regions(holiday_entries(self.get_feed_events(url, strict=True)))

    def get_holidays(self, url, region=None, names_url=None):
        """{date: name} of a holiday feed's public holidays (nationwide plus `region`'s).

        Names come from the feed at names_url when given (the same calendar in
        another language), else from the feed itself. A failed fetch draws the wall
        calendar without circles (or with the feed's own names) instead of failing.
        """
        events = self.get_feed_events(url)
        localized = self.get_feed_events(names_url) if names_url else []
        translations = localized_names(events, localized) if localized else {}
        names = holiday_names(holiday_entries(events), region, translations)
        return strip_common_suffixes(names, [e.name for e in events + localized])

    def get_feed_events(self, url, strict=False):
        """The feed's events (see feed_events), cached for a day.

        A failed fetch keeps the last good events (retried after an hour) or returns
        none; with strict=True it raises RuntimeError when there are none.
        """
        now = time.monotonic()
        cached = _holiday_cache.get(url)
        if cached and now - cached[0] < HOLIDAY_CACHE_SECONDS:
            return cached[1]
        try:
            events = feed_events(self.fetch_calendar(url))
        except Exception as e:
            logger.warning(f"Holiday calendar unavailable: {e}")
            if strict and not cached:
                raise RuntimeError(f"Holiday calendar unavailable: {e}")
            events = cached[1] if cached else []
            _holiday_cache[url] = (now - HOLIDAY_CACHE_SECONDS + HOLIDAY_RETRY_SECONDS, events)
            return events
        _holiday_cache[url] = (now, events)
        return events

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


def holiday_names_url(settings):
    """The country's Google holiday feed in the calendar's language, for the holiday
    names; None when names are off, the language is English or the feed is custom."""
    if settings.get("displayHolidayNames") != "true":
        return None
    choice = (settings.get("holidayCalendar") or "").strip()
    language = (settings.get("language") or "en").split("-")[0].lower()
    if language == "en" or choice in ("", "none", "custom"):
        return None
    return google_holiday_url(choice, language)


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


def feed_events(cal):
    """[FeedEvent] of the all-day events of a parsed calendar, one per day they cover.

    label is the first line of the description ("Public holiday", "Public holiday in
    Bavaria, Saxony", "Observance"); name is the summary.
    """
    events = []
    for event in cal.walk("VEVENT"):
        if "dtstart" not in event:
            continue
        start = event.decoded("dtstart")
        if isinstance(start, datetime):
            continue
        end = event.decoded("dtend") if "dtend" in event else start + timedelta(days=1)
        if isinstance(end, datetime) or end <= start:
            end = start + timedelta(days=1)
        label = str(event.get("description") or "").strip().split("\n", 1)[0].strip()
        name = str(event.get("summary") or "").strip()
        day = start
        while day < end:
            events.append(FeedEvent(day, label, name))
            day += timedelta(days=1)
    return events


def holiday_entries(events):
    """[(date, regions, name)] of the public holidays among a feed's events.

    regions is None for a nationwide holiday, else the set of regions that observe
    it (Google labels those "Public holiday in Alberta, British Columbia, ...").
    Observances are left out. A feed without Google's labels (no event carries one)
    is taken as a list of holidays, so every all-day event counts as nationwide.
    """
    kinds = [_kind(e.label) for e in events]
    labelled = any(kind for kind, _ in kinds)
    return [(e.day, regions, e.name) for e, (kind, regions) in zip(events, kinds)
            if not labelled or kind == "public"]


def _shown(entries, region):
    return [(day, name) for day, regions, name in entries
            if regions is None or (region and region in regions)]


def holiday_dates(entries, region=None):
    """Dates of the nationwide holidays, plus those of `region` when given."""
    return {day for day, _ in _shown(entries, region)}


def holiday_names(entries, region=None, translations=None):
    """{date: name} of the holidays holiday_dates shows; several on a day are joined
    with " / ". translations maps (date, name) to the name to show instead."""
    names = {}
    for day, name in _shown(entries, region):
        name = (translations or {}).get((day, name), name)
        names.setdefault(day, [])
        if name and name not in names[day]:
            names[day].append(name)
    return {day: " / ".join(n) for day, n in names.items()}


def localized_names(events, localized):
    """{(date, name): localized name} for the public holidays of `events`, taken
    from the same Google calendar in another language (`localized`).

    The feeds' event ids and orders differ, so holidays are paired by date: the
    localized feed's observance label is learned from days with a single
    observance, and a holiday is paired only when it is the one non-observance
    event of its day in both feeds. Unpaired holidays keep their English name.
    """
    by_day, loc_by_day = {}, {}
    for e in events:
        by_day.setdefault(e.day, []).append(e)
    for e in localized:
        loc_by_day.setdefault(e.day, []).append(e)

    votes = {}
    for day, day_events in by_day.items():
        loc = loc_by_day.get(day, [])
        if len(day_events) == 1 and len(loc) == 1 and _kind(day_events[0].label) == ("observance", None):
            votes[loc[0].label] = votes.get(loc[0].label, 0) + 1
    observance = max(votes, key=votes.get) if votes else None

    def is_observance(label):
        return observance is not None and (label == observance or label.startswith(observance + " "))

    pairs = {}
    for day, day_events in by_day.items():
        public = [e for e in day_events if _kind(e.label)[0] == "public"]
        if observance is None:
            others = [e for e in day_events if e not in public]
            candidates = loc_by_day.get(day, []) if not others else []
        else:
            candidates = [e for e in loc_by_day.get(day, []) if not is_observance(e.label)]
        if len(public) == 1 and len(candidates) == 1 and candidates[0].name:
            pairs[(day, public[0].name)] = candidates[0].name
    return pairs


def strip_common_suffixes(names, feed_names, min_count=3):
    """Drop trailing remarks that a feed repeats on many names, such as
    "(regional holiday)" or "(regionaler Feiertag)": they only take space on screen.

    A trailing "(...)" counts as such a remark when at least min_count different
    names of the feed end with it.
    """
    endings = {}
    for name in set(feed_names):
        match = re.match(r"^(.+?)\s*(\([^()]*\))$", name)
        if match:
            endings.setdefault(match.group(2), set()).add(match.group(1))
    common = {ending for ending, bases in endings.items() if len(bases) >= min_count}

    def strip(name):
        parts = []
        for part in name.split(" / "):
            match = re.match(r"^(.+?)\s*(\([^()]*\))$", part)
            parts.append(match.group(1) if match and match.group(2) in common else part)
        return " / ".join(dict.fromkeys(parts))

    return {day: strip(name) for day, name in names.items()}


def holiday_regions(entries):
    """Sorted names of the regions with regional holidays."""
    return sorted({r for _, regions, _ in entries if regions for r in regions}, key=str.lower)


def public_holidays(cal, region=None):
    """Dates of the public holidays in a parsed holiday calendar (see holiday_entries)."""
    return holiday_dates(holiday_entries(feed_events(cal)), region)

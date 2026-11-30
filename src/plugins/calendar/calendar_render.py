"""Pillow rendering of the calendar plugin (replaces the FullCalendar template).

Supported views (same names as the FullCalendar views used before):
  dayGridMonth  - month grid
  dayGrid       - N week grid starting with the current week
  timeGridDay   - today's time grid
  timeGridWeek  - week containing today (displayPreviousDays) ...
  timeGrid      - ... or 7 days starting today
  listMonth     - agenda list from today to the end of the month
  wallMonth     - event-free wall calendar of the current month (no calendar URLs)

Day and month names are localized with Babel when it is installed; otherwise
English names are used.
"""

import logging
from datetime import date, datetime, time, timedelta

from utils.pil_render import PluginCanvas, line_height, mix, parse_color

logger = logging.getLogger(__name__)

BASE_FONT = 16  # FullCalendar's default 1em
NEUTRAL_BG = (208, 208, 208)


# --------------------------------------------------------------------- locale
class Locale:
    """Localized date names via Babel, falling back to English."""

    def __init__(self, language):
        self.dates = None
        self.locale = None
        try:
            from babel import Locale as BabelLocale
            import babel.dates
            self.locale = BabelLocale.parse((language or "en").replace("-", "_"))
            self.dates = babel.dates
        except Exception as e:  # babel missing or unknown locale
            logger.debug(f"Babel unavailable for '{language}', using English names: {e}")

    def _fmt(self, value, skeleton, fallback):
        if self.dates:
            try:
                return self.dates.format_skeleton(skeleton, value, locale=self.locale)
            except Exception:
                pass
        return value.strftime(fallback)

    def _pattern(self, value, pattern, fallback):
        if self.dates:
            try:
                return self.dates.format_date(value, pattern, locale=self.locale)
            except Exception:
                pass
        return value.strftime(fallback)

    def weekday_short(self, d):
        return self._pattern(d, "EEE", "%a")

    def weekday_long(self, d):
        return self._pattern(d, "EEEE", "%A")

    def month_year(self, d):
        return self._fmt(d, "yMMMM", "%B %Y")

    def month_day(self, d):
        return self._fmt(d, "MMMMd", "%B %-d")

    def long_date(self, d):
        if self.dates:
            try:
                return self.dates.format_date(d, "long", locale=self.locale)
            except Exception:
                pass
        return d.strftime("%B %-d, %Y")

    def week_header(self, d):
        # FullCalendar: weekday short + numeric month/day, commas omitted
        return self._fmt(d, "EEEMd", "%a %-m/%-d").replace(",", "")

    def range_title(self, start, end):
        """Title for a date range (end inclusive), e.g. 'Nov 23 – 29, 2026'."""
        if self.dates:
            try:
                return self.dates.format_interval(start, end, "yMMMd", locale=self.locale)
            except Exception:
                pass
        if start.year != end.year:
            return f"{start.strftime('%b %-d, %Y')} – {end.strftime('%b %-d, %Y')}"
        if start.month != end.month:
            return f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
        return f"{start.strftime('%b %-d')} – {end.strftime('%-d, %Y')}"


# --------------------------------------------------------------------- events
class Event:
    def __init__(self, raw, tz):
        self.title = raw.get("title") or ""
        self.bg = parse_color(raw.get("backgroundColor"), (0, 123, 255))
        self.fg = parse_color(raw.get("textColor"), (255, 255, 255))
        self.all_day = bool(raw.get("allDay"))
        start, end = raw.get("start"), raw.get("end")
        if self.all_day:
            self.start = date.fromisoformat(start[:10])
            self.end = date.fromisoformat(end[:10]) if end else self.start + timedelta(days=1)
            if self.end <= self.start:
                self.end = self.start + timedelta(days=1)
        else:
            self.start = datetime.fromisoformat(start).astimezone(tz)
            self.end = datetime.fromisoformat(end).astimezone(tz) if end else self.start + timedelta(hours=1)
            if self.end < self.start:
                self.end = self.start

    @property
    def first_day(self):
        return self.start if self.all_day else self.start.date()

    @property
    def last_day(self):
        """Last calendar day the event occupies (inclusive)."""
        if self.all_day:
            return self.end - timedelta(days=1)
        end = self.end - timedelta(microseconds=1) if self.end > self.start else self.end
        return end.date()

    @property
    def is_bar(self):
        """Rendered as a filled bar in day grids (all-day or multi-day)."""
        return self.all_day or self.last_day > self.first_day

    def sort_key(self):
        start = datetime.combine(self.first_day, time.min) if self.all_day else self.start.replace(tzinfo=None)
        duration = (self.last_day - self.first_day).days
        return (self.first_day, not self.is_bar, -duration, start, self.title)


def format_time(dt, h12):
    if h12:
        hour = dt.hour % 12 or 12
        suffix = "am" if dt.hour < 12 else "pm"
        return f"{hour}{suffix}" if dt.minute == 0 else f"{hour}:{dt.minute:02d}{suffix}"
    return f"{dt.hour:02d}:{dt.minute:02d}"


# --------------------------------------------------------------------- renderer
class CalendarRenderer:
    def __init__(self, dimensions, view, raw_events, now, tz, settings, time_format, font_scale):
        self.view = view
        self.settings = settings
        self.now = now
        self.today = now.date()
        self.h12 = time_format == "12h"
        self.scale = font_scale or 1
        self.locale = Locale(settings.get("language") or "en")
        self.events = sorted((Event(e, tz) for e in raw_events), key=Event.sort_key)
        self.c = PluginCanvas(dimensions, settings)
        self.color = self.c.text_color
        self.muted = mix(self.c.text_color, self.c.background, 0.7)
        self.show_times = settings.get("displayEventTime") == "true"
        self.weekends = settings.get("displayWeekends") == "true"
        try:
            self.first_day = int(settings.get("weekStartDay") or 0)  # FullCalendar: 0 = Sunday
        except ValueError:
            self.first_day = 0

        self.font = self.c.font(BASE_FONT * self.scale)
        self.bold = self.c.font(BASE_FONT * self.scale, "bold")
        self.small = self.c.font(BASE_FONT * 0.85 * self.scale)
        self.small_bold = self.c.font(BASE_FONT * 0.85 * self.scale, "bold")
        self.title_font = self.c.font(BASE_FONT * 1.75 * self.scale, "bold")

    # ------------------------------------------------------------- helpers
    def week_start(self, d):
        """Start of the week containing d, honouring firstDay (0 = Sunday)."""
        fc_weekday = (d.weekday() + 1) % 7  # python Mon=0 -> FullCalendar Sun=0
        return d - timedelta(days=(fc_weekday - self.first_day) % 7)

    def visible(self, d):
        return self.weekends or d.weekday() < 5

    def clip(self, text, font, width):
        return self.c.truncate(text, font, max(0, width)) if width > 0 else ""

    def cut(self, text, font, width):
        """Clip text to width without an ellipsis (like overflow: hidden)."""
        if self.c.text_size(text, font)[0] <= width:
            return text
        while text and self.c.text_size(text, font)[0] > width:
            text = text[:-1]
        return text

    def draw_title(self, text):
        y = self.c.box[1]
        if self.settings.get("displayTitle") != "true":
            return y
        return self.c.centered_text(y, text, self.title_font, 1.5)

    # ------------------------------------------------------------- render
    def render(self):
        if self.view == "wallMonth":
            self.render_wall_month()
        elif self.view in ("dayGridMonth", "dayGrid"):
            self.render_day_grid()
        elif self.view in ("timeGridDay", "timeGridWeek", "timeGrid"):
            self.render_time_grid()
        else:
            self.render_list()
        return self.c.image

    # ------------------------------------------------------------- wall month
    def render_wall_month(self):
        """Plain wall calendar: large day numbers, today inverted in a rounded square."""
        c = self.c
        first = self.today.replace(day=1)
        next_month = (first + timedelta(days=32)).replace(day=1)
        start = self.week_start(first)
        n_weeks = ((next_month - start).days + 6) // 7

        x0, y0, x1, y1 = c.box
        if self.settings.get("displayTitle") == "true":
            title_font = c.fit_font(self.locale.month_year(first), x1 - x0, (y1 - y0) * 0.11, "bold",
                                    max_size=BASE_FONT * 2.5 * self.scale)
            y0 = c.centered_text(y0, self.locale.month_year(first), title_font, 1.4)

        week_days = [start + timedelta(days=i) for i in range(7)]
        columns = [i for i, d in enumerate(week_days) if self.visible(d)]
        col_w = (x1 - x0) / len(columns)
        # Week rows with at least one shown day of this month (hidden weekends can empty a row).
        weeks = [[start + timedelta(days=w * 7 + di) for di in columns] for w in range(n_weeks)]
        weeks = [days for days in weeks if any(d.month == first.month for d in days)]
        n_weeks = len(weeks)

        def weight(d):
            return "bold" if d.weekday() >= 5 else "normal"

        # weekday names
        header_h = (y1 - y0) / (n_weeks + 1) * 0.6
        header_size = min(header_h * 0.55, col_w * 0.3) * self.scale
        for ci, di in enumerate(columns):
            d = week_days[di]
            font = c.font(header_size, weight(d))
            name = self.clip(self.locale.weekday_short(d), font, col_w - 4)
            c.line(x0 + col_w * (ci + 0.5), y0, name, font, header_h / max(1, font.size), align="center")
        y0 += header_h
        c.draw.line((x0, y0, x1, y0), fill=self.color, width=1)

        # day numbers
        row_h = (y1 - y0) / n_weeks
        side = min(col_w, row_h) * 0.85
        num_size = min(side * 0.55 * self.scale, side * 0.75)  # stays inside the today square
        for w, days in enumerate(weeks):
            for ci, d in enumerate(days):
                if d.month != first.month:
                    continue
                cx = x0 + col_w * (ci + 0.5)
                cy = y0 + row_h * (w + 0.5)
                fill = self.color
                if d == self.today:
                    half = side / 2
                    c.draw.rounded_rectangle((cx - half, cy - half, cx + half, cy + half),
                                             radius=side * 0.2, fill=self.color)
                    fill = c.background
                c.text((cx, cy), str(d.day), c.font(num_size, weight(d)), fill=fill, anchor="mm")

    # ------------------------------------------------------------- day grid
    def render_day_grid(self):
        c = self.c
        if self.view == "dayGridMonth":
            first = self.today.replace(day=1)
            next_month = (first + timedelta(days=32)).replace(day=1)
            start = self.week_start(first)
            end = self.week_start(next_month - timedelta(days=1)) + timedelta(days=7)
            title = self.locale.month_year(first)
        else:
            try:
                weeks = max(1, int(self.settings.get("displayWeeks") or 4))
            except ValueError:
                weeks = 4
            start = self.week_start(self.today)
            end = start + timedelta(weeks=weeks)
            title = self.locale.range_title(start, end - timedelta(days=1))

        y = self.draw_title(title)
        x0, x1, y1 = c.box[0], c.box[2], c.box[3]
        week_days = [start + timedelta(days=i) for i in range(7)]
        columns = [i for i, d in enumerate(week_days) if self.visible(d)]
        col_w = (x1 - x0) / len(columns)

        # column headers
        header_h = line_height(self.bold, 1.6)
        for ci, di in enumerate(columns):
            c.line(x0 + col_w * (ci + 0.5), y, self.locale.weekday_short(week_days[di]), self.bold, 1.6,
                   align="center")
        y += header_h

        n_weeks = (end - start).days // 7
        num_h = line_height(self.font, 1.5)
        ev_h = line_height(self.small, 1.5) + 3
        weeks = [[start + timedelta(days=w * 7 + di) for di in columns] for w in range(n_weeks)]
        layouts = [self.layout_week_events(days) for days in weeks]
        heights = self.week_row_heights(layouts, y1 - y, num_h, ev_h)

        ry = y
        for w, days in enumerate(weeks):
            row_h = heights[w]
            max_levels = max(0, int((row_h - num_h - 2) // ev_h))
            c.draw.line((x0, ry, x1, ry), fill=self.color, width=1)
            for ci, d in enumerate(days):
                cx0 = x0 + ci * col_w
                if ci > 0:
                    c.draw.line((cx0, ry, cx0, ry + row_h), fill=self.color, width=1)
                other_month = self.view == "dayGridMonth" and d.month != self.today.month
                if self.view == "dayGrid" and (d.day == 1 or (w == 0 and ci == 0)):
                    label = self.locale.month_day(d)
                    c.line(cx0 + 4, ry + 2, self.clip(label, self.bold, col_w - 8), self.bold, 1.5)
                else:
                    c.line(cx0 + col_w - 4, ry + 2, str(d.day), self.font, 1.5, align="right",
                           fill=self.muted if other_month else self.color)
                if d == self.today and row_h > 4:
                    c.draw.rectangle((cx0 + 1, ry + 1, cx0 + col_w - 1, ry + row_h - 1),
                                     outline=self.color, width=2)
            self.draw_week_events(layouts[w], x0, col_w, ry + num_h + 2, ev_h, max_levels)
            ry += row_h
        c.draw.line((x0, y1, x1, y1), fill=self.color, width=1)

    @staticmethod
    def week_row_heights(layouts, available, num_h, ev_h):
        """Row heights like FullCalendar: busy weeks grow, quiet weeks shrink."""
        n = len(layouts)
        floor = num_h + 6  # day number only
        if available <= floor * n:  # tiny screens: plain even split
            return [max(1, available / n)] * n
        need = [floor + ev_h * (max([lv for *_, lv in placed] + [-1]) + 1) for placed, _ in layouts]
        total = sum(need)
        if total <= available:
            # every event fits: share the remaining space evenly
            extra = (available - total) / n
            return [h + extra for h in need]
        # not everything fits: keep the day number row, scale the event space
        room = available - floor * n
        excess = total - floor * n
        return [floor + (h - floor) * room / excess for h in need]

    def layout_week_events(self, days):
        """Assign events of one week row to levels; returns (placed, occupied)."""
        index = {d: i for i, d in enumerate(days)}
        first, last = days[0], days[-1]
        placed = []  # (event, col_start, col_end, level)
        occupied = [set() for _ in days]

        for ev in self.events:
            if ev.last_day < first or ev.first_day > last:
                continue
            cols = [index[d] for d in (ev.first_day + timedelta(days=i)
                                       for i in range((ev.last_day - ev.first_day).days + 1)) if d in index]
            if not cols:
                continue
            cs, ce = min(cols), max(cols)
            level = 0
            while any(level in occupied[ci] for ci in range(cs, ce + 1)):
                level += 1
            for ci in range(cs, ce + 1):
                occupied[ci].add(level)
            placed.append((ev, cs, ce, level))
        return placed, occupied

    def draw_week_events(self, layout, x0, col_w, top, ev_h, max_levels):
        c = self.c
        placed, occupied = layout
        hidden = [0] * len(occupied)
        for ci in range(len(occupied)):
            if len(occupied[ci]) > max_levels:
                hidden[ci] = sum(1 for _, cs, ce, lv in placed if cs <= ci <= ce and lv >= max_levels - 1)

        for ev, cs, ce, level in placed:
            limit = max_levels - 1 if any(hidden[ci] for ci in range(cs, ce + 1)) else max_levels
            if level >= limit:
                continue
            ey = top + level * ev_h
            ex0, ex1 = x0 + cs * col_w + 2, x0 + (ce + 1) * col_w - 2
            if ev.is_bar:
                c.draw.rectangle((ex0, ey, ex1, ey + ev_h - 3), fill=ev.bg, outline=self.color, width=1)
                text = ev.title
                if not ev.all_day and self.show_times:
                    text = f"{format_time(ev.start, self.h12)} {text}"
                c.line(ex0 + 3, ey - 1, self.cut(text, self.small, ex1 - ex0 - 6), self.small, 1.5, fill=ev.fg)
            else:
                r = self.small.size * 0.3
                cy = ey + (ev_h - 3) / 2
                c.draw.ellipse((ex0 + 3, cy - r, ex0 + 3 + 2 * r, cy + r), fill=ev.bg)
                text = ev.title
                if self.show_times:
                    text = f"{format_time(ev.start, self.h12)} {text}"
                tx = ex0 + 3 + 2 * r + 4
                c.line(tx, ey - 1, self.cut(text, self.small_bold, ex1 - tx), self.small_bold, 1.5)

        for ci, count in enumerate(hidden):
            if count:
                ey = top + (max_levels - 1) * ev_h
                c.line(x0 + ci * col_w + 5, ey - 1, f"+{count} more", self.small_bold, 1.5)

    # ------------------------------------------------------------- time grid
    def render_time_grid(self):
        c = self.c
        if self.view == "timeGridDay":
            days = [self.today]
            title = self.locale.long_date(self.today)
        else:
            start = self.week_start(self.today) if self.view == "timeGridWeek" else self.today
            days = [start + timedelta(days=i) for i in range(7)]
            title = self.locale.range_title(days[0], days[-1])
        days = [d for d in days if self.visible(d)] or days[:1]

        try:
            slot_min = max(0, min(23, int(self.settings.get("startTimeInterval") or 0)))
            slot_max = max(slot_min + 1, min(24, int(self.settings.get("endTimeInterval") or 24)))
        except ValueError:
            slot_min, slot_max = 0, 24

        y = self.draw_title(title)
        x0, x1, y1 = c.box[0], c.box[2], c.box[3]
        axis_labels = [format_time(datetime.combine(self.today, time(h % 24)), self.h12)
                       for h in range(slot_min, slot_max)]
        axis_w = max([c.text_size(l, self.font)[0] for l in axis_labels] + [c.text_size("all-day", self.font)[0]]) + 10
        gx0 = x0 + axis_w
        col_w = (x1 - gx0) / len(days)

        # headers
        header_h = line_height(self.bold, 1.7)
        for i, d in enumerate(days):
            label = self.locale.weekday_long(d) if self.view == "timeGridDay" else self.locale.week_header(d)
            hx = gx0 + col_w * i
            c.line(hx + col_w / 2, y, self.clip(label, self.bold, col_w - 6), self.bold, 1.7, align="center")
            if d == self.today and self.view != "timeGridDay":
                c.draw.rectangle((hx + 1, y + 1, hx + col_w - 1, y + header_h - 1), outline=self.color, width=2)
        y += header_h

        # all-day row
        ev_h = line_height(self.small, 1.5) + 3
        all_day = [e for e in self.events if e.is_bar and e.last_day >= days[0] and e.first_day <= days[-1]]
        index = {d: i for i, d in enumerate(days)}
        levels = []
        placements = []
        for ev in all_day:
            cols = [index[d] for d in index if ev.first_day <= d <= ev.last_day]
            if not cols:
                continue
            cs, ce = min(cols), max(cols)
            level = 0
            while any(level in lv for lv in levels[cs:ce + 1]) if levels else False:
                level += 1
            while len(levels) < len(days):
                levels.append(set())
            for ci in range(cs, ce + 1):
                levels[ci].add(level)
            placements.append((ev, cs, ce, level))
        n_levels = max([p[3] for p in placements] + [-1]) + 1
        row_h = max(line_height(self.font, 1.8), n_levels * ev_h + 6)
        c.draw.line((x0, y, x1, y), fill=self.color, width=1)
        c.line(x0 + 4, y + (row_h - line_height(self.font, 1.5)) / 2, "all-day", self.font, 1.5)
        for ev, cs, ce, level in placements:
            ex0, ex1 = gx0 + cs * col_w + 2, gx0 + (ce + 1) * col_w - 2
            ey = y + 3 + level * ev_h
            c.draw.rectangle((ex0, ey, ex1, ey + ev_h - 3), fill=ev.bg, outline=self.color, width=1)
            c.line(ex0 + 3, ey - 1, self.cut(ev.title, self.small, ex1 - ex0 - 6), self.small, 1.5, fill=ev.fg)
        y += row_h
        c.draw.line((x0, y, x1, y), fill=self.color, width=1)
        y += 3
        c.draw.line((x0, y, x1, y), fill=self.color, width=1)

        # slots
        n_slots = slot_max - slot_min
        slot_h = (y1 - y) / n_slots
        for i, label in enumerate(axis_labels):
            sy = y + i * slot_h
            if i:
                c.draw.line((x0, sy, x1, sy), fill=self.color, width=1)
            c.line(x0 + 4, sy, label, self.font, min(1.5, slot_h / self.font.size), fill=self.color)
        c.draw.line((x0, y1, x1, y1), fill=self.color, width=1)
        for i in range(len(days)):
            vx = gx0 + i * col_w
            c.draw.line((vx, y - 3 - row_h, vx, y1), fill=self.color, width=1)

        grid_start_min = slot_min * 60
        grid_minutes = n_slots * 60

        def y_at(dt, day):
            minutes = (dt - datetime.combine(day, time.min, dt.tzinfo)).total_seconds() / 60
            minutes = max(grid_start_min, min(grid_start_min + grid_minutes, minutes))
            return y + (minutes - grid_start_min) / grid_minutes * (y1 - y)

        for i, d in enumerate(days):
            day_events = [e for e in self.events if not e.is_bar and e.first_day == d]
            boxes = []
            for ev in day_events:
                top, bottom = y_at(ev.start, d), y_at(ev.end, d)
                if bottom <= y or top >= y1 or bottom - top < 1:
                    continue
                boxes.append([ev, top, max(bottom, top + ev_h - 3)])
            self.draw_time_events(boxes, gx0 + i * col_w, col_w)

        # now indicator
        if self.settings.get("displayNowIndicator") == "true" and self.today in index:
            now_min = self.now.hour * 60 + self.now.minute
            if grid_start_min <= now_min <= grid_start_min + grid_minutes:
                ny = y + (now_min - grid_start_min) / grid_minutes * (y1 - y)
                color = parse_color(self.settings.get("nowIndicatorColor"), (255, 0, 0))
                nx = gx0 + index[self.today] * col_w
                c.draw.line((nx, ny, nx + col_w, ny), fill=color, width=3)
                c.draw.polygon([(x0, ny - 5), (x0 + 6, ny), (x0, ny + 5)], fill=color)

    def draw_time_events(self, boxes, x, width):
        """Draw timed events; overlapping events share the column width."""
        c = self.c
        boxes.sort(key=lambda b: (b[1], -(b[2] - b[1])))
        clusters, current, cluster_end = [], [], None
        for b in boxes:
            if current and b[1] >= cluster_end:
                clusters.append(current)
                current = []
            current.append(b)
            cluster_end = b[2] if len(current) == 1 else max(cluster_end, b[2])
        if current:
            clusters.append(current)

        for cluster in clusters:
            lanes = []
            for b in cluster:
                for li, lane_end in enumerate(lanes):
                    if b[1] >= lane_end:
                        lanes[li] = b[2]
                        b.append(li)
                        break
                else:
                    lanes.append(b[2])
                    b.append(len(lanes) - 1)
            lane_w = (width - 4) / len(lanes)
            for ev, top, bottom, lane in cluster:
                ex0 = x + 2 + lane * lane_w
                ex1 = ex0 + lane_w - 1
                c.draw.rectangle((ex0, top, ex1, bottom), fill=ev.bg, outline=self.color, width=1)
                text_w = ex1 - ex0 - 6
                time_text = f"{format_time(ev.start, self.h12)} - {format_time(ev.end, self.h12)}" if self.show_times else ""
                lh_small = line_height(self.small, 1.3)
                if bottom - top >= 2 * lh_small or not time_text:
                    ty = top + 1
                    if time_text:
                        ty = c.line(ex0 + 3, ty, self.cut(time_text, self.small, text_w), self.small, 1.3, fill=ev.fg)
                    for line in c.wrap(ev.title, self.small, text_w, max_lines=max(1, int((bottom - ty) // lh_small))):
                        if ty + lh_small > bottom + 2:
                            break
                        ty = c.line(ex0 + 3, ty, self.cut(line, self.small, text_w), self.small, 1.3, fill=ev.fg)
                else:
                    text = f"{time_text} - {ev.title}"
                    c.line(ex0 + 3, top, self.cut(text, self.small, text_w), self.small, 1.3, fill=ev.fg)

    # ------------------------------------------------------------- list
    def render_list(self):
        c = self.c
        first = self.today.replace(day=1)
        month_end = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        y = self.draw_title(self.locale.month_year(first))
        x0, x1, y1 = c.box[0], c.box[2], c.box[3]

        rows = []  # (day, [events])
        d = self.today
        while d <= month_end:
            evs = [e for e in self.events if e.first_day <= d <= e.last_day]
            if evs:
                rows.append((d, evs))
            d += timedelta(days=1)

        c.draw.rectangle((x0, y, x1, y1), outline=self.color, width=1)
        if not rows:
            c.line((x0 + x1) / 2, (y + y1) / 2 - self.font.size, "No events to display", self.font, 1.5,
                   align="center")
            return

        header_bg = mix(c.background, NEUTRAL_BG, 0.3)
        row_h = line_height(self.font, 2.5)
        time_w = max(c.text_size(format_time(datetime(2000, 1, 1, 22, 30), self.h12) * 2 + " - ", self.font)[0],
                     c.text_size("all-day", self.font)[0]) + 28
        for day, evs in rows:
            if y + row_h > y1:
                break
            c.draw.rectangle((x0 + 1, y + 1, x1 - 1, y + row_h), fill=header_bg)
            c.draw.line((x0, y + row_h, x1, y + row_h), fill=self.color, width=1)
            ty = y + (row_h - line_height(self.bold, 1.5)) / 2
            c.line(x0 + 14, ty, self.locale.long_date(day), self.bold, 1.5)
            c.line(x1 - 14, ty, self.locale.weekday_long(day), self.bold, 1.5, align="right")
            y += row_h
            for ev in evs:
                if y + row_h > y1:
                    break
                if ev.all_day or ev.is_bar:
                    time_text = "all-day"
                elif self.show_times:
                    time_text = f"{format_time(ev.start, self.h12)} - {format_time(ev.end, self.h12)}"
                else:
                    time_text = ""
                ty = y + (row_h - line_height(self.font, 1.5)) / 2
                c.line(x0 + 14, ty, time_text, self.font, 1.5)
                r = 5
                dot_x = x0 + time_w
                c.draw.ellipse((dot_x, y + row_h / 2 - r, dot_x + 2 * r, y + row_h / 2 + r), fill=ev.bg)
                tx = dot_x + 2 * r + 14
                c.line(tx, ty, self.clip(ev.title, self.font, x1 - tx - 10), self.font, 1.5)
                y += row_h
                c.draw.line((x0, y, x1, y), fill=self.color, width=1)


def render_calendar(dimensions, view, events, now, tz, settings, time_format, font_scale):
    return CalendarRenderer(dimensions, view, events, now, tz, settings, time_format, font_scale).render()

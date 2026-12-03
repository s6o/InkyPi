"""Pillow rendering of the Tallinn transport timetables (PLAN.md section 8).

Layout (landscape):
  * 2-3 routes: one column per route, each with its own header.
  * 1 route: one full-width header, the departures continue over 3 columns (D7).
Each header: transport pictogram, route number in a rounded black square and the
direction name wrapped to 2 lines beside it; below it "<from> -> <to>".
Each row: departure time, arrow, arrival time; the most recent past departure is
struck through (D5); day separators (D6) and no-service messages (D11) take a row.
A one-line footer shows the render time and data warnings (D8).

The number of rows that fit is known only after laying out, so the departures are
requested through rows_for(panel_index, count) -> [ttp_schedule.Row].
"""

from dataclasses import dataclass

from utils.pil_render import PluginCanvas, line_height, truncate, wrap_text

from plugins.tallinn_transport import ttp_icons
from plugins.tallinn_transport import ttp_schedule as S

BASE_TIME_SIZE = 24          # px of the time font at 480 px screen height, font scale 1
SINGLE_ROUTE_COLUMNS = 3


@dataclass
class Panel:
    transport: str
    num: str
    name: str
    from_name: str
    to_name: str
    error: str = None


class TimetableRenderer:
    def __init__(self, dimensions, settings, text, now, font_scale=1.0):
        self.c = PluginCanvas(dimensions, settings)
        self.draw = self.c.draw
        self.ink = self.c.text_color
        self.paper = self.c.background
        self.text = text
        self.now = now
        self.unit = min(self.c.width, self.c.height) / 480 * (font_scale or 1)
        self.set_time_size(BASE_TIME_SIZE * self.unit)

    # ------------------------------------------------------------- metrics
    def set_time_size(self, size):
        self.t = size
        self.time_font = self.c.font(size, "bold")
        self.arr_font = self.c.font(size)
        self.digit_w = max(self.time_font.getlength(d) for d in "0123456789")
        self.colon_w = self.time_font.getlength(":")
        self.time_w = 4 * self.digit_w + self.colon_w
        self.arrow_w = 1.25 * size
        self.gap = 0.35 * size
        self.block_w = 2 * self.time_w + self.arrow_w + 2 * self.gap
        self.row_h = 1.42 * size

    def fit_time_row(self, column_width):
        """Shrink the time font until a time row fits the column."""
        size = self.t
        while self.block_w > column_width * 0.96 and size > 8:
            size -= 1
            self.set_time_size(size)

    # ------------------------------------------------------------- primitives
    def arrow(self, x0, x1, cy, size, width=None):
        width = max(1, round(width or size * 0.085))
        head = size * 0.32
        self.draw.line((x0, cy, x1 - head * 0.6, cy), fill=self.ink, width=width)
        self.draw.polygon([(x1, cy), (x1 - head, cy - head * 0.62), (x1 - head, cy + head * 0.62)], fill=self.ink)

    def time_text(self, x, cy, dt, font):
        """HH:MM with every digit centered in a fixed-width cell (tabular figures)."""
        for ch in f"{dt.hour:02d}:{dt.minute:02d}":
            w = self.colon_w if ch == ":" else self.digit_w
            self.draw.text((x + w / 2, cy), ch, font=font, fill=self.ink, anchor="mm")
            x += w

    # ------------------------------------------------------------- header
    def header_height(self):
        box = 1.95 * self.t
        return box + 0.3 * self.t + line_height(self.stop_font(), 1.25)

    def stop_font(self):
        return self.c.font(0.78 * self.t)

    def draw_header(self, panel, x, y, width):
        t = self.t
        box = 1.95 * t
        ttp_icons.paste_icon(self.c.image, panel.transport, (x, y), box, self.ink)

        num_font = self.c.fit_font(panel.num, 10 * t, box * 0.58, weight="bold", max_size=1.05 * t)
        num_w = max(box, self.draw.textlength(panel.num, font=num_font) + 0.55 * t)
        bx = x + box + 0.3 * t
        self.draw.rounded_rectangle((bx, y, bx + num_w, y + box), radius=0.22 * box, fill=self.ink)
        self.draw.text((bx + num_w / 2, y + box / 2), panel.num, font=num_font, fill=self.paper, anchor="mm")

        nx = bx + num_w + 0.35 * t
        name_w = x + width - nx
        if panel.name and name_w > t:
            font, lines = self.wrap_two_lines(panel.name, name_w, box)
            lh = line_height(font, 1.12)
            ty = y + (box - lh * len(lines)) / 2
            for line in lines:
                self.draw.text((nx, ty + lh / 2), line, font=font, fill=self.ink, anchor="lm")
                ty += lh

        self.draw_stops(panel, x, y + box + 0.3 * t, width)

    def wrap_two_lines(self, text, width, height):
        """Largest font (<= 0.85 t) at which text wraps to 2 lines within height."""
        size = 0.85 * self.t
        while size > 8:
            font = self.c.font(size)
            lines = wrap_text(self.draw, text, font, width)
            if len(lines) <= 2 and len(lines) * line_height(font, 1.12) <= height:
                return font, lines
            size -= 1
        font = self.c.font(max(8, size))
        return font, wrap_text(self.draw, text, font, width, max_lines=2)

    def draw_stops(self, panel, x, y, width):
        """'<from> -> <to>' with a drawn arrow; the longer name is truncated first."""
        font = self.stop_font()
        cy = y + line_height(font, 1.25) / 2
        arrow_w = 1.1 * font.size
        gap = 0.35 * font.size
        avail = width - arrow_w - 2 * gap
        from_text, to_text = panel.from_name, panel.to_name
        wf = self.draw.textlength(from_text, font=font)
        wt = self.draw.textlength(to_text, font=font)
        if wf + wt > avail:
            # The shorter name stays whole if it fits in half the space; the other gets the rest.
            if wf <= avail / 2:
                to_text = truncate(self.draw, to_text, font, avail - wf)
            elif wt <= avail / 2:
                from_text = truncate(self.draw, from_text, font, avail - wt)
            else:
                from_text = truncate(self.draw, from_text, font, avail / 2)
                to_text = truncate(self.draw, to_text, font, avail / 2)
        self.draw.text((x, cy), from_text, font=font, fill=self.ink, anchor="lm")
        ax = x + self.draw.textlength(from_text, font=font) + gap
        self.arrow(ax, ax + arrow_w, cy, font.size, width=max(1, font.size * 0.075))
        self.draw.text((ax + arrow_w + gap, cy), to_text, font=font, fill=self.ink, anchor="lm")

    # ------------------------------------------------------------- rows
    def draw_rows(self, rows, x, y, width):
        bx = x + (width - self.block_w) / 2
        for row in rows:
            cy = y + self.row_h / 2
            if row.kind == S.TRIP:
                self.draw_trip(row, bx, cy)
            elif row.kind == S.SEPARATOR:
                self.draw_separator(self.text.separator(row.day, self.now.date()), x, cy, width)
            elif row.kind == S.MESSAGE:
                message = self.text.until(row.until, self.now.date()) if row.until else self.text.get("none")
                self.draw_message(message, x, y, width, self.row_h)
            y += self.row_h

    def draw_trip(self, row, bx, cy):
        dep, arr = row.departure.dep, row.departure.arr
        self.time_text(bx, cy, dep, self.arr_font if row.past else self.time_font)
        ax = bx + self.time_w + self.gap
        self.arrow(ax, ax + self.arrow_w, cy, self.t)
        self.time_text(ax + self.arrow_w + self.gap, cy, arr, self.arr_font)
        if row.past:
            width = max(1, round(self.t * 0.08))
            self.draw.line((bx - 0.15 * self.t, cy, bx + self.block_w + 0.15 * self.t, cy), fill=self.ink, width=width)

    def draw_separator(self, label, x, cy, width):
        font = self.c.font(0.7 * self.t, "bold")
        label = truncate(self.draw, label, font, width * 0.8)
        lw = self.draw.textlength(label, font=font)
        cx = x + width / 2
        pad = 0.4 * self.t
        line_w = max(1, round(self.t * 0.05))
        self.draw.line((x + 0.2 * self.t, cy, cx - lw / 2 - pad, cy), fill=self.ink, width=line_w)
        self.draw.line((cx + lw / 2 + pad, cy, x + width - 0.2 * self.t, cy), fill=self.ink, width=line_w)
        self.draw.text((cx, cy), label, font=font, fill=self.ink, anchor="mm")

    def draw_message(self, message, x, y, width, height, max_size=None):
        """Centered message, wrapped and shrunk to fit width x height."""
        size = max_size or 0.72 * self.t
        while True:
            font = self.c.font(size)
            lines = wrap_text(self.draw, message, font, width * 0.94)
            lh = line_height(font, 1.1)
            if len(lines) * lh <= height or size <= 9:
                break
            size -= 1
        max_lines = max(1, int(height // lh))
        if len(lines) > max_lines:
            lines = wrap_text(self.draw, message, font, width * 0.94, max_lines=max_lines)
        ty = y + (height - lh * len(lines)) / 2
        for line in lines:
            self.draw.text((x + width / 2, ty + lh / 2), line, font=font, fill=self.ink, anchor="mm")
            ty += lh

    # ------------------------------------------------------------- page
    def draw_footer(self, warning):
        font = self.c.font(13 * self.unit)
        lh = line_height(font, 1.3)
        x0, _, x1, y1 = self.c.box
        cy = y1 - lh / 2
        left = self.text.get("updated", time=self.text.time(self.now))
        self.draw.text((x0, cy), left, font=font, fill=self.ink, anchor="lm")
        if warning:
            space = x1 - x0 - self.draw.textlength(left, font=font) - 2 * lh
            warn_font = self.c.font(13 * self.unit, "bold")
            self.draw.text((x1, cy), truncate(self.draw, warning, warn_font, space), font=warn_font,
                           fill=self.ink, anchor="rm")
        return lh

    def render(self, panels, rows_for, warning=None):
        x0, y0, x1, y1 = self.c.box
        bottom = y1 - self.draw_footer(warning) - 6 * self.unit
        single = len(panels) == 1
        columns = SINGLE_ROUTE_COLUMNS if single else len(panels)
        gutter = 1.2 * self.t
        col_w = (x1 - x0 - gutter * (columns - 1)) / columns
        self.fit_time_row(col_w)
        rule_w = max(1, round(self.t * 0.05))

        header_h = self.header_height()
        if single:
            self.draw_header(panels[0], x0, y0, x1 - x0)
        else:
            for i, panel in enumerate(panels):
                self.draw_header(panel, x0 + i * (col_w + gutter), y0, col_w)
        rule_y = y0 + header_h + 0.15 * self.t
        self.draw.line((x0, rule_y, x1, rule_y), fill=self.ink, width=rule_w)
        rows_top = rule_y + 0.3 * self.t
        per_column = max(0, int((bottom - rows_top) // self.row_h))
        if per_column:  # spread the rows over the column height (at most 30 % extra spacing)
            self.row_h = min((bottom - rows_top) / per_column, self.row_h * 1.3)

        rules_top = rule_y if single else y0
        for i in range(1, columns):
            rx = x0 + i * (col_w + gutter) - gutter / 2
            self.draw.line((rx, rules_top, rx, bottom - 0.2 * self.t), fill=self.ink, width=rule_w)

        if single:
            panel = panels[0]
            if panel.error:
                self.draw_message(panel.error, x0, rows_top, x1 - x0, bottom - rows_top, self.t)
            else:
                chunks = S.split_columns(rows_for(0, per_column * columns), per_column, columns)
                for i, rows in enumerate(chunks):
                    self.draw_rows(rows, x0 + i * (col_w + gutter), rows_top, col_w)
        else:
            for i, panel in enumerate(panels):
                cx = x0 + i * (col_w + gutter)
                if panel.error:
                    self.draw_message(panel.error, cx, rows_top, col_w, bottom - rows_top, 0.8 * self.t)
                else:
                    self.draw_rows(rows_for(i, per_column), cx, rows_top, col_w)
        return self.c.image, per_column


def render_timetables(dimensions, settings, panels, rows_for, now, text, font_scale=1.0, warning=None):
    """Render 1-3 route panels; returns the PIL image."""
    renderer = TimetableRenderer(dimensions, settings, text, now, font_scale)
    image, _ = renderer.render(panels, rows_for, warning)
    return image

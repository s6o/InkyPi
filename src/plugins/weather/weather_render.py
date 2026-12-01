"""Pillow rendering of the weather dashboard (replaces render/weather.html).

The layout follows the HTML template: header (title + date), today (current
conditions + data points), hourly chart (temperature line, precipitation bars,
rain amounts, icons) and the daily forecast row. Sizes are proportional to the
content box so it works at any resolution and orientation.
"""

import math

from PIL import Image, ImageChops, ImageDraw

from plugins.weather.i18n import normalize_language, translate
from utils.pil_render import PluginCanvas, line_height, paste_icon

TEMP_LINE = (241, 122, 36)
TEMP_FILL = (252, 204, 5)
PRECIP_TOP = (26, 111, 176)
PRECIP_FILL_TOP = (26, 111, 176)
SEPARATOR = (170, 170, 170)

# Wind arrow characters used by Weather.get_wind_arrow -> direction in degrees
# (0 = pointing up, clockwise). Jost has no arrow glyphs, so arrows are drawn.
ARROW_ANGLES = {"↑": 0, "↗": 45, "→": 90, "↘": 135, "↓": 180, "↙": 225, "←": 270, "↖": 315}


def _is_true(settings, key):
    return settings.get(key) == "true"


def _deg(units):
    return "" if units == "standard" else "°"


def _draw_arrow(draw, cx, cy, size, angle, color):
    """Draw a thin arrow centered at (cx, cy) pointing at angle (0 = up)."""
    rad = math.radians(angle)
    dx, dy = math.sin(rad), -math.cos(rad)
    half = size / 2
    tail = (cx - dx * half, cy - dy * half)
    tip = (cx + dx * half, cy + dy * half)
    width = max(1, int(size / 12))
    draw.line((tail, tip), fill=color, width=width)
    head = size * 0.35
    for side in (-1, 1):
        a = rad + math.pi + side * math.radians(30)
        draw.line((tip, (tip[0] + math.sin(a) * head, tip[1] - math.cos(a) * head)),
                  fill=color, width=width)


def _vertical_gradient(size, color, alpha_top, alpha_bottom, y_top, y_bottom):
    """RGBA image of size with color and an alpha gradient between y_top..y_bottom."""
    w, h = size
    grad = Image.linear_gradient("L").resize((1, max(1, int(y_bottom - y_top))))
    # linear_gradient goes 0 (top) -> 255 (bottom); map to alpha_top -> alpha_bottom
    grad = grad.point(lambda v: int(alpha_top + (alpha_bottom - alpha_top) * v / 255))
    alpha = Image.new("L", (1, h), int(alpha_top))
    alpha.paste(grad, (0, int(y_top)))
    if y_bottom < h:
        alpha.paste(int(alpha_bottom), (0, int(y_bottom), 1, h))
    alpha = alpha.resize((w, h))
    layer = Image.new("RGBA", (w, h), tuple(color) + (0,))
    layer.putalpha(alpha)
    return layer


def _smooth(points, steps=8):
    """Catmull-Rom spline through points (similar to Chart.js line tension)."""
    if len(points) < 3:
        return points
    out = []
    pts = [points[0]] + points + [points[-1]]
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for s in range(steps):
            t = s / steps
            t2, t3 = t * t, t * t * t
            x = 0.5 * (2 * p1[0] + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                       + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * (2 * p1[1] + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                       + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            # keep the curve inside the vertical range of its segment (no overshoot)
            lo, hi = min(p1[1], p2[1]), max(p1[1], p2[1])
            out.append((x, min(max(y, lo), hi)))
    out.append(points[-1])
    return out


class WeatherRenderer:
    def __init__(self, dimensions, params, settings):
        self.params = params
        self.settings = settings
        self.units = params.get("units", "metric")
        self.language = normalize_language(params.get("language") or settings.get("language"))
        self.canvas = PluginCanvas(dimensions, settings)
        self.portrait = self.canvas.width < self.canvas.height

    def t(self, text):
        return translate(text, self.language)

    # ------------------------------------------------------------------ layout
    def render(self):
        c = self.canvas
        show_metrics = _is_true(self.settings, "displayMetrics")
        show_graph = _is_true(self.settings, "displayGraph") and self.params.get("hourly_forecast")
        show_forecast = _is_true(self.settings, "displayForecast")

        if self.portrait:
            weights = {"header": 0.13, "today": 0.40 if show_metrics else 0.25,
                       "chart": 0.22, "forecast": 0.21}
        else:
            weights = {"header": 0.13, "today": 0.32, "chart": 0.22, "forecast": 0.31}
        sections = ["header", "today"] + (["chart"] if show_graph else []) + (["forecast"] if show_forecast else [])
        gap = c.vh(1)
        available = c.box_height - gap * (len(sections) - 1)
        total = sum(weights[s] for s in sections)

        if _is_true(self.settings, "displayRefreshTime"):
            font = c.font(min(c.vh(2), c.vw(2)), "bold")
            c.line(c.box[2], c.box[1] - c.vh(1), f"{self.t('Last refresh')}: {self.params.get('last_refresh_time', '')}",
                   font, 1.2, align="right")

        y = c.box[1]
        for section in sections:
            h = available * weights[section] / total
            rect = (c.box[0], y, c.box[2], y + h)
            getattr(self, f"draw_{section}")(rect)
            y += h + gap
        return c.image

    # ------------------------------------------------------------------ header
    def draw_header(self, rect):
        c = self.canvas
        x0, y0, x1, y1 = rect
        w, h = x1 - x0, y1 - y0
        title = self.params.get("title") or ""
        title_font = c.font(min(h * 0.5, w * 0.08), "bold")
        date_font = c.font(min(h * 0.3, w * 0.06))
        title_h = line_height(title_font, 1.02) if title else 0
        date_h = line_height(date_font, 1.05)
        y = y1 - title_h - date_h  # bottom aligned like the template
        if title:
            y = c.centered_text(y, c.truncate(title, title_font, w), title_font, 1.02)
        c.centered_text(y, self.params.get("current_date", ""), date_font, 1.05)

    # ------------------------------------------------------------------ today
    def draw_today(self, rect):
        x0, y0, x1, y1 = rect
        show_metrics = _is_true(self.settings, "displayMetrics")
        if not show_metrics:
            self.draw_current(rect)
        elif self.portrait:
            split = y0 + (y1 - y0) * 0.58
            self.draw_current((x0, y0, x1, split))
            self.draw_data_points((x0, split + self.canvas.vh(1), x1, y1))
        else:
            mid = (x0 + x1) / 2
            self.draw_current((x0, y0, mid, y1))
            self.draw_data_points((mid, y0, x1, y1))

    def draw_current(self, rect):
        c = self.canvas
        p = self.params
        x0, y0, x1, y1 = rect
        pad = c.vw(2)
        x0, x1 = x0 + pad, x1 - pad
        w, h = x1 - x0, y1 - y0
        # icon on the left half, temperature block on the right half
        icon_w = w * 0.5
        paste_icon(c.image, p.get("current_day_icon"), (x0, y0, icon_w * 0.9, h))

        bx0 = x0 + icon_w
        bw = w - icon_w
        cq = min(bw, h)  # cqmin of the current-weather container
        temp_font = c.font(cq * 0.45)
        unit_font = c.font(cq * 0.45 * 0.4)
        feels_font = c.font(cq * 0.10)
        minmax_font = c.font(cq * 0.12)

        temp = str(p.get("current_temperature", ""))
        unit = p.get("temperature_unit", "")
        forecast = p.get("forecast") or [{}]
        deg = _deg(self.units)
        feels = f"{self.t('Feels Like')} {p.get('feels_like', '')}{deg}"
        minmax = f"{forecast[0].get('high', '')}{deg} / {forecast[0].get('low', '')}{deg}"

        temp_h = line_height(temp_font, 1.0)
        block_h = temp_h + line_height(feels_font, 1.4) + line_height(minmax_font, 1.4)
        y = y0 + (h - block_h) / 2
        cx = bx0 + bw / 2
        tw = c.text_size(temp, temp_font)[0]
        c.line(cx, y, temp, temp_font, 1.0, align="center")
        # unit as superscript to the right of the number
        c.text((cx + tw / 2 + 2, y + temp_h * 0.12), unit, unit_font)
        y += temp_h
        y = c.line(cx, y, feels, feels_font, 1.4, align="center")
        c.line(cx, y, minmax, minmax_font, 1.4, align="center")

    def draw_data_points(self, rect):
        c = self.canvas
        points = self.params.get("data_points") or []
        if not points:
            return
        x0, y0, x1, y1 = rect
        ratio = c.width / c.height
        if ratio >= 2:
            cols = 3
        elif ratio < 1 / 2:
            cols = 3
        elif ratio < 1:
            cols = 4
        else:
            cols = 2
        rows = math.ceil(len(points) / cols)
        gap_x, gap_y = c.vw(1), c.vh(0.5)
        cw = (x1 - x0 - gap_x * (cols - 1)) / cols
        ch = (y1 - y0 - gap_y * (rows - 1)) / rows
        if self.portrait:
            ch = min(ch, c.vh(7.5))
            y0 += max(0, (y1 - y0) - (ch * rows + gap_y * (rows - 1))) / 2

        for i, dp in enumerate(points):
            r, col = divmod(i, cols)
            cx0 = x0 + col * (cw + gap_x)
            cy0 = y0 + r * (ch + gap_y)
            self._draw_data_point(dp, cx0, cy0, cw, ch)

    def _draw_data_point(self, dp, x, y, w, h):
        c = self.canvas
        icon_w = w * 0.25
        paste_icon(c.image, dp.get("icon"), (x, y + h * 0.1, icon_w, h * 0.8))
        dx, dw = x + icon_w, w * 0.75
        label_font = c.font(min(h * 0.32, dw * 0.15))
        value_font = c.font(min(h * 0.46, dw * 0.26), "bold")
        unit_font = c.font(value_font.size * 0.6)

        label_h = line_height(label_font, 1.1)
        value_h = line_height(value_font, 1.05)
        ty = y + (h - label_h - value_h) / 2
        cx = dx + dw / 2
        c.line(cx, ty, self.t(str(dp.get("label", ""))), label_font, 1.1, align="center")
        ty += label_h

        value = str(dp.get("measurement", ""))
        unit = str(dp.get("unit") or "")
        arrow = dp.get("arrow") if dp.get("label") == "Wind" else None
        vw = c.text_size(value, value_font)[0]
        uw = c.text_size(unit, unit_font)[0] + 2 if unit else 0
        aw = value_font.size * 0.9 if arrow else 0
        sx = cx - (vw + uw + aw) / 2
        c.line(sx, ty, value, value_font, 1.05)
        if unit:
            # baseline-align the smaller unit with the value
            base = ty + value_h / 2 + value_font.size * 0.32
            c.text((sx + vw + 2, base), unit, unit_font, anchor="ls")
        if arrow in ARROW_ANGLES:
            _draw_arrow(c.draw, sx + vw + uw + aw * 0.6, ty + value_h / 2, value_font.size * 0.75,
                        ARROW_ANGLES[arrow], c.text_color)

    # ------------------------------------------------------------------ chart
    def draw_chart(self, rect):
        c = self.canvas
        hourly = self.params["hourly_forecast"]
        x0, y0, x1, y1 = rect
        show_icons = _is_true(self.settings, "displayGraphIcons")
        show_rain = _is_true(self.settings, "displayRain")
        try:
            icon_step = max(1, int(self.settings.get("graphIconStep") or 2))
        except ValueError:
            icon_step = 2

        tick_font = c.font(12)
        small_font = c.font(10)
        deg = _deg(self.units)
        temps = [float(h.get("temperature") or 0) for h in hourly]
        tmin, tmax = min(temps), max(temps)
        fmt = lambda v: f"{int(v) if float(v).is_integer() else v}{deg}"

        left = x0 + max(c.text_size(fmt(tmax), tick_font)[0], c.text_size(fmt(tmin), tick_font)[0]) + 6
        right = x1 - c.text_size("100%", tick_font)[0] - 4
        icon_size = 22
        bottom_space = 10 + line_height(tick_font, 1.2) + ((25 - 10 + icon_size) if show_icons else 0)
        top = y0 + 6
        bottom = y1 - bottom_space
        if bottom - top < 10:
            return
        n = len(hourly)
        band = (right - left) / n

        def x_at(i):
            return left + band * (i + 0.5)  # offset: true -> centered in category band

        def y_temp(t):
            if tmax == tmin:
                return (top + bottom) / 2
            return bottom - (t - tmin) / (tmax - tmin) * (bottom - top)

        def y_pct(p):
            return bottom - max(0, min(100, p)) / 100 * (bottom - top)

        size = (int(right - left) + 1, int(bottom - top) + 1)
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        ox, oy = left, top

        # precipitation probability bars (Chart.js draws them below the temperature fill)
        bars = Image.new("RGBA", size, (0, 0, 0, 0))
        bar_mask = Image.new("L", size, 0)
        bar_draw = ImageDraw.Draw(bar_mask)
        top_lines = []
        for i, h in enumerate(hourly):
            pct = float(h.get("precipitation") or 0) * 100
            if pct <= 0:
                continue
            bx0, bx1 = left + band * i - ox, left + band * (i + 1) - ox
            by = y_pct(pct) - oy
            bar_draw.rectangle((bx0, by, bx1, size[1]), fill=255)
            top_lines.append((bx0, by, bx1))
        grad = _vertical_gradient(size, PRECIP_FILL_TOP, 0.8 * 255, 0, 0, size[1])
        grad.putalpha(ImageChops.multiply(grad.getchannel("A"), bar_mask))
        bars = Image.alpha_composite(bars, grad)
        bd = ImageDraw.Draw(bars)
        for bx0, by, bx1 in top_lines:
            bd.line((bx0, by, bx1, by), fill=PRECIP_TOP + (255,), width=2)
        layer = Image.alpha_composite(layer, bars)

        # temperature area fill (gradient from max temp line to min temp)
        pts = _smooth([(x_at(i) - ox, y_temp(t) - oy) for i, t in enumerate(temps)])
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon(pts + [(pts[-1][0], size[1]), (pts[0][0], size[1])], fill=255)
        fill = _vertical_gradient(size, TEMP_FILL, 0.95 * 255, 0.01 * 255, 0, size[1] + 10)
        fill.putalpha(ImageChops.multiply(fill.getchannel("A"), mask))
        layer = Image.alpha_composite(layer, fill)

        # temperature line
        ImageDraw.Draw(layer).line(pts, fill=TEMP_LINE + (230,), width=2, joint="curve")

        region = c.image.crop((int(ox), int(oy), int(ox) + size[0], int(oy) + size[1])).convert("RGBA")
        c.image.paste(Image.alpha_composite(region, layer).convert("RGB"), (int(ox), int(oy)))

        # rain amounts
        if show_rain:
            imperial = self.units == "imperial"
            unit, threshold = ("in", 0.0035) if imperial else ("mm", 0.09)
            for i, h in enumerate(hourly):
                rain = float(h.get("rain") or 0)
                if rain <= threshold:
                    continue
                pct = float(h.get("precipitation") or 0) * 100
                by = y_pct(pct)
                if bottom - by < 25:
                    ty, uy = by - 10, by - 3
                else:
                    ty, uy = by + 13, by + 20
                c.text((x_at(i), ty), f"{rain:.2f}", small_font, anchor="ms")
                c.text((x_at(i), ty + 9), unit, small_font, anchor="ms")

        # axes labels: min/max temperature (left) and 0/100% (right)
        c.text((left - 5, top), fmt(tmax), tick_font, anchor="rm")
        c.text((left - 5, bottom), fmt(tmin), tick_font, anchor="rm")
        c.text((right + 2, top), "100%", tick_font, anchor="lm")
        c.text((right + 2, bottom), "0%", tick_font, anchor="lm")

        # x labels: skip so labels do not overlap (Chart.js autoSkip)
        label_w = max(c.text_size(h.get("time", ""), tick_font)[0] for h in hourly) + 12
        skip = max(1, math.ceil(label_w / band))
        ly = bottom + 10
        for i, h in enumerate(hourly):
            if i % skip == 0:
                c.line(x_at(i), ly, h.get("time", ""), tick_font, 1.2, align="center")

        if show_icons:
            iy = bottom + 25 + line_height(tick_font, 1.2) - 10
            for i, h in enumerate(hourly):
                if i % icon_step == 0:
                    paste_icon(c.image, h.get("icon"), (x_at(i) - icon_size / 2, iy, icon_size, icon_size))

    # ------------------------------------------------------------------ forecast
    def draw_forecast(self, rect):
        c = self.canvas
        forecast = self.params.get("forecast") or []
        try:
            days = int(self.settings.get("forecastDays") or 7)
        except ValueError:
            days = 7
        days = forecast[1:days + 1]
        if not days:
            return
        x0, y0, x1, y1 = rect
        n = len(days)
        gap = c.vw(1.5)
        w = (x1 - x0 - gap * (n - 1)) / n
        h = y1 - y0
        show_moon = _is_true(self.settings, "moonPhase")
        deg = _deg(self.units)

        name_font = c.font(min(c.vh(3.5), c.vw(3.5), w * 0.22), "bold")
        temp_font = c.font(min(c.vh(3), c.vw(2.5), w * 0.15))
        name_h = line_height(name_font, 1.2)
        temp_h = line_height(temp_font, 1.3)
        moon_h = line_height(temp_font, 1.4) + 4 if show_moon else 0
        pad_y = c.vh(1)
        icon_h = max(10, h - 2 * pad_y - name_h - temp_h - moon_h - c.vh(1))

        for i, day in enumerate(days):
            bx0 = x0 + i * (w + gap)
            c.draw.rounded_rectangle((bx0, y0, bx0 + w, y1), radius=c.vw(1.2), outline=c.text_color, width=1)
            cx = bx0 + w / 2
            y = c.line(cx, y0 + pad_y, str(day.get("day", "")), name_font, 1.2, align="center")
            icon_w = min(w - 2 * c.vw(1), c.vw(15))
            paste_icon(c.image, day.get("icon"), (cx - icon_w / 2, y, icon_w, icon_h))
            y += icon_h + c.vh(0.5)
            y = c.line(cx, y, f"{day.get('high', '')}{deg} / {day.get('low', '')}{deg}", temp_font, 1.3,
                       align="center")
            if show_moon:
                c.draw.line((bx0 + w * 0.05, y + 3, bx0 + w * 0.95, y + 3), fill=SEPARATOR, width=1)
                my = y + 4
                text = f"{day.get('moon_phase_pct', '')} %"
                icon_s = min(c.vw(4), temp_font.size)
                tw = c.text_size(text, temp_font)[0]
                total = icon_s + 10 + tw
                sx = cx - total / 2
                paste_icon(c.image, day.get("moon_phase_icon"), (sx, my + (line_height(temp_font, 1.4) - icon_s) / 2,
                                                                  icon_s, icon_s))
                c.line(sx + icon_s + 10, my, text, temp_font, 1.4)


def render_weather(dimensions, params, settings):
    return WeatherRenderer(dimensions, params, settings).render()

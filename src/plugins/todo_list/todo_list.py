from plugins.base_plugin.base_plugin import BasePlugin
from utils.pil_render import PluginCanvas, line_height
from io import BytesIO
import requests
import logging

logger = logging.getLogger(__name__)

FONT_SIZES = {
    "x-small": 0.7,
    "small": 0.9,
    "normal": 1,
    "large": 1.1,
    "x-large": 1.3
}

class TodoList(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        lists = []
        for title, raw_list in zip(settings['list-title[]'], settings['list[]']):
            elements = [line for line in raw_list.split('\n') if line.strip()]
            lists.append({
                'title': title,
                'elements': elements
            })

        return self.draw_lists(dimensions, settings, settings.get('title'), lists,
                               settings.get('listStyle', 'disc'),
                               FONT_SIZES.get(settings.get('fontSize', 'normal'), 1))

    @staticmethod
    def _marker(style, index):
        """Text marker for ordered list styles; None for shape markers."""
        n = index + 1
        if style == "decimal":
            return f"{n}."
        if style == "lower-alpha":
            label = ""
            while n:
                n, r = divmod(n - 1, 26)
                label = chr(97 + r) + label
            return f"{label}."
        if style == "lower-roman":
            numerals = [(10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
            label = ""
            for value, numeral in numerals:
                while n >= value:
                    label += numeral
                    n -= value
            return f"{label}."
        return None

    @staticmethod
    def _draw_shape_marker(draw, style, x, cy, size, color):
        r = size / 2
        if style == "square":
            draw.rectangle((x, cy - r, x + size, cy + r), fill=color)
        elif "25C6" in style or style == "diamond":
            draw.polygon([(x + r, cy - r), (x + size, cy), (x + r, cy + r), (x, cy)], fill=color)
        else:  # disc
            draw.ellipse((x, cy - r, x + size, cy + r), fill=color)

    @classmethod
    def draw_lists(cls, dimensions, settings, title, lists, list_style, font_scale):
        canvas = PluginCanvas(dimensions, settings)
        draw, color = canvas.draw, canvas.text_color
        x0, y, x1, y1 = canvas.box

        if title:
            font = canvas.font(min(canvas.vw(7.5), canvas.vh(7.5)) * font_scale, "bold")
            y = canvas.centered_text(y, title, font, 1.2) + 8

        if not lists:
            return canvas.image

        gap = 16
        horizontal = canvas.width / canvas.height >= 4 / 5
        n = len(lists)
        if horizontal:
            w = (x1 - x0 - gap * (n - 1)) / n
            boxes = [(x0 + i * (w + gap), y, x0 + i * (w + gap) + w, y1) for i in range(n)]
        else:
            h = (y1 - y - gap * (n - 1)) / n
            boxes = [(x0, y + i * (h + gap), x1, y + i * (h + gap) + h) for i in range(n)]

        for lst, (bx0, by0, bx1, by1) in zip(lists, boxes):
            draw.rounded_rectangle((bx0, by0, bx1, by1), radius=10, outline=color, width=2)
            # content box of the list (padding 1rem, bottom .5rem)
            cx0, cy0, cx1, cy1 = bx0 + 16, by0 + 16, bx1 - 16, by1 - 8
            cw, ch = cx1 - cx0, cy1 - cy0

            title_font = canvas.font(min(ch * 0.10, cw * 0.085) * font_scale, "bold")
            ty = cy0
            for line in canvas.wrap(lst['title'], title_font, cw, max_lines=2):
                ty = canvas.line(cx0, ty, line, title_font, 1.2)
            ty += 6

            # list area (container units relative to the ul box)
            uh = cy1 - ty
            item_font = canvas.font(max(8, min(uh * 0.08, cw * 0.07) * font_scale))
            pad = uh * 0.02
            lh = line_height(item_font, 1.2)
            marker_w = item_font.size * 1.3
            text_w = cw - marker_w

            # lay out items, then truncate with "And N more..." like the template
            items = [canvas.wrap(text, item_font, text_w) for text in lst['elements']]
            heights = [len(lines) * lh + 2 * pad for lines in items]
            visible, used = 0, 0
            for h in heights:
                if used + h > uh:
                    break
                used += h
                visible += 1
            if visible < len(items):
                more_h = lh + 8
                while visible > 0 and used + more_h > uh:
                    visible -= 1
                    used -= heights[visible]

            iy = ty
            for index in range(visible):
                draw.line((cx0, iy, cx1, iy), fill=color, width=1)
                ly = iy + pad
                marker = cls._marker(list_style, index)
                if list_style != "none":
                    if marker:
                        canvas.line(cx0, ly, marker, item_font, 1.2)
                    else:
                        size = item_font.size * 0.35
                        cls._draw_shape_marker(draw, list_style, cx0 + item_font.size * 0.3, ly + lh / 2, size, color)
                for line in items[index]:
                    ly = canvas.line(cx0 + (marker_w if list_style != "none" else 0), ly, line, item_font, 1.2)
                iy += heights[index]

            hidden = len(items) - visible
            if hidden > 0:
                draw.line((cx0, iy, cx1, iy), fill=color, width=1)
                canvas.line((cx0 + cx1) / 2, iy + 8, f"And {hidden} more...", item_font, 1.2, align="center")

        return canvas.image

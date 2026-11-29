from plugins.base_plugin.base_plugin import BasePlugin
from PIL import Image, ImageDraw
from utils.pil_render import PluginCanvas, line_height
from datetime import datetime, timezone
import logging
import pytz

logger = logging.getLogger(__name__)
class YearProgress(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]
        
        timezone = device_config.get_config("timezone", default="America/New_York")
        tz = pytz.timezone(timezone)
        current_time = datetime.now(tz)

        start_of_year = datetime(current_time.year, 1, 1, tzinfo=tz)
        start_of_next_year = datetime(current_time.year + 1, 1, 1, tzinfo=tz)

        total_days = (start_of_next_year - start_of_year).days
        days_left = (start_of_next_year - current_time).total_seconds() / (24 * 3600)
        elapsed_days = (current_time - start_of_year).total_seconds() / (24 * 3600)

        year_percent = round((elapsed_days / total_days) * 100)
        return self.draw_progress(dimensions, settings, current_time.year, year_percent, round(days_left))

    @staticmethod
    def draw_progress(dimensions, settings, year, year_percent, days_left):
        canvas = PluginCanvas(dimensions, settings)
        color = canvas.text_color
        width = canvas.box_width * 0.9
        x0 = canvas.box[0] + (canvas.box_width - width) / 2

        title_font = canvas.font(min(canvas.vh(20), canvas.vw(16)), "bold")
        subtitle_font = canvas.font(min(canvas.vh(10), canvas.vw(8)))
        label_font = canvas.font(min(canvas.vh(5), canvas.vw(4)))
        title_h = line_height(title_font, 1.0)
        subtitle_h = line_height(subtitle_font, 1.0)
        bar_h = canvas.vh(10)
        label_h = line_height(label_font, 1.2)
        total_h = title_h + subtitle_h + canvas.vh(10) + bar_h + 8 + label_h

        y = canvas.box[1] + (canvas.box_height - total_h) / 2
        y = canvas.centered_text(y, str(year), title_font, 1.0)
        y = canvas.centered_text(y, "PROGRESS", subtitle_font, 1.0) + canvas.vh(10)

        # progress bar: solid fill + dotted remainder (5px dot grid)
        fill_w = width * max(0, min(100, year_percent)) / 100
        bar = Image.new("RGB", (int(width), int(bar_h)), canvas.background)
        bar_draw = ImageDraw.Draw(bar)
        for dy in range(2, int(bar_h), 5):
            for dx in range(int(fill_w) + 2, int(width), 5):
                bar_draw.rectangle((dx - 1, dy - 1, dx, dy), fill=color)
        if fill_w > 0:
            bar_draw.rectangle((0, 0, int(fill_w), int(bar_h)), fill=color)
        mask = Image.new("L", bar.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=5, fill=255)
        canvas.image.paste(bar, (int(x0), int(y)), mask)
        y += bar_h + 8

        canvas.line(x0, y, f"{year_percent}% DONE", label_font)
        canvas.line(x0 + width, y, f"{days_left} DAYS LEFT", label_font, align="right")
        return canvas.image

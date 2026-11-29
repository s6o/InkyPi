from plugins.base_plugin.base_plugin import BasePlugin
from utils.pil_render import PluginCanvas, line_height
from datetime import datetime, timezone
import logging
import pytz

logger = logging.getLogger(__name__)
class Countdown(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        title = settings.get('title')
        countdown_date_str = settings.get('date')

        if not countdown_date_str:
            raise RuntimeError("Date is required.")

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]
        
        timezone = device_config.get_config("timezone", default="America/New_York")
        tz = pytz.timezone(timezone)
        current_time = datetime.now(tz)

        countdown_date = datetime.strptime(countdown_date_str, "%Y-%m-%d")
        countdown_date = tz.localize(countdown_date)

        day_count = (countdown_date.date() - current_time.date()).days
        label = "Days Left" if day_count > 0 else "Days Passed"

        return self.draw_countdown(dimensions, settings, title, countdown_date.strftime("%B %d, %Y"),
                                   abs(day_count), label)

    @staticmethod
    def draw_countdown(dimensions, settings, title, date_str, day_count, label):
        canvas = PluginCanvas(dimensions, settings)
        width = canvas.box_width * 0.9

        title_font = canvas.fit_font(title or "", width, canvas.vmin(11) * 1.4, "bold",
                                     max_size=canvas.vmin(11)) if title else None
        subtitle_font = canvas.font(canvas.vmin(5))
        count_font = canvas.fit_font(str(day_count), width, canvas.vmin(32) * 1.2,
                                     max_size=canvas.vmin(32))
        label_font = canvas.font(canvas.vmin(8))

        # (text, font, line-height, space after)
        rows = []
        if title_font:
            rows.append((title, title_font, 1.0, 0))
        rows.append((date_str, subtitle_font, 1.2, canvas.vh(4)))
        rows.append((str(day_count), count_font, 1.0, 0))
        rows.append((label.upper(), label_font, 1.2, 0))

        total = sum(line_height(f, lh) + after for _, f, lh, after in rows)
        y = canvas.box[1] + (canvas.box_height - total) / 2
        for text, font, lh, after in rows:
            y = canvas.centered_text(y, text, font, lh) + after
        return canvas.image

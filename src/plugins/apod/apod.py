"""
APOD Plugin for InkyPi
This plugin fetches the Astronomy Picture of the Day (APOD) from the new NASA's API
and displays it on the InkyPi device. It supports optional manual date selection or random dates.
"""

from plugins.base_plugin.base_plugin import BasePlugin
from plugins.calendar.constants import FONT_SIZES
from PIL import ImageDraw
from utils.http_client import get_http_session
from utils.pil_render import get_font, line_height, wrap_text
import html
import logging
from random import randint
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

DATE_FORMATS = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD.MM.YYYY": "%d.%m.%Y",
}
DEFAULT_DATE_FORMAT = "YYYY-MM-DD"


def format_apod_date(date_str, fmt_key):
    """Reformat an APOD 'YYYY-MM-DD' date using one of DATE_FORMATS."""
    fmt = DATE_FORMATS.get(fmt_key, DATE_FORMATS[DEFAULT_DATE_FORMAT])
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime(fmt)
    except (TypeError, ValueError):
        return date_str or ""


def overlay_text_color(image, box):
    """White text when most of the area behind it is dark, black otherwise."""
    gray = image.crop(box).convert("L")
    histogram = gray.histogram()
    dark = sum(histogram[:128])
    return (255, 255, 255) if dark > sum(histogram) / 2 else (0, 0, 0)


def draw_caption(image, title, date_text, font_scale=1):
    """Draw the title (above) and/or the date in the top left corner of the image."""
    if not title and not date_text:
        return image
    image = image.convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    base = min(width, height) * 0.05 * font_scale
    margin = max(4, round(min(width, height) * 0.025))
    max_width = width - 2 * margin

    lines = []  # (text, font, line height)
    if title:
        title_font = get_font(size=base, weight="bold")
        for line in wrap_text(draw, title, title_font, max_width, max_lines=2):
            lines.append((line, title_font, line_height(title_font, 1.2)))
    if date_text:
        date_font = get_font(size=base * 0.8)
        lines.append((date_text, date_font, line_height(date_font, 1.2)))

    text_w = max(draw.textlength(text, font=font) for text, font, _ in lines)
    text_h = sum(h for _, _, h in lines)
    box = (margin, margin, min(width, margin + int(text_w) + 1), min(height, margin + text_h))
    fill = overlay_text_color(image, box)

    y = margin
    for text, font, h in lines:
        draw.text((margin, y), text, font=font, fill=fill)
        y += h
    return image


class Apod(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = False
        return template_params

    def generate_image(self, settings, device_config):
        logger.info("=== APOD Plugin: Starting image generation ===")

        # Determine whether to fetch the latest APOD or a specific date
        if settings.get("randomizeApod") == "true":
            start = datetime(2015, 1, 1)
            end = datetime.today()
            delta_days = (end - start).days
            random_date = start + timedelta(days=randint(0, delta_days))
            apod_date = random_date.strftime("%y%m%d")
            logger.info(f"Fetching random APOD from date: {apod_date}")
        elif settings.get("customDate"):
            apod_date = datetime.strptime(settings["customDate"], "%Y-%m-%d").strftime("%y%m%d")
            logger.info(f"Fetching APOD from custom date: {apod_date}")
        else:
            apod_date = None
            logger.info("Fetching today's APOD")

        logger.debug("Requesting NASA APOD API...")
        session = get_http_session()
        if apod_date is None:
            url = "https://science.nasa.gov/wp-json/wp/v2/apod-basic?per_page=1"
        else:
            url = f"https://science.nasa.gov/wp-json/wp/v2/apod-basic/{apod_date}"
        response = session.get(url)

        if response.status_code != 200:
            logger.error(f"NASA API error (status {response.status_code}): {response.text}")
            raise RuntimeError("Failed to retrieve NASA APOD.")

        data = response.json()
        if apod_date is None:
            if not isinstance(data, list) or not data:
                raise RuntimeError("NASA APOD list did not contain a published image.")
            data = data[0]
        logger.debug(f"APOD API response received: {data.get('title', 'No title')}")

        if data.get("media_type") != "image":
            logger.warning(f"APOD media type is '{data.get('media_type')}', not 'image'")
            raise RuntimeError("APOD is not an image today.")

        image_url = data.get("hdurl") or data.get("url")
        logger.info(f"APOD image URL: {image_url}")
        logger.debug(f"Using {'HD URL' if data.get('hdurl') else 'standard URL'}")

        # Get target dimensions
        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]
            logger.debug(f"Vertical orientation detected, dimensions: {dimensions[0]}x{dimensions[1]}")

        # Use adaptive image loader for memory-efficient processing
        image = self.image_loader.from_url(image_url, dimensions, timeout_ms=40000)

        if not image:
            logger.error("Failed to load APOD image")
            raise RuntimeError("Failed to load APOD image.")

        title = html.unescape(data.get("title") or "").strip() if settings.get("showCaption") == "true" else ""
        date_text = ""
        if settings.get("showDate") == "true":
            date_str = data.get("date")
            if not date_str and apod_date:
                date_str = datetime.strptime(apod_date, "%y%m%d").strftime("%Y-%m-%d")
            date_text = format_apod_date(date_str, settings.get("dateFormat", DEFAULT_DATE_FORMAT))
        if title or date_text:
            font_scale = FONT_SIZES.get(settings.get("fontSize", "normal"), 1)
            image = draw_caption(image, title, date_text, font_scale)

        logger.info("=== APOD Plugin: Image generation complete ===")
        return image

from plugins.base_plugin.base_plugin import BasePlugin
from PIL import Image, ImageOps
from utils.pil_render import PluginCanvas, line_height
import re
from io import BytesIO
import requests
from utils.http_client import get_http_session
import logging
import html

logger = logging.getLogger(__name__)

FONT_SIZES = {
    "x-small": 0.7,
    "small": 0.9,
    "normal": 1,
    "large": 1.1,
    "x-large": 1.3
}

class Rss(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        title = settings.get("title")
        feed_url = settings.get("feedUrl")
        if not feed_url:
            raise RuntimeError("RSS Feed Url is required.")
        
        items = self.parse_rss_feed(feed_url)

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        return self.draw_feed(dimensions, settings, title, items[:10],
                              settings.get("includeImages") == "true",
                              FONT_SIZES.get(settings.get('fontSize', 'normal'), 1))

    @staticmethod
    def html_to_text(value):
        """Plain text from an RSS description that may contain HTML."""
        value = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", value or "")
        value = re.sub(r"(?i)<br\s*/?>|</p>", "\n", value)
        value = re.sub(r"<[^>]+>", " ", value)
        value = html.unescape(value)
        value = re.sub(r"[ \t\r\f\v]+", " ", value)
        return "\n".join(line.strip() for line in value.split("\n") if line.strip())

    def _load_item_image(self, url, width):
        try:
            img = self.image_loader.from_url(url, (int(width), int(width) * 4), resize=False)
            if img is None:
                return None
            img = img.convert("RGB")
            return img.resize((int(width), max(1, int(img.height * width / img.width))), Image.LANCZOS)
        except Exception as e:
            logger.warning(f"Failed to load RSS image {url}: {e}")
            return None

    def draw_feed(self, dimensions, settings, title, items, include_images, font_scale):
        canvas = PluginCanvas(dimensions, settings)
        draw, color = canvas.draw, canvas.text_color
        x0, y, x1, y1 = canvas.box

        if title:
            font = canvas.font(min(canvas.vh(6), canvas.vw(5)) * font_scale, "bold")
            y = canvas.centered_text(y, title, font, 1.2) + canvas.vh(0.5)

        title_font = canvas.font(min(canvas.vh(4), canvas.vw(3)) * font_scale, "bold")
        desc_font = canvas.font(min(canvas.vh(3.5), canvas.vw(3)) * font_scale)
        title_lh, desc_lh = line_height(title_font, 1.2), line_height(desc_font, 1.2)
        pad = canvas.vh(2)
        gap = canvas.vw(1)
        image_w = canvas.box_width * 0.15 * font_scale

        for index, item in enumerate(items):
            image = self._load_item_image(item["image"], image_w) if include_images and item.get("image") else None
            text_w = canvas.box_width - (image_w + gap if image else 0)
            title_lines = canvas.wrap(item.get("title", ""), title_font, text_w)
            desc_lines = canvas.wrap(self.html_to_text(item.get("description", "")), desc_font, text_w)
            text_h = len(title_lines) * title_lh + canvas.vh(1) + len(desc_lines) * desc_lh
            item_h = max(text_h, image.height if image else 0) + 2 * pad

            remaining = y1 - y
            if index > 0 and item_h > remaining:
                break  # like the template: hide items that do not fit (first one is clipped)

            draw.line((x0, y, x1, y), fill=color, width=1)
            ty = y + pad
            # image on the right for odd rows, left for even rows (row-reverse)
            image_left = image is not None and index % 2 == 1
            tx = x0 + (image_w + gap if image_left else 0)
            for line in title_lines:
                if ty + title_lh > y1:
                    break
                ty = canvas.line(tx, ty, line, title_font, 1.2)
            ty += canvas.vh(1)
            for line in desc_lines:
                if ty + desc_lh > y1:
                    break
                ty = canvas.line(tx, ty, line, desc_font, 1.2)
            if image:
                ix = x0 if image_left else x1 - image.width
                crop_h = max(0, min(image.height, int(y1 - (y + pad))))
                if crop_h:
                    canvas.image.paste(image.crop((0, 0, image.width, crop_h)), (int(ix), int(y + pad)))
            y += item_h

        return canvas.image

    def parse_rss_feed(self, url, timeout=10):
        resp = get_http_session().get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        
        # Parse the feed content
        import feedparser  # loaded lazily to speed up startup
        feed = feedparser.parse(resp.content)
        items = []

        for entry in feed.entries:
            item = {
                "title": html.unescape(entry.get("title", "")),
                "description": html.unescape(entry.get("description", "")),
                "published": entry.get("published", ""),
                "link": entry.get("link", ""),
                "image": None
            }

            # Try to extract image from common RSS fields
            if "media_content" in entry and len(entry.media_content) > 0:
                item["image"] = entry.media_content[0].get("url")
            elif "media_thumbnail" in entry and len(entry.media_thumbnail) > 0:
                item["image"] = entry.media_thumbnail[0].get("url")
            elif "enclosures" in entry and len(entry.enclosures) > 0:
                item["image"] = entry.enclosures[0].get("url")

            items.append(item)

        return items
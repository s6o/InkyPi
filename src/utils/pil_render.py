"""
Pillow based rendering helpers for plugins.

Plugins used to render HTML templates through headless Chromium. Chromium does
not run on ARMv6 boards (Raspberry Pi Zero / Zero W) and takes tens of seconds
per render on other low-end boards, so plugins draw directly with Pillow using
these helpers instead.

`PluginCanvas` reproduces the common layout of base_plugin/render/plugin.html:
background color or image, margins, frame styles, 1.5vw padding and text color.
Plugins draw their content inside `canvas.box`.
"""

import logging
import os
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from utils.app_utils import FONT_FAMILIES, resolve_path

logger = logging.getLogger(__name__)

DEFAULT_FONT_FAMILY = "Jost"


@lru_cache(maxsize=64)
def get_font(family=DEFAULT_FONT_FAMILY, size=20, weight="normal"):
    """Return a cached truetype font for one of the bundled font families."""
    size = max(1, int(round(size)))
    variants = FONT_FAMILIES.get(family) or FONT_FAMILIES[DEFAULT_FONT_FAMILY]
    entry = next((v for v in variants if v.get("font-weight") == weight), variants[0])
    path = resolve_path(os.path.join("static", "fonts", entry["file"]))
    return ImageFont.truetype(path, size)


def parse_color(value, default=(0, 0, 0)):
    """Parse a CSS-like color string into an RGB tuple."""
    if not value:
        return default
    if isinstance(value, tuple):
        return value[:3]
    try:
        return ImageColor.getrgb(value)[:3]
    except ValueError:
        logger.warning(f"Invalid color '{value}', using default")
        return default


def contrast_color(rgb):
    """Black or white, whichever reads better on the given background."""
    r, g, b = rgb[:3]
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return (0, 0, 0) if luminance > 150 else (255, 255, 255)


def mix(c1, c2, t):
    """Linear blend between two RGB colors (t=0 -> c1, t=1 -> c2)."""
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def text_size(draw, text, font):
    """Width and height of a single line of text."""
    if not text:
        return 0, 0
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left, bottom - top


def line_height(font, spacing=1.2):
    """Line height for a font, like CSS line-height (a multiple of the font size)."""
    return int(round(font.size * spacing))


def truncate(draw, text, font, max_width, ellipsis="…"):
    """Truncate text with an ellipsis so it fits max_width."""
    if text_size(draw, text, font)[0] <= max_width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_size(draw, text[:mid].rstrip() + ellipsis, font)[0] <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis if lo else ""


def wrap_text(draw, text, font, max_width, max_lines=None):
    """Word-wrap text to max_width. Honours explicit newlines."""
    lines = []
    for paragraph in str(text).split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if text_size(draw, candidate, font)[0] <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
            # Break words that are longer than a whole line
            while text_size(draw, word, font)[0] > max_width and len(word) > 1:
                cut = len(word)
                while cut > 1 and text_size(draw, word[:cut], font)[0] > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)

    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = truncate(draw, lines[-1] + " …", font, max_width)
    return lines


def fit_font(draw, text, max_width, max_height, family=DEFAULT_FONT_FAMILY,
             weight="normal", max_size=None, min_size=8):
    """Largest font size (<= max_size) at which a single line fits the box."""
    hi = int(max_size or max_height)
    lo = min_size
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        w, h = text_size(draw, text, get_font(family, mid, weight))
        if w <= max_width and h <= max_height:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return get_font(family, best, weight)


def fit_wrapped_font(draw, text, max_width, max_height, family=DEFAULT_FONT_FAMILY,
                     weight="normal", max_size=60, min_size=10, spacing=1.2):
    """Largest font size at which the word-wrapped text fits the box."""
    hi, lo, best = int(max_size), int(min_size), int(min_size)
    while lo <= hi:
        mid = (lo + hi) // 2
        font = get_font(family, mid, weight)
        lines = wrap_text(draw, text, font, max_width)
        if len(lines) * line_height(font, spacing) <= max_height:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    font = get_font(family, best, weight)
    return font, wrap_text(draw, text, font, max_width)


def draw_text(draw, xy, text, font, fill, anchor="la"):
    """Draw text; thin wrapper so plugins share one call style."""
    draw.text(xy, text, font=font, fill=fill, anchor=anchor)


@lru_cache(maxsize=256)
def _load_icon(icon_path, mtime, w, h):
    """Load an icon scaled to fit (w, h). Cached: icons are large (512px) PNGs
    and decoding + resampling them dominates render time on a Pi Zero."""
    with Image.open(icon_path) as icon:
        icon = icon.convert("RGBA")
        scale = min(w / icon.width, h / icon.height)
        size = (max(1, round(icon.width * scale)), max(1, round(icon.height * scale)))
        # reducing_gap: cheap integer downscale first, then LANCZOS on the small image
        return icon.resize(size, Image.LANCZOS, reducing_gap=2.0)


def paste_icon(image, icon_path, box, fill=None):
    """Paste an icon scaled to fit box=(x, y, w, h), centered.

    If fill is given the icon is used as an alpha mask and painted with that
    color, mirroring how the HTML templates tint icons with CSS filters.
    """
    x, y, w, h = [int(v) for v in box]
    if w <= 0 or h <= 0 or not icon_path:
        return
    try:
        icon = _load_icon(icon_path, os.path.getmtime(icon_path), w, h)
    except Exception as e:
        logger.warning(f"Failed to load icon {icon_path}: {e}")
        return
    ox = x + (w - icon.width) // 2
    oy = y + (h - icon.height) // 2
    if fill is not None:
        solid = Image.new("RGBA", icon.size, tuple(fill[:3]) + (255,))
        image.paste(solid, (ox, oy), icon.getchannel("A"))
    else:
        image.paste(icon, (ox, oy), icon)


class PluginCanvas:
    """Image + drawing context set up like base_plugin/render/plugin.html."""

    def __init__(self, dimensions, settings=None, default_text_color=(0, 0, 0),
                 default_background=(255, 255, 255), padding=True):
        settings = settings or {}
        self.width, self.height = int(dimensions[0]), int(dimensions[1])
        self.settings = settings
        self.text_color = parse_color(settings.get("textColor"), default_text_color)

        self.background = default_background
        background_image = None
        option = settings.get("backgroundOption")
        if option == "color":
            self.background = parse_color(settings.get("backgroundColor"), default_background)
        elif option == "image" and settings.get("backgroundImageFile"):
            background_image = settings.get("backgroundImageFile")

        self.image = Image.new("RGB", (self.width, self.height), self.background)
        if background_image:
            self._paste_background(background_image)
        self.draw = ImageDraw.Draw(self.image)

        def margin(name):
            value = settings.get(name) or settings.get("margin") or 5
            try:
                return int(float(value))
            except (TypeError, ValueError):
                return 5

        left, top = margin("leftMargin"), margin("topMargin")
        right, bottom = self.width - margin("rightMargin"), self.height - margin("bottomMargin")

        border = self._draw_frame(settings.get("selectedFrame"), (left, top, right, bottom))
        pad = int(round(self.vw(1.5))) if padding else 0
        self.box = (left + border[0] + pad, top + border[1] + pad,
                    right - border[2] - pad, bottom - border[3] - pad)

    # CSS-like viewport units
    def vw(self, percent):
        return self.width * percent / 100

    def vh(self, percent):
        return self.height * percent / 100

    def vmin(self, percent):
        return min(self.width, self.height) * percent / 100

    @property
    def box_width(self):
        return self.box[2] - self.box[0]

    @property
    def box_height(self):
        return self.box[3] - self.box[1]

    def _paste_background(self, path):
        try:
            with Image.open(path) as bg:
                bg = ImageOps.exif_transpose(bg).convert("RGB")
                bg = ImageOps.fit(bg, (self.width, self.height), Image.LANCZOS)
                self.image.paste(bg, (0, 0))
        except Exception as e:
            logger.warning(f"Failed to load background image {path}: {e}")

    def _draw_frame(self, frame, rect):
        """Draw the selected frame; returns border widths (l, t, r, b)."""
        left, top, right, bottom = rect
        thick = max(1, int(round(self.vw(0.7))))
        color = self.text_color
        draw = ImageDraw.Draw(self.image)
        if frame == "Rectangle":
            for i in range(thick):
                draw.rectangle((left + i, top + i, right - 1 - i, bottom - 1 - i), outline=color)
            return thick, thick, thick, thick
        if frame == "Top and Bottom":
            draw.rectangle((left, top, right - 1, top + thick - 1), fill=color)
            draw.rectangle((left, bottom - thick, right - 1, bottom - 1), fill=color)
            return 0, thick, 0, thick
        if frame == "Corner":
            size = int(round(self.vw(10)))
            thin = max(1, int(round(self.vw(0.5))))
            draw.rectangle((left, top, left + size, top + thick - 1), fill=color)
            draw.rectangle((left, top, left + thick - 1, top + size), fill=color)
            draw.rectangle((right - size, bottom - thin, right - 1, bottom - 1), fill=color)
            draw.rectangle((right - thin, bottom - size, right - 1, bottom - 1), fill=color)
        return 0, 0, 0, 0

    def font(self, size, weight="normal", family=DEFAULT_FONT_FAMILY):
        return get_font(family, size, weight)

    def text_size(self, text, font):
        return text_size(self.draw, text, font)

    def text(self, xy, text, font, fill=None, anchor="la"):
        self.draw.text(xy, text, font=font, fill=fill or self.text_color, anchor=anchor)

    def line(self, x, y, text, font, spacing=1.2, align="left", fill=None):
        """Draw one line of text in a CSS-style line box whose top is at y.

        The glyphs are vertically centered in a box of font.size * spacing,
        like a browser does. align is left/center/right relative to x.
        Returns the y of the next line.
        """
        lh = line_height(font, spacing)
        anchor = {"left": "lm", "center": "mm", "right": "rm"}[align]
        self.draw.text((x, y + lh / 2), text, font=font, fill=fill or self.text_color, anchor=anchor)
        return y + lh

    def centered_text(self, y, text, font, spacing=1.2, fill=None):
        """Draw a line horizontally centered within the content box; returns next y."""
        cx = (self.box[0] + self.box[2]) / 2
        return self.line(cx, y, text, font, spacing, "center", fill)

    def wrap(self, text, font, max_width=None, max_lines=None):
        return wrap_text(self.draw, text, font, max_width or self.box_width, max_lines)

    def truncate(self, text, font, max_width):
        return truncate(self.draw, text, font, max_width)

    def fit_font(self, text, max_width, max_height, weight="normal",
                 family=DEFAULT_FONT_FAMILY, max_size=None, min_size=8):
        return fit_font(self.draw, text, max_width, max_height, family, weight, max_size, min_size)

    def title_bar(self, title, size_vh=8, weight="bold", y=None, underline=False):
        """Centered title at the top of the content box; returns the y below it."""
        y = self.box[1] if y is None else y
        if not title:
            return y
        font = self.fit_font(title, self.box_width, self.vh(size_vh) * 1.3, weight=weight,
                             max_size=self.vh(size_vh))
        bottom = self.centered_text(y, title, font, 1.15)
        if underline:
            self.draw.line((self.box[0], bottom, self.box[2], bottom), fill=self.text_color,
                           width=max(1, int(self.vh(0.4))))
            bottom += int(self.vh(1.5))
        return bottom

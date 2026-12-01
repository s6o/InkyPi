"""APOD caption overlay: date formatting, text placement and contrast color."""

import pytest
from PIL import Image

from plugins.apod.apod import draw_caption, format_apod_date, overlay_text_color


@pytest.mark.parametrize("fmt, expected", [
    ("YYYY-MM-DD", "2026-12-01"),
    ("MM/DD/YYYY", "12/01/2026"),
    ("DD.MM.YYYY", "01.12.2026"),
    ("bogus", "2026-12-01"),
])
def test_format_apod_date(fmt, expected):
    assert format_apod_date("2026-12-01", fmt) == expected


@pytest.mark.parametrize("bg, expected", [((0, 0, 0), (255, 255, 255)), ((255, 255, 255), (0, 0, 0))])
def test_overlay_color_inverts_background(bg, expected):
    img = Image.new("RGB", (200, 100), bg)
    assert overlay_text_color(img, (0, 0, 200, 100)) == expected


def _drawn_pixels(img, bg):
    """Bounding box of pixels that differ from the flat background."""
    diff = Image.new("RGB", img.size, bg)
    from PIL import ImageChops
    return ImageChops.difference(img.convert("RGB"), diff).getbbox()


@pytest.mark.parametrize("bg, ink", [((0, 0, 0), (255, 255, 255)), ((255, 255, 255), (0, 0, 0))])
def test_caption_drawn_top_left_in_contrast_color(bg, ink):
    img = draw_caption(Image.new("RGB", (800, 480), bg), "Asteroids After Impact", "01.12.2026")
    x0, y0, x1, y1 = _drawn_pixels(img, bg)
    assert x0 < 40 and y0 < 40 and x1 < 600 and y1 < 240
    assert ink in [c for _, c in img.getcolors(maxcolors=1 << 16)]


def test_title_is_above_date():
    bg = (0, 0, 0)
    both = _drawn_pixels(draw_caption(Image.new("RGB", (800, 480), bg), "Title", "2026-12-01"), bg)
    title = _drawn_pixels(draw_caption(Image.new("RGB", (800, 480), bg), "Title", ""), bg)
    date = _drawn_pixels(draw_caption(Image.new("RGB", (800, 480), bg), "", "2026-12-01"), bg)
    assert both[3] > title[3]           # date pushed below title
    assert abs(date[1] - title[1]) < 6  # either alone sits at the top


def test_font_scale_grows_text():
    bg = (0, 0, 0)
    small = _drawn_pixels(draw_caption(Image.new("RGB", (800, 480), bg), "Title", "", 0.7), bg)
    large = _drawn_pixels(draw_caption(Image.new("RGB", (800, 480), bg), "Title", "", 1.3), bg)
    assert large[2] - large[0] > small[2] - small[0]


def test_no_caption_leaves_image_untouched():
    img = Image.new("RGB", (100, 100), (10, 20, 30))
    assert draw_caption(img, "", "") is img

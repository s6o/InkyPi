"""Pillow rendering for the GitHub plugin views (stars, sponsors, contributions)."""

import os

from PIL import Image, ImageDraw

from utils.pil_render import PluginCanvas, line_height, paste_icon, parse_color

ICON_DIR = os.path.join(os.path.dirname(__file__), "icons")
LOGO = os.path.join(ICON_DIR, "github-logo.png")
STAR = os.path.join(ICON_DIR, "github-star.png")


def _icon_text_row_width(canvas, text, font, icon_scale):
    """Width of an [icon][gap][text] row and its parts."""
    icon = font.size * icon_scale
    gap = font.size * 0.2
    return icon + gap + canvas.text_size(text, font)[0], icon, gap


def _draw_icon_text_row(canvas, y, text, font, icon_path, icon_scale=1.1, icon_fill=None):
    """Draw a centered row with an icon left of the text; returns its height."""
    total, icon, gap = _icon_text_row_width(canvas, text, font, icon_scale)
    row_h = max(icon, line_height(font, 1.2))
    x = canvas.box[0] + (canvas.box_width - total) / 2
    paste_icon(canvas.image, icon_path, (x, y + (row_h - icon) / 2, icon, icon),
               fill=icon_fill or canvas.text_color)
    canvas.line(x + icon + gap, y + (row_h - line_height(font, 1.2)) / 2, text, font, 1.2)
    return row_h


def _title_font(canvas, text):
    size = min(canvas.vw(8), canvas.vh(8))
    width, _, _ = _icon_text_row_width(canvas, text, canvas.font(size), 1.1)
    if width > canvas.box_width:  # shrink long names to fit
        size *= canvas.box_width / width
    return canvas.font(size)


def _layout_centered(canvas, heights, gap):
    """Top y so that blocks of the given heights + gaps are vertically centered."""
    total = sum(heights) + gap * (len(heights) - 1)
    return canvas.box[1] + max(0, (canvas.box_height - total) / 2)


def draw_stars(dimensions, settings, repository, stars):
    canvas = PluginCanvas(dimensions, settings)
    title = f"GitHub/{repository}"
    title_font = _title_font(canvas, title)
    title_h = max(title_font.size * 1.1, line_height(title_font, 1.2))

    # .stars { font-size: 500% } of the 16px default, icon is 140px
    stars_font = canvas.font(80)
    stars_h = 140
    gap = canvas.vh(5)
    y = _layout_centered(canvas, [title_h, stars_h], gap)
    _draw_icon_text_row(canvas, y, title, title_font, LOGO)
    y += title_h + gap

    text = str(stars)
    star_icon = 140 * 18 / 24  # star occupies ~18/24 of its 140px viewBox
    inset = (140 - star_icon) / 2  # padding inside the star's 24px viewBox
    gap_x = stars_font.size * 0.2 + inset
    total = star_icon + gap_x + canvas.text_size(text, stars_font)[0]
    x = canvas.box[0] + (canvas.box_width - total) / 2
    paste_icon(canvas.image, STAR, (x, y + (stars_h - star_icon) / 2, star_icon, star_icon),
               fill=(0, 0, 0))  # the template hard-codes a black star
    canvas.line(x + star_icon + gap_x, y + (stars_h - line_height(stars_font, 1.2)) / 2,
                text, stars_font, 1.2)
    return canvas.image


def draw_sponsors(dimensions, settings, username, total_per_month):
    canvas = PluginCanvas(dimensions, settings)
    title = f"GitHub/{username}"
    title_font = _title_font(canvas, title)
    title_h = max(title_font.size * 1.1, line_height(title_font, 1.2))
    earnings = f"Earnings this month ${total_per_month}"
    earnings_font = canvas.fit_font(earnings, canvas.box_width, canvas.vh(12),
                                    max_size=min(canvas.vw(8), canvas.vh(8)))
    earnings_h = line_height(earnings_font, 1.2)
    gap = canvas.vh(5)
    y = _layout_centered(canvas, [title_h, earnings_h], gap)
    _draw_icon_text_row(canvas, y, title, title_font, LOGO)
    canvas.centered_text(y + title_h + gap, earnings, earnings_font, 1.2)
    return canvas.image


def draw_contributions(dimensions, settings, username, grid, month_positions, metrics):
    canvas = PluginCanvas(dimensions, settings)
    draw = canvas.draw
    title = f"GitHub/{username}"
    title_font = _title_font(canvas, title)
    title_h = max(title_font.size * 1.1, line_height(title_font, 1.2))
    gap = canvas.vh(5)

    # metrics: a row of three, or a column on portrait screens
    metric_title_font = canvas.font(min(canvas.vw(4), canvas.vh(5)))
    metric_value_font = canvas.font(min(canvas.vw(10), canvas.vh(12)))
    metric_h = line_height(metric_title_font, 1.2) + line_height(metric_value_font, 1.0)
    vertical = canvas.width / canvas.height <= 4 / 5
    metrics_h = (len(metrics) * metric_h + canvas.vh(2) * (len(metrics) - 1)) if vertical else metric_h

    # calendar grid: 53 week columns x 7 days, gap .3vw, square cells
    cols = max(1, len(grid))
    cell_gap = canvas.vw(0.3)
    cell = (canvas.box_width - cell_gap * (max(cols, 53) - 1)) / max(cols, 53)
    month_font = canvas.font(min(canvas.vw(3), canvas.vh(3)), "bold")
    month_h = line_height(month_font, 1.2)
    grid_h = month_h + cell_gap + 7 * cell + 6 * cell_gap

    y = _layout_centered(canvas, [title_h, metrics_h, grid_h], gap)
    _draw_icon_text_row(canvas, y, title, title_font, LOGO)
    y += title_h + gap

    if vertical:
        for metric in metrics:
            y = canvas.centered_text(y, metric["title"], metric_title_font, 1.2)
            y = canvas.centered_text(y, str(metric["value"]), metric_value_font, 1.0) + canvas.vh(2)
        y += gap - canvas.vh(2)
    else:
        col_w = canvas.box_width / max(1, len(metrics))
        for i, metric in enumerate(metrics):
            cx = canvas.box[0] + col_w * (i + 0.5)
            ny = canvas.line(cx, y, metric["title"], metric_title_font, 1.2, align="center")
            canvas.line(cx, ny, str(metric["value"]), metric_value_font, 1.0, align="center")
        y += metrics_h + gap

    # month labels (only when the month spans at least 3 columns, like the template)
    for idx, label in enumerate(month_positions):
        start = label["index"]
        next_idx = month_positions[idx + 1]["index"] if idx + 1 < len(month_positions) else len(grid)
        if next_idx - start >= 3:
            canvas.line(canvas.box[0] + start * (cell + cell_gap), y, label["name"], month_font, 1.2)
    y += month_h + cell_gap

    radius = max(0, canvas.vw(0.3))
    for wi, week in enumerate(grid):
        x = canvas.box[0] + wi * (cell + cell_gap)
        for di, day in enumerate(week):
            dy = y + di * (cell + cell_gap)
            draw.rounded_rectangle((x, dy, x + cell, dy + cell), radius=radius,
                                   fill=parse_color(day.get("color"), (235, 237, 240)))
    return canvas.image

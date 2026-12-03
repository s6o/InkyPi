"""Transport pictograms drawn with Pillow (bus, trolleybus, tram).

Front views in the style of the other plugin icons: solid shapes with see-through
windows. Drawn in a 100x100 unit space at 4x the target size and downscaled, so
they stay crisp at any font scale; returned as an 'L' alpha mask to paint in the
text color. Also used to build the plugin's icon.png (see build_plugin_icon).
"""

from functools import lru_cache

from PIL import Image, ImageDraw

SUPERSAMPLE = 4


class _Pen:
    """Draw in 0..100 unit coordinates on a square mask."""

    def __init__(self, size):
        self.size = size
        self.img = Image.new("L", (size, size), 0)
        self.draw = ImageDraw.Draw(self.img)

    def u(self, v):
        return v * self.size / 100

    def box(self, x0, y0, x1, y1):
        return [self.u(x0), self.u(y0), self.u(x1), self.u(y1)]

    def rect(self, x0, y0, x1, y1, radius=0, on=True):
        self.draw.rounded_rectangle(self.box(x0, y0, x1, y1), radius=self.u(radius), fill=255 if on else 0)

    def ellipse(self, x0, y0, x1, y1, on=True):
        self.draw.ellipse(self.box(x0, y0, x1, y1), fill=255 if on else 0)

    def line(self, points, width, on=True):
        self.draw.line([(self.u(x), self.u(y)) for x, y in points], fill=255 if on else 0,
                       width=max(1, round(self.u(width))), joint="curve")


def _bus_body(p, top, bottom=86):
    """Bus front: body, windscreen, destination sign, headlights, wheels, mirrors."""
    p.rect(14, top, 86, bottom - 6, radius=10)
    p.rect(20, top + 4, 80, top + 11, radius=2, on=False)           # destination sign
    p.rect(20, top + 15, 80, top + 38, radius=4, on=False)          # windscreen
    p.ellipse(22, bottom - 20, 31, bottom - 11, on=False)            # headlights
    p.ellipse(69, bottom - 20, 78, bottom - 11, on=False)
    p.rect(39, bottom - 17, 61, bottom - 13, radius=2, on=False)    # grille
    p.rect(20, bottom - 8, 33, bottom, radius=3)                     # wheels
    p.rect(67, bottom - 8, 80, bottom, radius=3)
    p.rect(7, top + 14, 12, top + 26, radius=2)                      # mirrors
    p.rect(88, top + 14, 93, top + 26, radius=2)


def _bus(p):
    _bus_body(p, 14)


def _trol(p):
    p.line([(42, 22), (24, 3)], 4)                                   # trolley poles
    p.line([(58, 22), (76, 3)], 4)
    _bus_body(p, 22, 92)


def _tram(p):
    p.line([(50, 22), (36, 11), (50, 3), (64, 11), (50, 22)], 3.5)   # pantograph
    p.line([(32, 3), (68, 3)], 3.5)
    p.rect(18, 22, 82, 86, radius=12)
    p.rect(25, 29, 75, 54, radius=4, on=False)                       # windscreen
    p.rect(38, 59, 62, 65, radius=2, on=False)                       # line number box
    p.ellipse(25, 69, 33, 77, on=False)                              # lights
    p.ellipse(67, 69, 75, 77, on=False)
    p.rect(26, 86, 74, 91)                                           # bogie
    p.rect(8, 93, 92, 97, radius=2)                                  # rail


DRAWERS = {"bus": _bus, "trol": _trol, "tram": _tram}


@lru_cache(maxsize=32)
def icon_mask(transport, size):
    """Antialiased 'L' mask (255 = ink) of a transport pictogram, size x size px."""
    size = max(1, int(size))
    pen = _Pen(size * SUPERSAMPLE)
    DRAWERS.get(transport, _bus)(pen)
    return pen.img.resize((size, size), Image.LANCZOS)


def paste_icon(image, transport, xy, size, color):
    mask = icon_mask(transport, size)
    image.paste(Image.new("RGB", mask.size, color), (int(xy[0]), int(xy[1])), mask)


def build_plugin_icon(path, size=512):
    """Write the web UI icon (bus pictogram, black on transparent, like the other plugins)."""
    mask = icon_mask("bus", size)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    icon.putalpha(mask)
    icon.save(path)

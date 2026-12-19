"""Draw the app icon (station/assets/icon.ico): the chassis from above, in the wiring sheet's colors.

    python packaging/make_icon.py

Needs Pillow (requirements-build.txt). The generated icon is committed, so
this only needs running again to change the design.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "station" / "assets" / "icon.ico"
SIZE = 1920  # drawn large, then downsampled; a whole multiple of most icon sizes, for clean edges
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)  # what Windows asks for at 100-200% scaling
PAPER, SHEET, RULE, INK, HIGHLIGHT, OK = "#11171B", "#182026", "#33414B", "#E4EAEE", "#F5C518", "#69DB7C"


def rotated_box(cx: float, cy: float, half_length: float, half_width: float, angle_deg: float):
    a = math.radians(angle_deg)
    ux, uy, px, py = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
    return [(cx + ux * sl * half_length + px * sw * half_width, cy + uy * sl * half_length + py * sw * half_width)
            for sl, sw in ((1, 1), (-1, 1), (-1, -1), (1, -1))]


def draw(icon_size: int) -> Image.Image:
    """The icon at one size. The wheel rings are kept about a pixel thick, so small icons stay sharp."""
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    s = SIZE / 1000
    ring = min(45, max(18, 1200 / icon_size))  # any thicker and it crowds the wheel
    d.rounded_rectangle((20 * s, 20 * s, 980 * s, 980 * s), radius=180 * s, fill=PAPER)

    # Chassis: four pods joined by a body that is slimmer between them.
    pods = ((285, 285), (715, 285), (285, 715), (715, 715))
    d.rounded_rectangle((210 * s, 210 * s, 790 * s, 790 * s), radius=60 * s, fill=SHEET, outline=RULE, width=int(14 * s))
    for cx, cy in pods:
        r = 175
        d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), fill=SHEET, outline=INK, width=round(ring * s))
    # Wheels, all steered to the same angle, as swerve does.
    for cx, cy in pods:
        d.polygon([(x * s, y * s) for x, y in rotated_box(cx, cy, 105, 42, -45)], fill=INK)
    # The Orange Pi at the rear, in the selection yellow.
    d.rounded_rectangle((440 * s, 560 * s, 560 * s, 700 * s), radius=14 * s, fill=HIGHLIGHT)
    # Direction of travel.
    d.polygon([(500 * s, 300 * s), (450 * s, 390 * s), (550 * s, 390 * s)], fill=OK)
    return image.resize((icon_size, icon_size), Image.Resampling.BOX)


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    icons = [draw(size) for size in reversed(ICON_SIZES)]
    icons[0].save(OUT, sizes=[icon.size for icon in icons], append_images=icons[1:])
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

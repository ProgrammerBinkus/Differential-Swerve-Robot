"""Make the app icon (station/assets/icon.ico) from packaging/logo.png, the CAD line drawing.

    python packaging/make_icon.py

Needs Pillow (requirements-build.txt). The generated icon is committed, so
this only needs running again to change the logo.

The drawing's lines are about a pixel wide, so plain shrinking fades them to grey. Each icon size
is therefore made on its own, with the lines brightened. Below 40 pixels the detail would only be
noise, so those sizes show the drawing's silhouette with its four wheel openings instead.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

SOURCE = Path(__file__).resolve().parent / "logo.png"
OUT = Path(__file__).resolve().parent.parent / "station" / "assets" / "icon.ico"
SILHOUETTE_SIZES = (16, 20, 24, 32)
# Icon size -> how much to brighten the lines. Together these cover Windows' sizes at 100-200% scaling.
LINE_GAIN = {40: 3.0, 48: 3.0, 64: 2.6, 96: 2.2, 128: 1.9, 256: 1.6}
# The wheel openings in logo.png: centers, then the half width and half height they share.
WHEELS = ((508, 180), (932, 303), (264, 393), (687, 513))
WHEEL_RADII = (92, 50)
MARGIN = 0.03         # space left and right of the robot, as a share of the icon
CORNER = 0.16         # corner radius, as a share of the icon
OVERSAMPLE = 8        # for a smooth rounded corner


def load() -> tuple[Image.Image, Image.Image, tuple[int, int, int]]:
    """The line drawing and its silhouette, both cropped to the robot, plus the background color."""
    image = Image.open(SOURCE).convert("RGB")
    background = image.getpixel((5, 5))
    lines = ImageChops.difference(image, Image.new("RGB", image.size, background)).convert("L")
    low, high = lines.getextrema()
    lines = lines.point(lambda v: min(255, round(v * 255 / high)))
    solid = lines.point(lambda v: 255 if v > 60 else 0)
    outside = solid.filter(ImageFilter.MaxFilter(3))  # closes tiny gaps in the outline
    ImageDraw.floodfill(outside, (0, 0), 128)
    silhouette = outside.point(lambda v: 0 if v == 128 else 255)
    d = ImageDraw.Draw(silhouette)
    rx, ry = WHEEL_RADII
    for x, y in WHEELS:
        d.ellipse((x - rx, y - ry, x + rx, y + ry), fill=0)
    box = solid.getbbox()
    return lines.crop(box), silhouette.crop(box), background


def render(art: Image.Image, background: tuple[int, int, int], size: int, gain: float = 1.0) -> Image.Image:
    width = round(size * (1 - 2 * MARGIN))
    height = round(width * art.height / art.width)
    small = art.resize((width, height), Image.Resampling.LANCZOS)
    small = small.point(lambda v: min(255, round(v * gain)))
    mask = Image.new("L", (size, size), 0)
    mask.paste(small, ((size - width) // 2, (size - height) // 2))

    big = size * OVERSAMPLE
    tile = Image.new("L", (big, big), 0)
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, big - 1, big - 1), radius=CORNER * big, fill=255)
    icon = Image.composite(Image.new("RGB", (size, size), "white"), Image.new("RGB", (size, size), background), mask)
    icon.putalpha(tile.resize((size, size), Image.Resampling.LANCZOS))
    return icon


def main() -> None:
    lines, silhouette, background = load()
    icons = [render(lines, background, size, LINE_GAIN[size]) for size in sorted(LINE_GAIN, reverse=True)]
    icons += [render(silhouette, background, size) for size in sorted(SILHOUETTE_SIZES, reverse=True)]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    icons[0].save(OUT, sizes=[icon.size for icon in icons], append_images=icons[1:])
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

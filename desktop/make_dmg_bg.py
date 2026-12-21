"""The disk image window's background: cream, with a navy arrow from the app (left) to Applications (right).
Writes a 1x and a 2x PNG; build.sh joins them into one HiDPI TIFF."""
import sys
from PIL import Image, ImageDraw

W, H = 640, 400
NAVY, CREAM = (10, 48, 66), (255, 244, 224)


def draw(scale: int) -> Image.Image:
    im = Image.new("RGB", (W * scale, H * scale), CREAM)
    d = ImageDraw.Draw(im)
    s = scale
    y = 190 * s  # icon centres sit at y=190 in the window (see dmg_settings.py)
    x0, x1 = 250 * s, 390 * s
    d.line([(x0, y), (x1 - 18 * s, y)], fill=NAVY, width=6 * s)
    d.polygon([(x1, y), (x1 - 26 * s, y - 16 * s), (x1 - 26 * s, y + 16 * s)], fill=NAVY)
    return im


out = sys.argv[1]
draw(1).save(f"{out}/dmg-bg.png")
draw(2).save(f"{out}/dmg-bg-2x.png")

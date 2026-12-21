"""OtterCNC.icns from the brand mark (brand/OtterCNC-A3-Navy-Cream.svg, brand/BRAND.md), drawn by
AppKit at each iconset size with the macOS icon margin (a 1024 canvas holds an 824 rounded square).

  uv run python make_icon.py OUT.icns
  uv run python make_icon.py --portable icons/    icons/ottercnc.png (512, full bleed) for the
      Windows and Linux builds, which have no AppKit; build.sh turns it into OtterCNC.ico there.
      The PNG is committed: rerun this when the brand mark changes.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from AppKit import (NSBitmapImageRep, NSCompositingOperationSourceOver,
                    NSGraphicsContext, NSImage, NSMakeRect, NSPNGFileType, NSZeroRect)

SVG = Path(__file__).resolve().parent.parent / "brand" / "OtterCNC-A3-Navy-Cream.svg"
SIZES = [16, 32, 128, 256, 512]
MARGIN = 100 / 1024  # Apple's icon grid: content 824 of 1024


def render(img, px: int, out: Path, margin: float = MARGIN) -> None:
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(ctx)
    m = px * margin
    img.drawInRect_fromRect_operation_fraction_(NSMakeRect(m, m, px - 2 * m, px - 2 * m), NSZeroRect,
                                                NSCompositingOperationSourceOver, 1.0)
    NSGraphicsContext.restoreGraphicsState()
    out.write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, {})))


def main(out: str) -> None:
    img = NSImage.alloc().initWithContentsOfFile_(str(SVG))
    if img is None:
        raise SystemExit(f"AppKit could not read {SVG}")
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "OtterCNC.iconset"
        iconset.mkdir()
        for s in SIZES:
            render(img, s, iconset / f"icon_{s}x{s}.png")
            render(img, 2 * s, iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", out], check=True)


def portable(out_dir: str) -> None:
    img = NSImage.alloc().initWithContentsOfFile_(str(SVG))
    if img is None:
        raise SystemExit(f"AppKit could not read {SVG}")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    render(img, 512, Path(out_dir) / "ottercnc.png", margin=24 / 512)


if __name__ == "__main__":
    if sys.argv[1] == "--portable":
        portable(sys.argv[2])
    else:
        main(sys.argv[1])

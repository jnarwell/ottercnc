"""Top-view preview of a job as SVG (and PNG via Quick Look): stock, the areas each
operation cuts, and the tool-centre path, coloured by operation."""
from __future__ import annotations

import subprocess
from pathlib import Path

from cam.geom import polys

COLORS = ["#2a6fdb", "#d9480f", "#2b8a3e", "#ae3ec9", "#e67700", "#0b7285"]


def _poly_path(p, k, H) -> str:
    def ring(r):
        return "M" + " L".join(f"{x * k:.2f},{(H - y) * k:.2f}" for x, y in r.coords) + " Z"
    return " ".join([ring(p.exterior)] + [ring(i) for i in p.interiors])


def svg(stock, ops, scale: float = 6.0, margin: float = 6.0) -> str:
    """ops: list of (name, cut_area_geometry, moves) where moves = [(x, y, z, f), ...]."""
    W, H = stock.x + 2 * margin, stock.y + 2 * margin
    k = scale
    w_px, h_px = W * k, H * k + 24 * len(ops) + 10
    side = max(w_px, h_px)  # square canvas: Quick Look thumbnails are square and crop otherwise
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{side:.0f}" height="{side:.0f}" '
           f'viewBox="0 0 {side:.0f} {side:.0f}" style="background:#fff;font-family:Helvetica">',
           f'<g transform="translate({margin * k},{-margin * k})">',
           f'<rect x="0" y="{(H - stock.y) * k:.1f}" width="{stock.x * k:.1f}" height="{stock.y * k:.1f}" '
           f'fill="#e9ecef" stroke="#868e96"/>']
    for i, (name, area, moves) in enumerate(ops):
        c = COLORS[i % len(COLORS)]
        for p in polys(area) if area is not None else []:
            out.append(f'<path d="{_poly_path(p, k, H)}" fill="{c}" fill-opacity="0.18" fill-rule="evenodd"/>')
        pts, segs, cur = [], [], []
        for (x, y, z, f) in moves:
            down = z < 0
            if down:
                cur.append(f"{x * k:.2f},{(H - y) * k:.2f}")
            elif cur:
                segs.append(cur)
                cur = []
        if cur:
            segs.append(cur)
        for s in segs:
            if len(s) > 1:
                out.append(f'<polyline points="{" ".join(s)}" fill="none" stroke="{c}" stroke-width="0.8"/>')
    out.append("</g>")
    for i, (name, _, moves) in enumerate(ops):
        y = H * k + 20 + 24 * i
        out.append(f'<rect x="10" y="{y - 12}" width="14" height="14" fill="{COLORS[i % len(COLORS)]}"/>'
                   f'<text x="32" y="{y}" font-size="15">{name}</text>')
    out.append("</svg>")
    return "\n".join(out)


def write(stock, ops, path: Path, png: bool = True) -> Path:
    """Write the SVG and a PNG next to it (macOS Quick Look renders it). Returns the PNG."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg(stock, ops))
    if not png:
        return path
    subprocess.run(["qlmanage", "-t", "-s", "1400", "-o", str(path.parent), str(path)],
                   capture_output=True, check=False, timeout=60)
    png = path.parent / (path.name + ".png")
    return png


def result_png(hm, stock, areas, path: Path, px_per_mm: float = 10.0) -> Path:
    """Simulated part from the heightmap: grey = top face, darker = deeper, white = no
    stock; the art outline drawn in red on top. Shows whether cuts fill the art."""
    import cv2
    import numpy as np
    h = hm.h.T[::-1]  # rows = y, top row = high y
    img = np.full(h.shape + (3,), 255, np.uint8)
    deep = max(1e-6, -float(np.min(h[np.isfinite(h)], initial=0.0)))
    stock_px = np.isfinite(h)
    shade = np.clip(200 - 160 * (-h[stock_px]) / deep, 40, 200).astype(np.uint8)
    img[stock_px] = shade[:, None]
    s = px_per_mm * hm.res
    img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_NEAREST)
    H = img.shape[0]
    for area in areas:
        for p in polys(area) if area is not None else []:
            for r in [p.exterior, *p.interiors]:
                pts = np.array([[(x - hm.x0) * px_per_mm, H - (y - hm.y0) * px_per_mm] for x, y in r.coords])
                cv2.polylines(img, [pts.round().astype(np.int32)], True, (0, 0, 255), 1, cv2.LINE_AA)
    cv2.imwrite(str(path), img)
    return Path(path)

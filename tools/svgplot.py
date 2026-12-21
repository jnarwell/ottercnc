"""Tiny SVG plotter (no matplotlib in this env): points and lines on linear axes."""
from __future__ import annotations

import math
from dataclasses import dataclass
from html import escape

COLORS = ("#4c8dff", "#e5484d", "#3fb27f", "#e0a63a", "#a36bff", "#1fb6c1", "#8b949c")


@dataclass(frozen=True)
class Series:
    name: str
    xs: tuple[float, ...]
    ys: tuple[float, ...]
    line: bool = False
    dots: bool = True


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 5, 10) if m * mag >= raw), default=raw)
    start = math.ceil(lo / step) * step
    return [start + i * step for i in range(int((hi - start) / step) + 1)]


def plot(series: list[Series], title: str, xlabel: str, ylabel: str,
         w: int = 720, h: int = 400, hlines: tuple[float, ...] = ()) -> str:
    pts = [(x, y) for s in series for x, y in zip(s.xs, s.ys)
           if x is not None and y is not None and x == x and y == y]
    if not pts:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="60"><text x="10" y="30">{escape(title)}: no data</text></svg>'
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min([p[1] for p in pts] + list(hlines)), max([p[1] for p in pts] + list(hlines))
    if x1 == x0:
        x0, x1 = x0 - 1, x1 + 1
    pad = (y1 - y0) * 0.08 or 1.0
    y0, y1 = y0 - pad, y1 + pad
    L, R, T, B = 64, 16, 34, 46
    pw, ph = w - L - R, h - T - B

    def X(v: float) -> float:
        return L + (v - x0) / (x1 - x0) * pw

    def Y(v: float) -> float:
        return T + (1 - (v - y0) / (y1 - y0)) * ph

    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="system-ui,sans-serif" font-size="11">',
         f'<rect width="{w}" height="{h}" fill="#1d2125"/>',
         f'<text x="{L}" y="20" fill="#e6e8ea" font-size="13" font-weight="600">{escape(title)}</text>']
    for v in _ticks(x0, x1):
        o.append(f'<line x1="{X(v):.1f}" y1="{T}" x2="{X(v):.1f}" y2="{T + ph}" stroke="#2c3238"/>'
                 f'<text x="{X(v):.1f}" y="{T + ph + 14}" fill="#8b949c" text-anchor="middle">{v:g}</text>')
    for v in _ticks(y0, y1):
        o.append(f'<line x1="{L}" y1="{Y(v):.1f}" x2="{L + pw}" y2="{Y(v):.1f}" stroke="#2c3238"/>'
                 f'<text x="{L - 6}" y="{Y(v) + 4:.1f}" fill="#8b949c" text-anchor="end">{v:g}</text>')
    for v in hlines:
        o.append(f'<line x1="{L}" y1="{Y(v):.1f}" x2="{L + pw}" y2="{Y(v):.1f}" stroke="#8b949c" stroke-dasharray="4 4"/>')
    o.append(f'<text x="{L + pw / 2}" y="{h - 8}" fill="#8b949c" text-anchor="middle">{escape(xlabel)}</text>'
             f'<text x="14" y="{T + ph / 2}" fill="#8b949c" text-anchor="middle" transform="rotate(-90 14 {T + ph / 2})">{escape(ylabel)}</text>')
    for i, s in enumerate(series):
        c = COLORS[i % len(COLORS)]
        good = [(x, y) for x, y in zip(s.xs, s.ys) if x is not None and y is not None and x == x and y == y]
        if s.line and len(good) > 1:
            d = " ".join(f"{'M' if k == 0 else 'L'}{X(x):.1f},{Y(y):.1f}" for k, (x, y) in enumerate(good))
            o.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="1.5"/>')
        if s.dots:
            o.extend(f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="2.6" fill="{c}"/>' for x, y in good)
        o.append(f'<rect x="{L + pw - 150}" y="{T + 6 + i * 15}" width="10" height="10" fill="{c}"/>'
                 f'<text x="{L + pw - 135}" y="{T + 15 + i * 15}" fill="#e6e8ea">{escape(s.name)}</text>')
    o.append("</svg>")
    return "".join(o)

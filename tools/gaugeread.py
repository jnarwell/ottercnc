"""Read the force gauge's LCD from the camera: seven-segment digits, last digit = tenths.

Method (2026-12-18 rebuild; the fixed-point segment sampler accepted 11 wrong values in 49):
  1. Warp the display into a canonical frame from the "N" label's position and zoom:
     u, v in fixture px relative to N, horizontal scale = zoom x squeeze (the display is
     often turned away from the camera, which foreshortens it horizontally).
  2. Black-hat filter: dark thin strokes (segments) come out positive on a ~0 background, so
     the backlight being on or off, glare streaks and vignetting mostly cancel. The window's
     own dark border lines are found and masked out.
  3. Every digit position (hundreds, tens, ones, tenths) is matched against the same glyph
     set -- 0-9 and a minus, harvested from labelled real frames -- with a small local search,
     so per-position drift (perspective) is found from the image rather than assumed. The
     "1" on this display is its own narrow slanted bar pair; it is just another glyph.
  4. A frame is accepted only if every check passes: each non-blank cell matches one glyph
     clearly better than every other, the fit leaves no unexplained stroke (a half-dark
     segment mid-change, an extra or missing segment), all digits share one contrast and sit
     on one line at one pitch, blanks only lead, and the text is a well-formed number.
     Rejecting is safe (the test re-reads); accepting a wrong number is not.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from camera import Frame

# what the reader needs at run time ships with the code (public source and app alike); the test
# photos stay in fixtures/ (hunt2 learn M4: a dated fixture file was left out of both)
TEMPLATES = Path(__file__).parent / "gaugeread_templates"
FIXTURE = TEMPLATES / "n-label.png"  # the "N" label template (cropped from the 2026-12-17 frame)
GLYPH_FILE = TEMPLATES / "glyphs.npz"  # harvested digit templates (harvest_glyphs)

# --- canonical geometry (fixture px relative to the N label, squeeze 1 = 2026-12-17 frame) ---
K = 0.5  # canonical px per fixture px
PITCH = 153.0  # digit pitch
ONES_U = 71.0  # ones-digit cell centre
CELLS = (("hundreds", -2), ("tens", -1), ("ones", 0), ("tenths", 1))
CELL_HALF_U = 68.0  # half width of a digit cell (slanted digits included)
CELL_V = (14.0, 128.0)  # top of segment a .. lowest visible part (d is behind the bezel)
SEARCH_U, SEARCH_V = 14.0, 10.0  # how far each cell may sit from where the geometry puts it
U_RANGE = (ONES_U - 2 * PITCH - CELL_HALF_U - SEARCH_U - 6, ONES_U + PITCH + CELL_HALF_U + SEARCH_U + 40)
V_RANGE = (0.0, 180.0)
BORDER_V = (100.0, 178.0)  # where the window's bottom border may be
BORDER_U_MIN = 200.0  # right border, if visible, is right of this
GLYPHS = "0123456789-"
BH_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

# --- acceptance thresholds (calibrated on the training set, tools/fixtures/gauge-train) ---
MIN_CONTRAST = 2.5  # black-hat grey levels of a lit segment (backlight off gives ~6-12)
MIN_COS = 0.80  # normalised fit of the chosen glyph
MIN_MARGIN = 0.02  # chosen glyph's fit minus the runner-up's
SEG_ON, SEG_OFF, SEG_MAX = 0.60, 0.15, 1.8  # segment darkness / frame contrast: lit, unlit, too dark
SEG_BLANK = 0.22  # a blank leading cell: no segment darker than this
GLARE_BAND = (0.75, 1.3)  # face brightness at a segment / display median where "unlit" is trusted
OFF_FLOOR = 2.0  # grey levels: with the backlight off, black-hat noise alone reaches ~1.7
STEADY_FRAMES = 3  # the live reader reports a value only once this many frames in a row read it
BLANK_E = 0.09  # cell darkness (fraction of an "8") below which a leading cell is blank
LIT_E = 0.12  # ... and above which it must be a glyph; between = reject
SLACK, SLACK_Y = 2, 1  # map px a cell may sit off the rigid layout (perspective)
PITCH_TRIES = 3  # reads at successively measured squeezes before giving up
PITCH_REDO = 0.025  # re-warp with the measured pitch when it is off by more than this


@dataclass(frozen=True)
class GaugeSample:
    idx: int
    t: float
    newton: float  # nan if unreadable
    text: str  # what was decoded, e.g. "3.1", "?.1"
    margin: float  # how clearly the chosen glyphs won (0..1, cosine margin)


# ---------------------------------------------------------------- canonical warp + filter

def _canvas_size() -> tuple[int, int]:
    return (int(round((U_RANGE[1] - U_RANGE[0]) * K)), int(round((V_RANGE[1] - V_RANGE[0]) * K)))


def canonical(gray: np.ndarray, n_at: tuple[float, float], scale: float, squeeze: float) -> np.ndarray:
    """The display warped so that the N label is at u=v=0, 1 fixture px = K canonical px."""
    hs, vs = scale * squeeze, scale
    m = np.array([[hs / K, 0, n_at[0] + hs * U_RANGE[0]], [0, vs / K, n_at[1] + vs * V_RANGE[0]]], np.float32)
    return cv2.warpAffine(gray, m, _canvas_size(), flags=cv2.INTER_AREA | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)


def _cx(u: float) -> float:
    return (u - U_RANGE[0]) * K


def _cy(v: float) -> float:
    return (v - V_RANGE[0]) * K


def background(canon: np.ndarray) -> np.ndarray:
    """The display face with the strokes filled in (morphological closing): its local
    brightness. Glare shows here as a bright band."""
    return cv2.morphologyEx(cv2.GaussianBlur(canon, (3, 3), 0), cv2.MORPH_CLOSE, BH_KERNEL)


def blackhat(canon: np.ndarray, bg: np.ndarray | None = None) -> np.ndarray:
    """Dark strokes as positive values; the window border lines masked to zero."""
    c = cv2.GaussianBlur(canon, (3, 3), 0)
    bg = cv2.morphologyEx(c, cv2.MORPH_CLOSE, BH_KERNEL) if bg is None else bg
    b = (bg.astype(np.float32) - c.astype(np.float32))
    x0, x1 = int(_cx(ONES_U - PITCH)), int(_cx(ONES_U + PITCH))
    y0, y1 = int(_cy(BORDER_V[0])), min(b.shape[0], int(_cy(BORDER_V[1])))
    rows = cv2.blur(b[y0:y1, x0:x1], (1, 3)).mean(axis=1) if y1 > y0 else np.zeros(0)
    if rows.size and rows.max() > 3.0 * max(1.0, float(np.median(rows))):
        b[y0 + int(np.argmax(rows)) - 4:, :] = 0  # the bottom border, and the bezel below it
    xa = int(_cx(BORDER_U_MIN))
    yb0, yb1 = int(_cy(CELL_V[0])), int(_cy(CELL_V[1]))
    cols = b[yb0:yb1, xa:].mean(axis=0)
    if cols.size and cols.max() > 4.0 * max(1.0, float(np.median(cols))) and cols.max() > 6.0:
        b[:, xa + int(np.argmax(cols)) - 5:] = 0  # the right border
    return b


# ---------------------------------------------------------------- glyph templates + segment masks

# lit segments per glyph: a b' c' e f g L  (b', c' = the parts of b, c the narrow "1" does not
# cover; L = the "1" bars' own left part; d is hidden behind the bezel from this camera)
SEGS = "abcefgL"
PATTERN = {"0": "1111100", "1": "0000001", "2": "1101010", "3": "1110010", "4": "0110110",
           "5": "1010110", "6": "1011110", "7": "1110000", "8": "1111110", "9": "1110110",
           "-": "0000010", " ": "0000000"}

_GLYPHS: dict[str, np.ndarray] | None = None
_MASKS: dict[str, np.ndarray] | None = None


def _tpl_shape() -> tuple[int, int]:
    return (int(round((CELL_V[1] - CELL_V[0]) * K)), int(round(2 * CELL_HALF_U * K)))


def segment_masks(t: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Segment regions: the six visible segments are the 8 template's own parts; L is the
    narrow "1"'s bar pair (it overlaps b and c, shifted left, so a "1" is told by a e f g off)."""
    parts = _segment_parts(t["8"])
    m = {s: v > 0.5 for s, v in parts.items()}
    m["L"] = t["1"] > 0.5
    return m


def glyphs() -> dict[str, np.ndarray]:
    global _GLYPHS, _MASKS
    if _GLYPHS is None:
        if not GLYPH_FILE.exists():
            raise RuntimeError(f"gauge glyph templates missing: {GLYPH_FILE} (run harvest_glyphs)")
        z = np.load(GLYPH_FILE)
        _GLYPHS = {g: z[g].astype(np.float32) for g in GLYPHS}
        _MASKS = segment_masks(_GLYPHS)
    return _GLYPHS


def masks() -> dict[str, np.ndarray]:
    glyphs()
    return _MASKS


def _cell_box(k: int, du: float = 0.0, dv: float = 0.0) -> tuple[int, int]:
    """Top-left canonical px of cell k's template box, displaced by (du, dv) fixture px."""
    return (int(round(_cx(ONES_U + k * PITCH - CELL_HALF_U + du))), int(round(_cy(CELL_V[0] + dv))))


def _search() -> tuple[int, int]:
    return int(round(SEARCH_U * K)), int(round(SEARCH_V * K))


def _maps(b: np.ndarray, tpls: dict[str, np.ndarray], gl: str) -> dict[int, tuple[int, int, np.ndarray]]:
    """Per cell in the canvas: (x0, y0, R[glyph, dy, dx]) normalised correlation of each glyph
    at every placement within the search box."""
    th, tw = _tpl_shape()
    sx, sy = _search()
    out = {}
    for _, k in CELLS:
        x0, y0 = _cell_box(k, -SEARCH_U, -SEARCH_V)
        if x0 < 0 or y0 < 0 or x0 + tw + 2 * sx >= b.shape[1] or y0 + th + 2 * sy >= b.shape[0]:
            continue
        win = b[y0:y0 + th + 2 * sy + 1, x0:x0 + tw + 2 * sx + 1]
        out[k] = (x0, y0, np.stack([cv2.matchTemplate(win, tpls[g], cv2.TM_CCORR_NORMED) for g in gl]))
    return out


YSTEP = 2  # map px per cell the digits may step down/up (the display slightly rotated)


def _layout(env: dict[int, np.ndarray], use: list[int]) -> tuple[int, int, int, int, float]:
    """Rigid placement of the cells: (x of the ones cell, x step per cell, y of the ones cell,
    y step per cell, score) in map px, maximising the summed envelope (pooled over the slack)
    of the cells in `use`. Each cell may then move SLACK px off it (perspective)."""
    sx, sy = _search()
    h, w = 2 * sy + 1, 2 * sx + 1
    kern = np.ones((2 * SLACK_Y + 1, 2 * SLACK + 1), np.uint8)
    xo, xs, yo, ys = np.meshgrid(np.arange(w), np.arange(-sx, sx + 1), np.arange(h),
                                 np.arange(-YSTEP, YSTEP + 1), indexing="ij")
    total = np.zeros(xo.shape, np.float32)
    ok = np.ones(xo.shape, bool)
    for k in use:
        pk = cv2.dilate(env[k], kern)
        x, y = xo + k * xs, yo + k * ys
        inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        ok &= inside
        total += np.where(inside, pk[np.clip(y, 0, h - 1), np.clip(x, 0, w - 1)], 0)
    total = np.where(ok, total, -1e9)
    i = np.unravel_index(int(np.argmax(total)), total.shape)
    return int(xo[i]), int(xs[i]), int(yo[i]), int(ys[i]), float(total[i])


# ---------------------------------------------------------------- one cell, placed

@dataclass
class CellFit:
    name: str
    glyph: str = ""  # "0".."9", "-", " " (blank), "?" (rejected), "" (not in view)
    cos: float = 0.0
    margin: float = 0.0
    runner: str = ""
    segs: tuple = ()  # segment darkness / frame contrast, in SEGS order
    bg: tuple = ()  # local face brightness at each segment / the display's median
    energy: float = 0.0  # darkness in the cell, fraction of a full "8"
    x: int = 0  # placement in map px
    y: int = 0
    why: str = ""


def _place(b: np.ndarray, k: int, x0: int, y0: int, r: np.ndarray, x: int, y: int,
           gl: str) -> tuple[int, int, list]:
    """Best placement of each glyph within SLACK px of (x, y); returns the winner's placement
    and [(cos, glyph)] sorted best first."""
    h, w = r.shape[1:]
    ya, yb, xa, xb = max(0, y - SLACK_Y), min(h, y + SLACK_Y + 1), max(0, x - SLACK), min(w, x + SLACK + 1)
    sub = r[:, ya:yb, xa:xb]
    flat = sub.reshape(len(gl), -1)
    i = flat.argmax(axis=1)
    scores = sorted(((float(flat[j, i[j]]), gl[j]) for j in range(len(gl))), reverse=True)
    jbest = gl.index(scores[0][1])
    py, px = np.unravel_index(int(i[jbest]), sub.shape[1:])
    return xa + int(px), ya + int(py), scores


def _segments(b: np.ndarray, x0: int, y0: int, x: int, y: int) -> np.ndarray:
    th, tw = _tpl_shape()
    p = b[y0 + y:y0 + y + th, x0 + x:x0 + x + tw]
    m = masks()
    return np.array([float(p[m[s]].mean()) if p.shape == m[s].shape else 0.0 for s in SEGS])


def _energy(b: np.ndarray, x0: int, y0: int, x: int, y: int) -> float:
    th, tw = _tpl_shape()
    p = b[y0 + y:y0 + y + th, x0 + x:x0 + x + tw]
    return float(np.sum(p * p))


# ---------------------------------------------------------------- whole display

def _in_view(gray: np.ndarray, n_at: tuple[float, float], scale: float, squeeze: float, k: int) -> bool:
    ul = ONES_U + k * PITCH - CELL_HALF_U - SEARCH_U
    ur = ONES_U + k * PITCH + CELL_HALF_U + SEARCH_U
    xl, xr = n_at[0] + scale * squeeze * ul, n_at[0] + scale * squeeze * ur
    vt, vb = n_at[1] + scale * (CELL_V[0] - SEARCH_V), n_at[1] + scale * (CELL_V[1] + SEARCH_V)
    return xl >= 0 and xr <= gray.shape[1] and vt >= 0 and vb <= gray.shape[0]


def _lit_cells(b: np.ndarray, maps: dict, view: list[int]) -> list[int]:
    """Cells with strokes in them (always the ones and tenths): these steer the layout."""
    th, tw = _tpl_shape()
    sx, sy = _search()
    e = {k: float(np.sum(b[maps[k][1]:maps[k][1] + th + 2 * sy, maps[k][0]:maps[k][0] + tw + 2 * sx] ** 2))
         for k in view}
    ref = max(e.get(0, 0.0), e.get(1, 0.0), 1e-6)
    return [k for k in view if k in (0, 1) or e[k] > 0.15 * ref]


def read_cells(gray: np.ndarray, n_at: tuple[float, float], scale: float = 1.0,
               squeeze: float = 1.0, hundreds_blank: bool = False, arrow_off: bool = False
               ) -> tuple[float, str, float, list[CellFit], float]:
    """(newton, text, margin, cells, measured squeeze). Rejected frames give nan; the text
    then has '?' where a position failed (or says which global check failed).
    `arrow_off`: the caller vouches that the up (minus) arrow is not lit when its area is out
    of view (recorder crops; never the live reader).
    `hundreds_blank`: the caller vouches that the hundreds place is blank when it is out of
    the image (a recorder crop, which cannot show it); otherwise 10.0+ needs it in view."""
    tpls, gl = glyphs(), GLYPHS
    canon = canonical(gray, n_at, scale, squeeze)
    bgimg = background(canon)
    b = blackhat(canon, bgimg)
    maps = _maps(b, tpls, gl)
    fits = [CellFit(name) for name, _ in CELLS]
    nan = float("nan")
    if 0 not in maps or 1 not in maps:
        return nan, "?view", 0.0, fits, squeeze
    view = [k for _, k in CELLS if k in maps and _in_view(gray, n_at, scale, squeeze, k)]
    env = {k: maps[k][2].max(axis=0) for k in view}
    lit_cells = _lit_cells(b, maps, view)
    xo, step, yo, ystep, _ = _layout(env, lit_cells)
    measured = squeeze * (PITCH + step / K) / PITCH
    # place every cell on the layout; classify against every glyph there
    for f, (_, k) in zip(fits, CELLS):
        if k not in view:
            f.why = "out of view"
            continue
        x0, y0, r = maps[k]
        x, y = xo + k * step, yo + k * ystep
        if k not in lit_cells:  # no strokes to place: look where the layout nearly puts it
            x, y = int(np.clip(x, 0, r.shape[2] - 1)), int(np.clip(y, 0, r.shape[1] - 1))
        if not (0 <= x < r.shape[2] and 0 <= y < r.shape[1]):
            f.glyph, f.why = "?", "off the layout"
            continue
        f.x, f.y, scores = _place(b, k, x0, y0, r, x, y, gl)
        (f.cos, f.glyph), (c1, f.runner) = scores[0], scores[1]
        f.margin = f.cos - c1
        f.segs = tuple(_segments(b, x0, y0, f.x, f.y))
        f.bg = tuple(_segments(bgimg.astype(np.float32), x0, y0, f.x, f.y))
        f.energy = _energy(b, x0, y0, f.x, f.y)
    # frame contrast: the lit segments of the ones and tenths digits
    lit = [s for f in fits[2:] for s, on in zip(f.segs, PATTERN.get(f.glyph, "")) if on == "1"]
    cref = float(np.median(lit)) if lit else 0.0
    if cref < MIN_CONTRAST:
        return nan, "dark", 0.0, fits, measured
    full8 = float(np.sum(tpls["8"] ** 2)) * cref * cref
    seg_off = max(SEG_OFF, OFF_FLOOR / cref)
    bref = float(np.median([x for f in fits if f.bg for x in f.bg[:6]]))
    for f in fits:
        if f.glyph in ("", "?"):
            continue
        v = np.array(f.segs) / cref
        bgr = np.array(f.bg) / max(bref, 1.0)
        f.bg = tuple(np.round(bgr, 2))
        # an unlit segment is only known to be unlit where the face looks like the rest of the
        # display: under glare (or a deep shadow) it may be a washed-out lit one (0.0 -> "7.0")
        unsure = (bgr < GLARE_BAND[0]) | (bgr > GLARE_BAND[1])
        f.segs, f.energy = tuple(np.round(v, 2)), f.energy / full8
        if f.name in ("hundreds", "tens") and f.energy < BLANK_E and v.max() < SEG_BLANK:
            f.glyph = " "
            if np.any(unsure[:6]):
                f.glyph, f.why = "?", "glare over a blank place"
            continue
        pat = np.array([c == "1" for c in PATTERN[f.glyph]])
        # the "1" bars overlap b and c: a "1" is checked on a e f g (+ its bars), others ignore L
        chk = np.array([(sg not in "bc") if f.glyph == "1" else (sg != "L") for sg in SEGS])
        if f.energy < LIT_E:
            f.glyph, f.why = "?", f"faint ({f.energy:.3f})"
        elif np.any(unsure & ~pat & chk):
            f.glyph, f.why = "?", "glare over an unlit segment " + "".join(
                sg for sg, u in zip(SEGS, unsure & ~pat & chk) if u)
        elif f.cos < MIN_COS:
            f.glyph, f.why = "?", f"no glyph fits ({f.cos:.2f})"
        elif f.margin < MIN_MARGIN:
            f.glyph, f.why = "?", f"ambiguous with {f.runner} ({f.margin:.3f})"
        elif np.any(v[pat & chk] < SEG_ON) or np.any(v[~pat & chk] > seg_off) or np.any(v > SEG_MAX):
            f.glyph, f.why = "?", "segments " + "".join(
                "#" if x >= SEG_ON else ("." if x <= seg_off else "~") for x in v)
    # Structure: no digit can stand left of a leading blank, so whatever the hundreds place
    # seems to hold when the tens place is a clean blank is not on the display (2026-12-18
    # 15:51: the window's dark left edge sat in the hundreds box of every 0.0 frame).
    # Only a clean blank counts: an ambiguous tens ("?") keeps the frame rejected.
    if fits[1].glyph == " " and fits[0].glyph not in ("", " "):
        fits[0].glyph, fits[0].why = " ", f"blank: the tens place is blank (was {fits[0].why or fits[0].glyph})"
    shown = [f for f in fits if f.glyph != ""]
    raw = "".join(f.glyph for f in shown)
    margin = min((f.margin for f in shown if f.glyph not in (" ", "?")), default=0.0)
    body = raw.lstrip(" ")
    text = (body[:-1] + "." + body[-1]) if len(body) >= 2 else ("?" + body)
    if "?" in raw:
        return nan, text.replace(" ", "_"), margin, fits, measured
    # well-formed: blanks only lead, a minus only first, no leading zero, tenths and ones present
    digits = body[1:] if body.startswith("-") else body
    if " " in body or "-" in digits or len(digits) < 2 or (len(digits) > 2 and digits[0] == "0"):
        return nan, "?form " + text, margin, fits, measured
    if fits[0].glyph == "" and len(digits) > 2 and not hundreds_blank:
        # the hundreds place is out of view: "12.3" could be "112.3" -- only safe if the tens is blank
        return nan, "?hundreds " + text, margin, fits, measured
    if not arrow_off and float(text) != 0.0:  # the sign (see arrow_state); zero has none
        sign = arrow_state(gray, n_at, scale, squeeze, face=bref)
        if sign == "up":
            text = "-" + text.strip()
        elif sign != "none":
            return nan, f"?arrow {sign} " + text, margin, fits, measured
    return float(text), text, margin, fits, measured


def decode(gray: np.ndarray, n_at: tuple[float, float], scale: float = 1.0,
           squeeze: float = 1.0, hundreds_blank: bool = False,
           arrow_off: bool = False) -> tuple[float, str, float]:
    """(newton, text, margin) from the frame, the N label at n_at, display `scale` x the fixture.
    If the digits' measured pitch says the squeeze is off, re-reads at the measured one (up to
    PITCH_TRIES times); a read whose pitch never settles is rejected.
    `hundreds_blank`: see read_cells (only for crops that cannot show the hundreds place)."""
    for _ in range(PITCH_TRIES):
        n, text, margin, _, sq = read_cells(gray, n_at, scale, squeeze, hundreds_blank, arrow_off)
        if abs(sq / squeeze - 1.0) <= PITCH_REDO:
            return n, text, margin
        squeeze = sq
    return float("nan"), "?pitch", margin


SQUEEZES = np.arange(0.70, 1.30, 0.02)


def fit_squeeze(gray: np.ndarray, n_at: tuple[float, float], scale: float) -> float:
    """Horizontal foreshortening of the display: the squeeze whose layout the ones and tenths
    digits fit best, refined once by their measured pitch. 1.0 if nothing fits."""
    return _fit_squeeze(gray, n_at, scale)[1]


ZOOMS = np.arange(0.88, 1.32, 0.04)  # digit size / what the N label's size predicts
DVS = np.arange(-30.0, 21.0, 10.0)  # digits' vertical offset from where the N label puts them
VIEW_SQUEEZES = np.arange(0.80, 1.22, 0.04)


def fit_view(gray: np.ndarray, n_at: tuple[float, float], scale: float) -> tuple[float, float, float]:
    """(scale, dv, squeeze) of the digits themselves. The N label is printed apart from the
    digits, so when the camera moves its size and place predict theirs only roughly (2026-12-18
    new camera position: digits ~15% larger and higher than the label said). Searches digit
    zoom and vertical offset (fixture px) and squeeze for the best digit layout."""
    best = (-1.0, scale, 0.0, 1.0)
    for z in ZOOMS:
        for dv in DVS:
            at = (n_at[0], n_at[1] + dv * scale)
            sc, q = _fit_squeeze(gray, at, scale * float(z), VIEW_SQUEEZES)
            if sc > best[0]:
                best = (sc, scale * float(z), float(dv), q)
    _, sz, dv, _ = best
    at = (n_at[0], n_at[1] + dv * scale)
    sc, q = _fit_squeeze(gray, at, sz)  # fine squeeze at the chosen zoom
    return sz, dv, q


def _fit_squeeze(gray: np.ndarray, n_at: tuple[float, float], scale: float,
                 squeezes: np.ndarray | None = None) -> tuple[float, float]:
    tpls = glyphs()
    best = (-1.0, 1.0)
    for q in (SQUEEZES if squeezes is None else squeezes):
        b = blackhat(canonical(gray, n_at, scale, float(q)))
        maps = _maps(b, tpls, GLYPHS)
        if 0 not in maps or 1 not in maps:
            continue
        view = [k for _, k in CELLS if k in maps and _in_view(gray, n_at, scale, float(q), k)]
        env = {k: maps[k][2].max(axis=0) for k in view}
        lit = _lit_cells(b, maps, view)
        _, step, _, _, score = _layout(env, lit)
        score /= len(lit)
        score -= 0.01 * abs(step)  # prefer the squeeze that needs no pitch correction
        if score > best[0]:
            best = (score, float(q) * (PITCH + step / K) / PITCH)
    return best


# ---------------------------------------------------------------- harvesting templates

def _segment_parts(t8: np.ndarray) -> dict[str, np.ndarray]:
    """The six visible segments of an "8" template, as separate weight maps (a b c e f g)."""
    n, lab, _, cen = cv2.connectedComponentsWithStats((t8 > 0.6).astype(np.uint8), connectivity=4)
    if n - 1 != 6:
        raise RuntimeError(f"the 8 template splits into {n - 1} parts, not 6 segments")
    order = sorted(range(1, n), key=lambda i: cen[i][1])  # top to bottom: a, (f b), g, (e c)
    a, up, g, low = order[0], sorted(order[1:3], key=lambda i: cen[i][0]), order[3], \
        sorted(order[4:6], key=lambda i: cen[i][0])
    ids = {"a": a, "f": up[0], "b": up[1], "g": g, "e": low[0], "c": low[1]}
    grow = np.ones((3, 3), np.uint8)
    return {s: np.where(cv2.dilate((lab == i).astype(np.uint8), grow) > 0, t8, 0).astype(np.float32)
            for s, i in ids.items()}


def _synthetic(t8: np.ndarray) -> dict[str, np.ndarray]:
    """Every glyph but "1" composed from the 8's own segments: one shared cell frame."""
    parts = _segment_parts(t8)
    out = {}
    for gch, pat in PATTERN.items():
        if gch in (" ", "1"):
            continue
        on = [s for s, bit in zip(SEGS, pat) if bit == "1" and s != "L"]
        out[gch] = np.max(np.stack([parts[s] for s in on]), axis=0)
    return out


def harvest_glyphs(frames: list[tuple[np.ndarray, tuple[float, float], float, str]],
                   out: Path = GLYPH_FILE, seed: dict[str, np.ndarray] | None = None) -> dict:
    """Build glyph templates from labelled frames [(gray, n_at, scale, truth "12.3")].

    Alignment uses glyphs composed from one "8"'s segments (so every glyph lands in the same
    cell frame and the segment masks mean the same thing for all of them); "1" cells are cut
    where the layout of the frame's other digits puts them. Each frame's squeeze and layout
    are fitted to its true digits. Crops are normalised by the frame's stroke contrast and
    median-combined per glyph whatever position they came from (so the set is position-
    independent). Minus = segment g alone: no real frame showed one. `seed` gives the "8"
    (default: the stored templates)."""
    global _GLYPHS, _MASKS
    th, tw = _tpl_shape()
    sx, sy = _search()
    t8 = (seed or glyphs())["8"]
    if t8.shape != (th, tw):
        t8 = cv2.resize(t8, (tw, th))
    align = _synthetic(t8)

    def placed(gray, n_at, scale, q, truth, one_tpl):
        b = blackhat(canonical(gray, n_at, scale, q))
        chars = truth.replace(".", "").rjust(len(CELLS))
        cells = [(k, ch) for (_, k), ch in zip(CELLS, chars) if ch != " "]
        tp = dict(align, **{"1": one_tpl if one_tpl is not None else align["8"]})  # 8: placeholder
        gl = "".join(sorted({ch for _, ch in cells}))
        maps = _maps(b, tp, gl) if gl else {}
        cells = [(k, ch) for k, ch in cells if k in maps]
        anchors = [k for k, ch in cells if ch != "1"]
        if len(anchors) < 1:
            return -1e9, []
        env = {k: maps[k][2][gl.index(ch)] for k, ch in cells}
        if len(anchors) == 1:  # one placed digit: pitch from the squeeze alone
            e = env[anchors[0]]
            y, xo = np.unravel_index(int(e.argmax()), e.shape)
            xo, step, y, ys, score = int(xo), 0, int(y), 0, float(e.max())
        else:
            xo, step, y, ys, score = _layout(env, anchors)
        crops = []
        for k, ch in cells:
            x0, y0, r = maps[k]
            x, y1 = xo + k * step, y + k * ys
            if not (0 <= x <= 2 * sx and 0 <= y1 <= 2 * sy):
                continue
            if ch != "1" or one_tpl is not None:
                x, y1, _ = _place(b, k, x0, y0, r[[gl.index(ch)]], x, y1, ch)
            crops.append((ch, b[y0 + y1:y0 + y1 + th, x0 + x:x0 + x + tw].copy()))
        return score, crops

    acc: dict[str, list[np.ndarray]] = {}
    one_tpl = None
    sqs = []
    for _ in range(2):  # second pass: the "1" may take its slack too, from the first pass's 1
        acc, sqs = {}, []
        for gray, n_at, scale, truth in frames:
            q = max(SQUEEZES, key=lambda q: placed(gray, n_at, scale, float(q), truth, one_tpl)[0])
            sqs.append(float(q))
            _, crops = placed(gray, n_at, scale, float(q), truth, one_tpl)
            if not crops:
                continue
            c = float(np.median([np.percentile(p, 97) for _, p in crops]))
            if c < 1.0:
                continue
            for ch, p in crops:
                acc.setdefault(ch, []).append(p / c)
        if "1" in acc:
            one_tpl = np.median(np.stack(acc["1"]), axis=0).astype(np.float32)
    tpls = {g: np.median(np.stack(v), axis=0).astype(np.float32) for g, v in acc.items()}
    if "8" in tpls:
        tpls["-"] = _segment_parts(tpls["8"])["g"]
    missing = [g for g in GLYPHS if g not in tpls]
    if missing:
        raise RuntimeError(f"no training frames for glyphs {missing}")
    np.savez_compressed(out, **tpls)
    _GLYPHS, _MASKS = None, None
    return {"squeezes": sqs, "counts": {g: len(v) for g, v in acc.items()}}


# ---------------------------------------------------------------- the live reader

CLICK_MATCH = 0.75  # N label match on a click: the gauge face scores 0.89-1.0, the dial ~0.56
SEARCH_PX = 60


@dataclass
class GaugeReader:
    n_at: tuple[float, float] | None = None
    scale: float = 1.0
    squeeze: float = 1.0  # display width / height scale (turned away from the camera)
    dv: float = 0.0  # digits' vertical offset from the N label's prediction (fixture px)
    template: np.ndarray | None = None
    series: list[GaugeSample] = field(default_factory=list)
    last_detail: dict = field(default_factory=dict)
    _cond: threading.Condition = field(default_factory=threading.Condition)
    _recent: list = field(default_factory=list)  # (frame idx, decoded text) of the last frames

    @property
    def digits_at(self) -> tuple[float, float]:
        """The reference point the digit layout hangs from (N label + fitted offset)."""
        return (self.n_at[0], self.n_at[1] + self.dv * self.scale)

    @property
    def locked(self) -> bool:
        return self.n_at is not None

    def lock(self, gray: np.ndarray, min_match: float = 0.5, fit: bool = True) -> tuple[float, float]:
        """Find the display (the N label) anywhere in the frame, at any zoom 0.6-1.8x, and
        (fit) how far it is turned away from the camera."""
        tpl0 = cv2.imread(str(FIXTURE), cv2.IMREAD_GRAYSCALE)
        if tpl0 is None:
            raise RuntimeError(f"gauge template missing: {FIXTURE}")
        best = None
        for sc in np.arange(0.6, 1.81, 0.02):
            tpl = cv2.resize(tpl0, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
            if tpl.shape[0] > gray.shape[0] or tpl.shape[1] > gray.shape[1]:
                continue
            _, v, _, loc = cv2.minMaxLoc(cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED))
            if best is None or v > best[0]:
                best = (v, float(sc), loc, tpl)
        if best is None:
            raise RuntimeError("gauge display not found: frame too small")
        v, sc, loc, tpl = best
        if v < min_match:
            raise RuntimeError(f"gauge display not found (match {v:.2f}): is its screen in view?")
        self.template, self.scale = tpl, sc
        self.n_at = (loc[0] + tpl.shape[1] / 2.0, loc[1] + tpl.shape[0] / 2.0)
        self.dv = 0.0
        if fit:
            self.scale, self.dv, self.squeeze = fit_view(gray, self.n_at, sc)
        self.series.clear()
        self._recent.clear()
        return self.n_at

    def lock_near(self, gray: np.ndarray, x: float, y: float, radius: float = 320.0) -> bool:
        """Lock on the display only if its N label is within `radius` px of (x, y), i.e.
        the operator clicked on the gauge face. Returns False (unchanged) otherwise."""
        x0, y0 = int(max(0, x - radius)), int(max(0, y - radius))
        x1, y1 = int(min(gray.shape[1], x + radius)), int(min(gray.shape[0], y + radius))
        try:
            at = self.lock(gray[y0:y1, x0:x1], min_match=CLICK_MATCH, fit=False)
        except (RuntimeError, cv2.error):
            return False
        self.n_at = (at[0] + x0, at[1] + y0)
        self.scale, self.dv, self.squeeze = fit_view(gray, self.n_at, self.scale)  # hundreds place in view
        return True

    def _follow(self, gray: np.ndarray) -> None:
        x, y = self.n_at
        h, w = self.template.shape
        x0, y0 = int(max(0, x - w / 2 - SEARCH_PX)), int(max(0, y - h / 2 - SEARCH_PX))
        x1, y1 = int(min(gray.shape[1], x + w / 2 + SEARCH_PX)), int(min(gray.shape[0], y + h / 2 + SEARCH_PX))
        win = gray[y0:y1, x0:x1]
        if win.shape[0] < h or win.shape[1] < w:
            return
        r = cv2.matchTemplate(win, self.template, cv2.TM_CCOEFF_NORMED)
        _, best, _, loc = cv2.minMaxLoc(r)
        if best > 0.6:
            self.n_at = (x0 + loc[0] + w / 2.0, y0 + loc[1] + h / 2.0)

    def on_frame(self, f: Frame) -> GaugeSample | None:
        if self.n_at is None:
            return None
        self._follow(f.gray)
        at = self.digits_at
        n, text, margin, _, sq = read_cells(f.gray, at, self.scale, self.squeeze)
        if abs(sq / self.squeeze - 1.0) > PITCH_REDO:  # the display turned: follow it
            n2, text2, margin2, _, sq2 = read_cells(f.gray, at, self.scale, sq)
            if n2 == n2 and abs(sq2 / sq - 1.0) <= PITCH_REDO:
                self.squeeze = sq
            n, text, margin = n2, text2, margin2
        # The display rewrites its segments when the value changes and, for a frame or two,
        # one can show a clean but never-intended number (9.4 -> "7.4" -> 8.7 seen 2026-12-18).
        # A value counts only once STEADY_FRAMES consecutive frames read exactly it.
        self._recent = [r for r in self._recent if f.idx - r[0] < STEADY_FRAMES] + [(f.idx, text)]
        steady = len(self._recent) >= STEADY_FRAMES and all(t == text for _, t in self._recent[-STEADY_FRAMES:])
        if n == n and not steady:
            n, text = float("nan"), text + "~"
        s = GaugeSample(f.idx, f.t, n, text, margin)
        self.last_detail = {"gauge_idx": f.idx, "gauge_x": round(self.n_at[0], 1), "gauge_y": round(self.n_at[1], 1),
                            "gauge_scale": round(self.scale, 3), "gauge_squeeze": round(self.squeeze, 3),
                            "gauge_N": None if n != n else n, "gauge_text": text, "gauge_margin": round(margin, 3)}
        with self._cond:
            self.series = (self.series + [s])[-3000:]
            self._cond.notify_all()
        return s

    def latest(self) -> GaugeSample | None:
        return self.series[-1] if self.series else None

    def read(self, after: float, n: int = 3, timeout: float = 4.0) -> float:
        """Median of the first n readable frames after `after` (N)."""
        import time
        end = time.time() + timeout
        with self._cond:
            while True:
                good = [s.newton for s in self.series if s.t > after and s.newton == s.newton]
                if len(good) >= n:
                    return float(np.median(good[:n]))
                left = end - time.time()
                if left <= 0:
                    raise RuntimeError(f"gauge unreadable: {len(good)}/{n} frames in {timeout}s")
                self._cond.wait(left)


# ---------------------------------------------------------------- sign (the direction arrows)
# The gauge has no minus sign. Left of the digits it has two arrows: an UP arrow (lit after
# ZERO under load when the reading is below zero: shown 7.3 + up arrow = -7.3 N) and a DOWN
# arrow (push; often cut by the window's corner). Negative only if the up arrow is clearly lit;
# an arrow area out of view, under glare or holding any dark blob that is not clearly one of
# the two arrows rejects the frame. (Real negative frames: fixtures/gauge-live z05-z08.)

ARROW_FILE = TEMPLATES / "arrow-up.npy"
ARROW_U, ARROW_V = (-440.0, -240.0), (0.0, 170.0)  # search area, digit-frame fixture px
ARROW_UP, ARROW_NOT = 0.95, 0.88  # up-arrow template fit (zero-mean): lit z05-z08 0.99;
# every other mark (down arrow, its corner stub, reflections) <= 0.86; in between rejects
ARROW_MIN_AREA, ARROW_MIN_H = 50, 10  # canonical px: smaller dark bits are dirt / border ends
_ARROW: np.ndarray | None = None
ARROW_DEBUG = False
ARROW_GLARE = 0.08  # share of the arrow area's face off its own median by more than GLARE_BAND
# (the area is lit ~1.2x brighter than the digits' face on every frame seen: a gradient, not glare)


def _arrow_tpl() -> np.ndarray:
    global _ARROW
    if _ARROW is None:
        _ARROW = np.load(ARROW_FILE).astype(np.float32)
    return _ARROW


def arrow_region(gray: np.ndarray, at: tuple[float, float], scale: float, squeeze: float):
    """(gray canonical, in view) of the arrow search area."""
    hs = scale * squeeze
    xl, xr = at[0] + hs * ARROW_U[0], at[0] + hs * ARROW_U[1]
    yt, yb = at[1] + scale * ARROW_V[0], at[1] + scale * ARROW_V[1]
    inside = xl >= 0 and yt >= 0 and xr <= gray.shape[1] and yb <= gray.shape[0]
    m = np.array([[hs / K, 0, xl], [0, scale / K, yt]], np.float32)
    size = (int((ARROW_U[1] - ARROW_U[0]) * K), int((ARROW_V[1] - ARROW_V[0]) * K))
    return cv2.warpAffine(gray, m, size, flags=cv2.INTER_AREA | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE), inside


def arrow_state(gray: np.ndarray, at: tuple[float, float], scale: float, squeeze: float,
                face: float | None = None) -> str:
    """"up", "down", "none", or why the sign cannot be told ("unseen", "glare", "no border",
    "unclear", "both")."""
    c, inside = arrow_region(gray, at, scale, squeeze)
    if not inside:
        return "unseen"
    cb = cv2.GaussianBlur(c, (3, 3), 0)
    bg = cv2.morphologyEx(cb, cv2.MORPH_CLOSE, BH_KERNEL).astype(np.float32)
    bh = bg - cb.astype(np.float32)
    # the window's left border: the tallest dark component; its band is removed by a line fit
    border_dark = float(np.percentile(bh, 99.5))
    if border_dark < 6.0:
        return "no border"
    mask = (bh > 0.3 * border_dark).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        return "no border"
    big = 1 + int(np.argmax(st[1:, cv2.CC_STAT_HEIGHT]))
    if st[big, cv2.CC_STAT_HEIGHT] < 0.6 * c.shape[0]:
        return "no border"
    ys, xs = [], []
    for y in range(c.shape[0]):
        row = np.flatnonzero(lab[y] == big)
        if row.size:
            run = row[: 1 + int(np.argmax(np.diff(np.append(row, 10 ** 6)) > 1))]  # leftmost run
            ys.append(y), xs.append(run.mean())
    a, b = np.polyfit(np.array(ys, float), np.array(xs, float), 1)
    half = float(np.median([np.sum(lab[y] == big) for y in ys[: len(ys) // 2]])) / 2 + 2
    yy, xx = np.mgrid[0:c.shape[0], 0:c.shape[1]]
    band = np.abs(xx - (a * yy + b)) <= half
    # the window's bottom border (the down arrow stands on it): near-horizontal rows of dark
    long_rows = np.flatnonzero((mask & ~band).sum(axis=1) > 0.4 * c.shape[1])
    if long_rows.size:
        cols = np.flatnonzero(mask[long_rows].any(axis=0) & ~band[long_rows].all(axis=0))
        ybot = [float(np.mean(long_rows[mask[long_rows, x] > 0])) for x in cols if mask[long_rows, x].any()]
        if len(ybot) > 10:
            p, q = np.polyfit(cols[: len(ybot)].astype(float), np.array(ybot), 1)
            band |= np.abs(yy - (p * xx + q)) <= 3 + (long_rows.max() - long_rows.min() + 1) / 2
    rest = mask.astype(bool) & ~band
    if face is not None:  # inside the window the face must be even: a glare band hides the arrow
        win_px = (xx > a * yy + b + half) & ~band
        r = bg[win_px] / max(float(np.median(bg[win_px])) if win_px.any() else face, 1.0)
        off = float(np.mean((r < GLARE_BAND[0]) | (r > GLARE_BAND[1]))) if r.size else 1.0
        if ARROW_DEBUG:
            print("   face ratio p5/p50/p95", np.percentile(r, [5, 50, 95]).round(2), "off", round(off, 3))
        if off > ARROW_GLARE:
            return "glare"
    bh2 = np.where(band, 0.0, bh).astype(np.float32)
    n, lab, st, cen = cv2.connectedComponentsWithStats(rest.astype(np.uint8), connectivity=8)
    t = _arrow_tpl()
    d = np.ascontiguousarray(np.rot90(t, 2))
    th, tw = t.shape
    pad = cv2.copyMakeBorder(bh2, th, th, tw, tw, cv2.BORDER_CONSTANT, value=0)
    up = False
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < ARROW_MIN_AREA or st[i, cv2.CC_STAT_HEIGHT] < ARROW_MIN_H:
            continue
        if st[i, cv2.CC_STAT_TOP] == 0:  # the battery icon above (an arrow lies well inside)
            continue
        cx, cy = int(round(cen[i][0])) + tw, int(round(cen[i][1])) + th
        win = pad[cy - th:cy + th, cx - tw:cx + tw]
        cu = float(cv2.matchTemplate(win, t, cv2.TM_CCOEFF_NORMED).max())
        if ARROW_DEBUG:
            print("   blob", tuple(int(v) for v in st[i]), "up", round(cu, 2))
        if cu >= ARROW_UP:
            up = True
        elif cu >= ARROW_NOT:
            return "unclear"
    # a faint (half-lit) up arrow is below the blob threshold: look for its shape anywhere
    inner = bh2[1:-1, :]
    if inner.shape[0] >= th and inner.shape[1] >= tw:
        r = cv2.matchTemplate(inner, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        if ARROW_DEBUG:
            print("   anywhere", round(float(mx), 2), loc)
        if mx >= ARROW_NOT and not up:
            return "unclear"
    return "up" if up else "none"



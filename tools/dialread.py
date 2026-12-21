"""Read a lever (test) indicator from a camera frame.

The camera is independent of the controller: these readings are measurements,
not echoes of commanded position. Angles are in image coordinates, 0 deg = up,
clockwise positive. One revolution = 60 divisions x 0.0005 in = 0.030 in.
"""
from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

IN_PER_DIV = 0.0005
DIV_PER_REV = 60
IN_PER_DEG = IN_PER_DIV * DIV_PER_REV / 360.0
FACE_MIN = 140  # median grey of a white dial face under shop light
CAMERA_DEVICE = "1"  # avfoundation index of the iPhone (Continuity Camera)


@dataclass(frozen=True)
class Dial:
    cx: float
    cy: float
    r: float


@dataclass(frozen=True)
class NeedleReading:
    angle_deg: float
    confidence: float  # peak score / best competing peak; < ~1.3 is unreliable


def grab_frame(out_path: Path, device: str = CAMERA_DEVICE) -> Path:
    """Capture one 1080p frame from the camera with ffmpeg."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "avfoundation",
           "-framerate", "30", "-video_size", "1920x1080", "-i", f"{device}:none",
           "-vf", "select=gte(n\\,15)", "-frames:v", "1", "-y", str(out_path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError(f"camera returned no frame for {out_path}")
    return out_path


def frame_hash(img: np.ndarray) -> str:
    return hashlib.sha1(img.tobytes()).hexdigest()[:12]


def locate_dial(img: np.ndarray, min_r: int = 60) -> Dial | None:
    """Largest bright circular face in the frame, or None."""
    gray = cv2.medianBlur(to_gray(img), 5)
    h, w = gray.shape
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=min(h, w) // 4,
                               param1=120, param2=40, minRadius=min_r,
                               maxRadius=min(h, w) // 2)
    if circles is None:
        return None
    # Hough returns circles strongest-first; take the first bright, fully visible face
    for cx, cy, r in circles[0]:
        inside = r <= cx <= w - r and r <= cy <= h - r
        if inside and _face_brightness(gray, cx, cy, r) >= FACE_MIN:
            return Dial(float(cx), float(cy), float(r))
    return None


def _face_brightness(gray: np.ndarray, cx: float, cy: float, r: float) -> float:
    mask = np.zeros_like(gray)
    cv2.circle(mask, (int(cx), int(cy)), int(r * 0.8), 255, -1)
    return float(np.median(gray[mask > 0]))


def _ray_scores(gray: np.ndarray, dial: Dial, step: float) -> tuple[np.ndarray, np.ndarray]:
    angles = np.arange(0.0, 360.0, step)
    radii = np.linspace(0.22, 0.62, 40) * dial.r
    a = np.radians(angles)[:, None]
    xs = dial.cx + radii[None, :] * np.sin(a)
    ys = dial.cy - radii[None, :] * np.cos(a)
    vals = cv2.remap(gray.astype(np.float32), xs.astype(np.float32), ys.astype(np.float32),
                     cv2.INTER_LINEAR)
    # a needle is dark along the whole ray: score by the 85th-percentile brightness
    score = 255.0 - np.percentile(vals, 85, axis=1)
    return angles, score


def to_gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def needle_angle(img: np.ndarray, dial: Dial, step: float = 0.25) -> NeedleReading:
    gray = to_gray(img)
    angles, score = _ray_scores(gray, dial, step)
    i = int(np.argmax(score))
    # refine: score-weighted mean over +-2 deg around the peak
    k = int(round(2.0 / step))
    raw = np.arange(i - k, i + k + 1)
    idx = raw % len(angles)
    wts = np.clip(score[idx] - np.median(score), 0, None) + 1e-9
    offs = (raw - i) * step
    angle = (angles[i] + float(np.sum(wts * offs) / np.sum(wts))) % 360.0
    far = np.abs(((angles - angles[i]) + 180) % 360 - 180) > 10
    base = float(np.median(score))
    rival = float(np.max(score[far])) if far.any() else base
    conf = min((score[i] - base + 1e-6) / (rival - base + 1e-6), 99.0)
    return NeedleReading(angle_deg=angle, confidence=float(conf))


def delta_in(angle_deg: float, ref_deg: float) -> float:
    """Signed change in inches from ref to angle, shortest way round (|change| < half a rev)."""
    d = (angle_deg - ref_deg + 180.0) % 360.0 - 180.0
    return d * IN_PER_DEG


def read_file(path: Path, dial: Dial | None = None) -> tuple[Dial, NeedleReading, str]:
    img = cv2.imread(str(path))
    if img is None:
        raise RuntimeError(f"cannot read image {path}")
    d = dial or locate_dial(img)
    if d is None:
        raise RuntimeError(f"no dial found in {path}")
    return d, needle_angle(img, d), frame_hash(img)


if __name__ == "__main__":
    import sys

    ref_angle = None
    for p in sys.argv[1:]:
        d, n, h = read_file(Path(p))
        ref_angle = n.angle_deg if ref_angle is None else ref_angle
        print(f"{p}\tdial=({d.cx:.0f},{d.cy:.0f},r{d.r:.0f})\tangle={n.angle_deg:.2f}\t"
              f"conf={n.confidence:.2f}\tdelta_in={delta_in(n.angle_deg, ref_angle):+.5f}\thash={h}")

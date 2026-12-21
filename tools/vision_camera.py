"""Camera model for a fixed camera watching the machine: machine XYZ (mm) -> image (px).

Fitted from tool-tip detections paired with the machine position at the frame's time:
  * a 3x4 projection (DLT, normalised, refined on reprojection error) when Z varies enough;
  * a plane homography (X, Y -> u, v, Z ignored) otherwise.
RANSAC rejects frames where the detector latched onto something else. Any constant offset
between the machine position and the tip (tool length, collet) is absorbed by the model.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

MIN_Z_RANGE_MM = 4.0  # below this a 3x4 projection is not constrained in Z: fall back to a homography


def _norm(pts: np.ndarray) -> np.ndarray:
    """Similarity transform taking pts (N, d) to centroid 0, mean distance sqrt(d)."""
    d = pts.shape[1]
    c = pts.mean(0)
    s = np.sqrt(d) / max(np.mean(np.linalg.norm(pts - c, axis=1)), 1e-12)
    T = np.eye(d + 1)
    T[:d, :d] *= s
    T[:d, d] = -s * c
    return T


def _h(pts: np.ndarray) -> np.ndarray:
    return np.c_[pts, np.ones(len(pts))]


def fit_projection_dlt(X: np.ndarray, u: np.ndarray) -> np.ndarray:
    """3x4 P with u ~ P [X; 1], normalised DLT (needs >= 6 non-coplanar points)."""
    X, u = np.asarray(X, float), np.asarray(u, float)
    if len(X) < 6:
        raise ValueError("a 3x4 projection needs at least 6 points")
    Tx, Tu = _norm(X), _norm(u)
    Xn, un = (_h(X) @ Tx.T), (_h(u) @ Tu.T)
    rows = []
    for Xi, ui in zip(Xn, un):
        rows.append(np.r_[Xi, np.zeros(4), -ui[0] * Xi])
        rows.append(np.r_[np.zeros(4), Xi, -ui[1] * Xi])
    _, _, vt = np.linalg.svd(np.array(rows))
    Pn = vt[-1].reshape(3, 4)
    P = np.linalg.inv(Tu) @ Pn @ Tx
    return P / np.linalg.norm(P[2, :3])


def fit_homography(xy: np.ndarray, u: np.ndarray) -> np.ndarray:
    """3x3 H with u ~ H [x; y; 1], normalised DLT (>= 4 points)."""
    xy, u = np.asarray(xy, float), np.asarray(u, float)
    if len(xy) < 4:
        raise ValueError("a homography needs at least 4 points")
    Tx, Tu = _norm(xy), _norm(u)
    xn, un = _h(xy) @ Tx.T, _h(u) @ Tu.T
    rows = []
    for xi, ui in zip(xn, un):
        rows.append(np.r_[xi, np.zeros(3), -ui[0] * xi])
        rows.append(np.r_[np.zeros(3), xi, -ui[1] * xi])
    _, _, vt = np.linalg.svd(np.array(rows))
    H = np.linalg.inv(Tu) @ vt[-1].reshape(3, 3) @ Tx
    return H / H[2, 2]


def apply(M: np.ndarray, pts: np.ndarray) -> np.ndarray:
    q = _h(np.asarray(pts, float)) @ M.T
    with np.errstate(divide="ignore", invalid="ignore"):  # points on the camera plane -> inf/nan
        return q[:, :2] / q[:, 2:3]


def refine(M: np.ndarray, X: np.ndarray, u: np.ndarray, iters: int = 15) -> np.ndarray:
    """Gauss-Newton on the reprojection error (numerical Jacobian; M scale fixed by its last entry)."""
    m = (M / M.flat[-1]).ravel()[:-1]
    shape = M.shape

    def res(v):
        return (apply(np.r_[v, 1.0].reshape(shape), X) - u).ravel()

    for _ in range(iters):
        r = res(m)
        J = np.empty((len(r), len(m)))
        for k in range(len(m)):
            h = 1e-6 * max(1.0, abs(m[k]))
            dm = m.copy()
            dm[k] += h
            J[:, k] = (res(dm) - r) / h
        step, *_ = np.linalg.lstsq(J, -r, rcond=None)
        lam = 1.0
        while lam > 1e-4 and np.sum(res(m + lam * step) ** 2) > np.sum(r ** 2):
            lam /= 2
        if lam <= 1e-4:
            break
        m = m + lam * step
        if np.linalg.norm(lam * step) < 1e-12 * (1 + np.linalg.norm(m)):
            break
    return np.r_[m, 1.0].reshape(shape)


@dataclass
class CameraModel:
    kind: str                     # "projection" (3x4) or "homography" (Z ignored)
    M: np.ndarray
    inliers: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))
    residuals: np.ndarray = field(default_factory=lambda: np.zeros(0))
    latency_s: float = 0.0

    def project(self, X: np.ndarray) -> np.ndarray:
        X = np.atleast_2d(np.asarray(X, float))
        return apply(self.M, X if self.kind == "projection" else X[:, :2])

    def plane(self, z: float) -> np.ndarray:
        """Homography (x, y) -> (u, v) for the plane Z = z."""
        if self.kind == "homography":
            return self.M.copy()
        P = self.M
        return np.c_[P[:, 0], P[:, 1], P[:, 2] * z + P[:, 3]]

    def to_plane(self, uv: np.ndarray, z: float) -> np.ndarray:
        return apply(np.linalg.inv(self.plane(z)), np.atleast_2d(np.asarray(uv, float)))

    def mm_per_px(self, x: float, y: float, z: float) -> dict:
        """How far 1 px moves on the plane Z = z at (x, y), per machine axis, plus the image
        footprint of 1 mm of Z there (px / mm) for vertical lengths like the tool."""
        p0 = self.project([[x, y, z]])[0]
        dx = np.linalg.norm(self.project([[x + 1, y, z]])[0] - p0)
        dy = np.linalg.norm(self.project([[x, y + 1, z]])[0] - p0)
        dz = np.linalg.norm(self.project([[x, y, z + 1]])[0] - p0) if self.kind == "projection" else None
        return {"x_mm_per_px": float(1 / dx), "y_mm_per_px": float(1 / dy),
                "z_px_per_mm": None if dz is None else float(dz)}

    def to_json(self) -> dict:
        r = self.residuals[self.inliers] if len(self.residuals) else self.residuals
        return {"kind": self.kind, "M": np.round(self.M, 9).tolist(), "latency_s": round(self.latency_s, 3),
                "n_points": int(len(self.inliers)), "n_inliers": int(self.inliers.sum()),
                "rms_px": None if not len(r) else round(float(np.sqrt(np.mean(r ** 2))), 3),
                "median_px": None if not len(r) else round(float(np.median(r)), 3),
                "p95_px": None if not len(r) else round(float(np.percentile(r, 95)), 3)}


def _fit(kind: str, X: np.ndarray, u: np.ndarray) -> np.ndarray:
    if kind == "projection":
        return fit_projection_dlt(X, u)
    return fit_homography(X[:, :2], u)


def fit_ransac(X: np.ndarray, u: np.ndarray, thresh_px: float = 4.0, iters: int = 400,
               seed: int = 0, kind: str | None = None) -> CameraModel:
    """Robust fit. kind=None picks the projection when Z spans >= MIN_Z_RANGE_MM."""
    X, u = np.asarray(X, float), np.asarray(u, float)
    if kind is None:
        kind = "projection" if np.ptp(X[:, 2]) >= MIN_Z_RANGE_MM and len(X) >= 12 else "homography"
    n_min = 6 if kind == "projection" else 4
    if len(X) < n_min:
        raise ValueError(f"{kind} needs >= {n_min} points, got {len(X)}")
    rng = np.random.default_rng(seed)
    best = np.zeros(len(X), bool)
    Xk = X if kind == "projection" else X[:, :2]
    for _ in range(iters):
        s = rng.choice(len(X), n_min + 2, replace=False)
        try:
            M = _fit(kind, X[s], u[s])
        except (ValueError, np.linalg.LinAlgError):
            continue
        r = np.linalg.norm(apply(M, Xk) - u, axis=1)
        inl = r < thresh_px
        if inl.sum() > best.sum():
            best = inl
    if best.sum() < n_min:
        best = np.ones(len(X), bool)
    for _ in range(3):  # least squares on the consensus, re-pick inliers
        M = refine(_fit(kind, X[best], u[best]), Xk[best], u[best])
        r = np.linalg.norm(apply(M, Xk) - u, axis=1)
        new = r < thresh_px
        if new.sum() < n_min or np.array_equal(new, best):
            break
        best = new
    return CameraModel(kind, M, best, r)

"""Back-of-envelope physics for EDGE.md: deflection-limited wall error and a stability-lobe
estimate from the 1,218 Hz tap mode. Pure numpy; numbers in mm, N, s unless named.

Measured inputs (shapeoko-characterization):
  static stiffness at the tool, gauge in series: X ~52 N/mm, Y ~77 N/mm (2026-12-18 gauge)
  tap test: router body / bit ring 1,216-1,220 Hz (2026-12-19 S2); bit-only line 4.9 kHz
  router speeds by dial 1-6: 10,913 13,690 18,263 24,265 28,563 31,625 rpm (2026-12-19 S1)
Assumed (stated in EDGE.md, with sensitivity): modal damping zeta of the 1,218 Hz mode,
its modal stiffness k_m (unknown without an instrumented hammer: results scale linearly in it),
cutting coefficients (intent/spec.py MATERIALS, cited there), radial/tangential ratio Kr.

Run: uv run --with numpy python edge_model.py   (prints the tables used in EDGE.md)
"""
from __future__ import annotations

import math

import numpy as np

from intent.spec import MATERIALS as _MATERIALS

DIAL_RPM = {1: 10913, 2: 13690, 3: 18263, 4: 24265, 5: 28563, 6: 31625}
FN_HZ = 1218.0
K_STATIC = {"X": 52.0, "Y": 77.0}  # N/mm, includes the gauge -> machine is at least this stiff

# Tangential specific cutting force, N/mm^2: read from the materials library (intent/spec.py
# MATERIALS, one source of truth, each value cited there). The RATIO to 6061 is what EDGE.md leans on.
KT = {k: _MATERIALS[k].kt for k in ("6061", "brass 360", "1018 steel", "304 stainless", "ti-6al-4v")}
KR = 0.3  # radial / tangential


# ---------------------------------------------------------------- static deflection

def mean_tangential_force(kt: float, q_mm3_s: float, v_mm_s: float) -> float:
    """Mean tangential force = cutting power / cutting speed = Kt * Q / v.

    The belt-driven carriage modes sit far below tooth pass (~20 Hz vs hundreds of Hz), so the
    carriage follows the MEAN force, not the tooth-by-tooth force: the wall error is this / k."""
    if v_mm_s <= 0:
        raise ValueError("cutting speed must be > 0")
    return kt * q_mm3_s / v_mm_s


def wall_error_mm(kt: float, ae: float, ap: float, feed_mm_min: float, dia: float, rpm: float,
                  k_n_mm: float, normal_share: float = 0.6) -> float:
    """Wall-normal deflection of the tool (mm) for one pass. normal_share: fraction of the mean
    tangential force that ends up normal to the wall (radial + projection), ~0.4-0.8."""
    q = ae * ap * feed_mm_min / 60.0
    v = math.pi * dia * rpm / 60.0
    return normal_share * mean_tangential_force(kt, q, v) / k_n_mm


def max_q_for_error(kt: float, err_mm: float, dia: float, rpm: float, k_n_mm: float,
                    normal_share: float = 0.6) -> float:
    """Largest removal rate (mm^3/min) for a pass whose wall error stays under err_mm."""
    v = math.pi * dia * rpm / 60.0
    return err_mm * k_n_mm / normal_share * v / kt * 60.0


# ---------------------------------------------------------------- stability lobes (ZOA)

def immersion(ae_over_d: float, down: bool = True) -> tuple[float, float]:
    if not 0 < ae_over_d <= 1:
        raise ValueError("ae/D must be in (0, 1]")
    if ae_over_d >= 1:
        return 0.0, math.pi
    if down:
        return math.acos(2 * ae_over_d - 1), math.pi
    return 0.0, math.acos(1 - 2 * ae_over_d)


def directional(phi_st: float, phi_ex: float, kr: float = KR) -> np.ndarray:
    """Altintas & Budak zero-order directional coefficients (times 2, before the 1/2)."""
    def f(p):
        return np.array([
            [math.cos(2 * p) - 2 * kr * p + kr * math.sin(2 * p), -math.sin(2 * p) - 2 * p + kr * math.cos(2 * p)],
            [-math.sin(2 * p) + 2 * p + kr * math.cos(2 * p), -math.cos(2 * p) - 2 * kr * p - kr * math.sin(2 * p)],
        ])
    return 0.5 * (f(phi_ex) - f(phi_st))


def frf(omega: np.ndarray, fn: float, zeta: float, k: float) -> np.ndarray:
    r = omega / (2 * math.pi * fn)
    return 1.0 / (k * (1 - r ** 2 + 2j * zeta * r))


def lobes(fn: float = FN_HZ, zeta: float = 0.03, k_modal: float = 2000.0, kt: float = 750.0,
          flutes: int = 2, ae_over_d: float = 1.0, down: bool = True, kr: float = KR,
          rpm_grid: np.ndarray | None = None, n_lobes: int = 30) -> tuple[np.ndarray, np.ndarray]:
    """Stable depth a_lim (mm) vs spindle rpm, symmetric single mode in X and Y.
    k_modal in N/mm. Returns (rpm_grid, a_lim lower envelope)."""
    if rpm_grid is None:
        rpm_grid = np.linspace(5000, 40000, 3501)
    a0 = directional(*immersion(ae_over_d, down), kr=kr)
    wc = 2 * math.pi * np.linspace(fn * 0.9, fn * 2.5, 4000)
    env = np.full_like(rpm_grid, np.inf, dtype=float)
    g = frf(wc, fn, zeta, k_modal)
    for i_eig in range(2):
        lam = np.empty(wc.size, dtype=complex)
        for j, gj in enumerate(g):
            ev = np.linalg.eigvals(a0 * gj)  # G = gj * I
            ev = ev[np.argsort(ev.real)]
            lam[j] = ev[i_eig]
        with np.errstate(divide="ignore", invalid="ignore"):
            big = -1.0 / lam
        lr, li = big.real, big.imag
        ok = lr < 0
        kappa = li / lr
        alim = -2 * math.pi * lr / (flutes * kt) * (1 + kappa ** 2)
        eps = math.pi - 2 * np.arctan(kappa)
        for kk in range(n_lobes):
            n = 60 * wc / (flutes * (eps + 2 * kk * math.pi))
            m = ok & np.isfinite(alim) & (alim > 0)
            if m.sum() < 2:
                continue
            order = np.argsort(n[m])
            nn, aa = n[m][order], alim[m][order]
            inside = (rpm_grid >= nn[0]) & (rpm_grid <= nn[-1])
            env[inside] = np.minimum(env[inside], np.interp(rpm_grid[inside], nn, aa))
    return rpm_grid, env


def robust(rpm_grid: np.ndarray, env: np.ndarray, rpm: float, band: float = 0.03) -> float:
    """Worst a_lim within +-band of rpm (the router's own spread and load droop)."""
    m = (rpm_grid >= rpm * (1 - band)) & (rpm_grid <= rpm * (1 + band))
    return float(env[m].min())


# ---------------------------------------------------------------- report tables

def table_deflection() -> list[str]:
    out = ["Wall error, finishing pass 1/8\" 2FL dial 1 (10,913 rpm), ap 1.5, ae 0.1, F600, X (52 N/mm):"]
    for mat, kt in KT.items():
        e = wall_error_mm(kt, 0.1, 1.5, 600, 3.175, 10913, K_STATIC["X"])
        qmax = max_q_for_error(kt, 0.01, 3.175, 10913, K_STATIC["X"])
        out.append(f"  {mat:14s} Kt {kt:5.0f}  wall err {e*1000:5.1f} um   Q for 10 um: {qmax:6.0f} mm^3/min")
    # check against today's spring pass: slot side pass ae ~1.06, ap 0.25, F600 -> ~0.01/wall measured
    e = wall_error_mm(KT["6061"], 1.06, 0.25, 600, 3.175, 10913, K_STATIC["X"])
    e2 = wall_error_mm(KT["6061"], 1.06, 0.25, 300, 3.175, 10913, K_STATIC["X"])
    out.append(f"  check 6061 slot wall pass ae1.06 ap0.25: F600 {e*1000:.1f} um, F300 {e2*1000:.1f} um "
               "(measured: spring pass +0.01/wall; feed effect on width +0.005 +/- 0.005)")
    return out


def table_lobes() -> list[str]:
    out = []
    cases = [("1/8\" 2FL slot, 6061", 2, 1.0, KT["6061"]),
             ("1/4\" 3FL slot, 6061", 3, 1.0, KT["6061"]),
             ("1/8\" 2FL 5% radial, 1018", 2, 0.05, KT["1018 steel"])]
    for zeta in (0.02, 0.04, 0.08):
        out.append(f"zeta {zeta}: a_lim (mm) per dial, k_modal 1 N/um, +-3 % rpm band; [min over 5-40k rpm]")
        for name, nfl, aed, kt in cases:
            g, env = lobes(zeta=zeta, k_modal=1000.0, kt=kt, flutes=nfl, ae_over_d=aed)
            amin = float(env[np.isfinite(env)].min())
            row = " ".join(f"d{d}:{robust(g, env, r):5.2f}" for d, r in DIAL_RPM.items())
            out.append(f"  {name:26s} {row}   [min {amin:.3f}]")
    out.append("tooth-pass / 1,218 Hz:")
    for nfl in (2, 3):
        out.append("  " + f"{nfl} flutes: " + " ".join(
            f"d{d}:{r * nfl / 60 / FN_HZ:.2f}" for d, r in DIAL_RPM.items()))
    return out


if __name__ == "__main__":
    print("\n".join(table_deflection()))
    print()
    print("\n".join(table_lobes()))

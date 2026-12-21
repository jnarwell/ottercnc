import math

import numpy as np
import pytest

import edge_model as em


def test_mean_force_is_power_over_speed():
    # 1 mm^3/s at Kt 1000 N/mm^2 is 1 W; at 1000 mm/s that is 1 N
    assert em.mean_tangential_force(1000.0, 1.0, 1000.0) == pytest.approx(1.0)


def test_wall_error_and_max_q_are_inverse():
    e = em.wall_error_mm(2100, 0.1, 1.5, 600, 3.175, 10913, 52.0)
    q = 0.1 * 1.5 * 600
    assert em.max_q_for_error(2100, e, 3.175, 10913, 52.0) == pytest.approx(q)


def test_bad_inputs_rejected():
    with pytest.raises(ValueError):
        em.immersion(0.0)
    with pytest.raises(ValueError):
        em.mean_tangential_force(700, 1.0, 0.0)


def test_alim_linear_in_modal_stiffness():
    g, a1 = em.lobes(k_modal=1000.0, rpm_grid=np.linspace(20000, 30000, 201))
    _, a2 = em.lobes(k_modal=2000.0, rpm_grid=g)
    m = np.isfinite(a1)
    assert np.allclose(a2[m], 2 * a1[m], rtol=1e-6)


def test_pocket_where_tooth_pass_equals_mode():
    # 3 flutes: tooth pass = fn at 24,360 rpm; the lobe trough sits well away from it
    g, env = em.lobes(zeta=0.03, flutes=3, rpm_grid=np.linspace(15000, 40000, 2501))
    at_fn = env[np.argmin(abs(g - 60 * em.FN_HZ / 3))]
    assert at_fn > 3 * np.nanmin(env)


def test_more_damping_more_depth():
    g, lo = em.lobes(zeta=0.02, rpm_grid=np.linspace(9000, 12000, 61))
    _, hi = em.lobes(zeta=0.08, rpm_grid=g)
    assert np.nanmin(hi) > 2 * np.nanmin(lo)

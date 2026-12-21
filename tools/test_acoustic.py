"""Acoustic features on synthetic signals: a router-like tone stack (spindle + tooth-pass
harmonics), broadband noise for engagement, a non-harmonic tone for chatter."""
import numpy as np
import pytest

import acoustic as ac

FS = ac.FS
N = ac.WINDOW


def router(f_sp=166.7, flutes=2, n=N, amp=0.1, seed=0, runout=0.3):
    """Spindle line (runout), strong tooth-pass line and its harmonics, faint room noise."""
    t = np.arange(n) / FS
    x = runout * amp * np.sin(2 * np.pi * f_sp * t)
    for k in range(1, 8):
        x += amp / k * np.sin(2 * np.pi * k * flutes * f_sp * t + k)
    rng = np.random.default_rng(seed)
    return x + 1e-4 * rng.standard_normal(n)


def noise(n=N, amp=0.02, seed=1):
    return amp * np.random.default_rng(seed).standard_normal(n)


def tone(f, amp, n=N):
    return amp * np.sin(2 * np.pi * f * np.arange(n) / FS)


def test_rms_of_a_sine_is_minus_3_dbfs():
    f = ac.features(tone(1000, 1.0))
    assert f["rms_db"] == pytest.approx(-3.01, abs=0.05)


def test_silence_is_finite_and_quiet():
    f = ac.features(np.zeros(N))
    assert f["rms_db"] <= -120 and f["spindle_hz"] is None and f["chatter_db"] is None


@pytest.mark.parametrize("rpm,flutes", [(10_000, 2), (16_000, 2), (24_000, 1), (32_000, 2)])
def test_spindle_and_tooth_pass_found(rpm, flutes):
    f_sp = rpm / 60.0
    f = ac.features(router(f_sp, flutes), flutes=flutes)
    assert f["spindle_hz"] == pytest.approx(f_sp, rel=0.003)
    assert f["rpm"] == pytest.approx(rpm, rel=0.003)
    assert f["tooth_hz"] == pytest.approx(flutes * f_sp, rel=0.003)
    assert f["tooth_db"] > -40


def test_spindle_without_runout_line_needs_the_dial_hint():
    """A perfectly balanced 2-flute cutter shows only tooth-pass lines: without a hint the
    tooth-pass frequency looks like the spindle; the dial's rpm resolves it."""
    x = router(166.7, 2, runout=0.0)
    f = ac.features(x, flutes=2, rpm_hint=10_000)
    assert f["spindle_hz"] == pytest.approx(166.7, rel=0.003)


def test_engagement_rises_with_broadband_noise_and_ignores_tones():
    quiet = ac.features(router())
    louder_tone = ac.features(router(amp=0.3))  # same cutter, louder: tones only
    cutting = ac.features(router() + noise())
    assert cutting["broadband_db"] - quiet["broadband_db"] > 20
    assert abs(louder_tone["broadband_db"] - quiet["broadband_db"]) < 6
    assert cutting["flatness"] > quiet["flatness"] + 0.1


def test_chatter_metric_sees_a_non_harmonic_tone():
    f_sp = 166.7
    clean = ac.features(router(f_sp))
    f_ch = 2950.0  # between spindle harmonics 17 (2834) and 18 (3001)
    chat = ac.features(router(f_sp) + tone(f_ch, 0.05))
    assert clean["chatter_db"] < -30
    assert chat["chatter_db"] > clean["chatter_db"] + 25
    assert chat["chatter_hz"] == pytest.approx(f_ch, abs=6)


def test_chatter_ignores_spindle_harmonics_even_when_loud():
    f_sp = 166.7
    base = ac.features(router(f_sp))
    loud_harm = ac.features(router(f_sp) + tone(17 * f_sp, 0.05))
    assert loud_harm["chatter_db"] < base["chatter_db"] + 3


def test_band_energies_follow_where_the_energy_is():
    lo = ac.features(tone(500, 0.1))
    hi = ac.features(tone(6000, 0.1))
    names = [b for b, _ in ac.band_names()]
    i_lo, i_hi = names.index("200-1k"), names.index("4k-10k")
    assert lo["bands_db"][i_lo] > lo["bands_db"][i_hi] + 30
    assert hi["bands_db"][i_hi] > hi["bands_db"][i_lo] + 30


def test_spectrum_bins_are_log_spaced_and_finite():
    f, db = ac.log_spectrum(router())
    assert len(f) == len(db) == ac.SPEC_BINS
    assert np.all(np.diff(f) > 0) and np.all(np.isfinite(db))
    assert f[0] == pytest.approx(ac.SPEC_LO, rel=0.05) and f[-1] == pytest.approx(ac.SPEC_HI, rel=0.05)


def test_short_input_is_padded_not_refused():
    f = ac.features(router(n=1000))
    assert np.isfinite(f["rms_db"])

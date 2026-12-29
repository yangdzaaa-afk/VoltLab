import numpy as np
import pytest

from voltlab.analysis.fourier import legacy, periods, spectrum
from voltlab.data.fourier import PERIODS, orders


@pytest.mark.parametrize("points", PERIODS)
def test_known_harmonics_signed_dc_and_partial_window(points):
    n = 7 * points + 2
    idx = np.arange(n)
    phase = 2 * np.pi * (idx % points) / points
    x = idx * 0.001 - 0.1
    block = idx // points
    gain = 0.001 * (block + 1)
    ac = sum(gain * np.sin(phase * k + 0.21 * k) / k for k in orders(points))
    y = -0.01 + ac
    y[-2:] = 1.0
    result = periods(x, y, points)
    assert result.remaining == 2
    np.testing.assert_allclose(result.x, x[:-2].reshape(-1, points).mean(axis=1))
    np.testing.assert_allclose(result.dc, -0.01)
    target = 0.001 * np.arange(1, 8)[:, None] / np.arange(1, min(7, points // 2))
    np.testing.assert_allclose(result.peak, target, atol=1e-15)
    np.testing.assert_allclose(result.rms, np.linalg.norm(target, axis=1) / np.sqrt(2))
    prior = periods(x[: 4 * points + 1], y[: 4 * points + 1], points)
    np.testing.assert_array_equal(prior.peak, result.peak[:4])
    assert periods([], [], points).peak.shape == (0, len(orders(points)))


def test_one_sided_spectrum_never_doubles_dc_or_nyquist():
    i = np.arange(130)
    y = -0.15 + 0.06 * np.cos(2 * np.pi * i / 16) + 0.09 * np.sin(2 * np.pi * i / 8) + 0.03 * (-1.0) ** i
    y[-2:] = 1e4
    result = spectrum(y, 16, 3.5)
    assert result.block == 128
    np.testing.assert_allclose(result.x[[0, 8, 16, -1]], [0, 3.5, 7, 28])
    np.testing.assert_allclose(result.y[[0, 8, 16, -1]], [0.15, 0.06, 0.09, 0.03])
    assert np.count_nonzero(result.y > 1.0e-12) == 4


def test_native_comparison_is_repeatable_and_does_not_modify_raw_data():
    n = 8192
    x = np.arange(n) / n
    y = 0.5 * np.sin(2 * np.pi * np.arange(n) / 32) + 0.001 * np.arange(n) + 2
    original = y.copy()
    result = legacy(x, y, 32, 2)
    ac, dc, h1, h2, h3, h4, h5, h6 = result
    assert [c.block for c in result] == [32, 32, 32, 16, 10, 8, 6, 5]
    assert [len(c.x) for c in result] == [256, 256, 256, 512, 819, 1024, 1365, 1638]
    assert ac.x[0] == 0.00189208984375
    assert dc.y[0] == pytest.approx(2.0154996)
    np.testing.assert_allclose(ac.y[[0, 128, 129]], [0.31028652, 0.31028658, -0.31028655], atol=2.0e-7)
    np.testing.assert_allclose(h1.y[:3], [0.316298, 0.31637385, 0.316517], atol=3.0e-7)
    assert h2.y[0] == pytest.approx(0.00051201, abs=1.0e-7)
    assert h6.y[0] == pytest.approx(0.0001901, abs=1.0e-7)
    again = legacy(x, y, 32, 2)
    for left, right in zip(result, again, strict=True):
        np.testing.assert_array_equal(left.y, right.y)
    np.testing.assert_array_equal(y, original)
    assert periods(x, y, 32).peak[-1, 0] > 0


@pytest.mark.parametrize("points,bands", [(4, 1), (8, 3), (16, 6)])
def test_rejects_aliases_and_ignores_incomplete_blocks(points, bands):
    x = np.arange(8192) / 8192
    assert len(legacy(x, x, points, 1)) == bands + 2
    assert periods(x, x, points).peak.shape == (8192 // points, bands)
    with pytest.raises(ValueError):
        legacy(x[:-1], x[:-1], points, 1)


@pytest.mark.parametrize(
    "x,y,p", [([1], [1], True), ([1], [1], 7), ([1], [np.inf], 4), ([], [2], 8), ([[1]], [[2]], 16)]
)
def test_invalid_currents_and_cycle_lengths(x, y, p):
    with pytest.raises(ValueError):
        periods(x, y, p)
    with pytest.raises(ValueError):
        spectrum(y, p, 3.0)
    with pytest.raises(ValueError):
        legacy(x, y, p, 1)


@pytest.mark.parametrize("points", PERIODS)
def test_local_ramp_and_six_harmonics_solved_together(points):
    from voltlab.analysis.fourier import joint

    rng = np.random.default_rng(points)
    coord = np.arange(points) / points
    angle = 2 * np.pi * coord[:, None] * np.arange(1, 7)
    dc, slope = rng.normal(size=(2, 4)) * 1e-5
    sine, cosine = rng.normal(size=(2, 4, 6)) * 1e-6
    signal = dc[:, None] + slope[:, None] * (coord - coord.mean())
    signal += sine @ np.sin(angle).T + cosine @ np.cos(angle).T
    x = np.arange(4 * points + 3) * 1e-3
    original = np.append(signal.ravel(), [0.7, 0.8, 0.9])
    if points < 16:
        with pytest.raises(ValueError, match="16 点"):
            joint(x, original, points)
        return
    prev = original.copy()
    fit = joint(x, original, points)
    np.testing.assert_array_equal(original, prev)
    assert fit.remaining == 3 and np.max(fit.residual) < 2e-19
    np.testing.assert_allclose(fit.x, x[:-3].reshape(4, -1).mean(axis=1))
    np.testing.assert_allclose(fit.dc, dc, atol=1e-19)
    np.testing.assert_allclose(fit.slope, slope, atol=1e-19)
    np.testing.assert_allclose(fit.sine, sine, atol=1e-19)
    np.testing.assert_allclose(fit.cosine, cosine, atol=1e-19)
    np.testing.assert_allclose(fit.peak, np.hypot(sine, cosine), atol=1e-19)


def test_ramp_changes_sign_and_fit_residual_is_visible_for_unmodeled_signal():
    from voltlab.analysis.fourier import joint
    from voltlab.data.fourier import Sampling

    points = 128
    grid = Sampling(points, 5, 8192, 2)
    angle = np.arange(grid.total) * 2 * np.pi / points
    x = grid.potential(0, 0.012)
    y = x / 1000 + 5e-6 * np.sin(angle) + 3e-7 * np.sin(2 * angle)
    plain = periods(x, y, points)
    assert plain.peak[0, 0] < 4.9e-6 and plain.peak[-1, 0] > 5.1e-6
    fit = joint(x, y, points)
    np.testing.assert_allclose(fit.peak[:, 0], 5e-6, atol=5e-13)
    np.testing.assert_allclose(fit.peak[:, 1], 3e-7, atol=5e-13)
    np.testing.assert_allclose(fit.slope[[0, -1]], [3.75e-7, -3.75e-7], atol=5e-13)
    assert np.max(fit.residual) < 1e-12
    noisy = y + 2e-7 * np.cos(11 * angle)
    assert min(joint(x, noisy, points).residual) > 1e-7
    for a, b in ((x[1:], y), (x, [np.nan] * len(y))):
        with pytest.raises(ValueError):
            joint(a, b, points)
    assert joint(x[:37], y[:37], points).peak.shape == (0, 6)

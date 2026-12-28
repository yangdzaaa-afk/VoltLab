import io
from dataclasses import replace

import numpy as np
import pytest

from voltlab.acquisition.decoders.adc import Receiver
from voltlab.acquisition.decoders.fft_adc import (
    BANDS,
    SPECTRAL_FIELDS,
    Window,
    impedance,
    spectrum,
    strongest,
    target,
)
from voltlab.acquisition.rx_capture import header, impedance_demo, pack, read
from voltlab.formats.dataio import TraceName


@pytest.mark.parametrize("n", [16, 32, 128, 512, 2048, 4096])
def test_fft_order_and_sign(n):
    x = np.random.default_rng(912).normal(size=n).astype("f")
    r, i = spectrum(x)
    ref = np.fft.fft(x.astype(float))
    assert np.max(np.abs(r + 1j * i - ref)) < np.max(abs(ref)) * 3.0e-7
    for j in (3, n // 4, n - 2):
        nmax = strongest(r, i, j)[0]
        assert nmax == j - 1 + np.argmax(abs(ref[j - 1 : j + 2]))


def test_tie_and_fold():
    with pytest.raises(ValueError):
        strongest(np.ones(15), np.zeros(15), 4)
    with pytest.raises(ValueError):
        spectrum(np.zeros(15))
    assert target("IMPE", 128, 900.0, 0.001)[::2] == (13, True)
    assert target("IMP", 128, 1100.0, 0.001)[::2] == (116, True)
    with pytest.raises(ValueError):
        target("IMPT", 128, 1100.0, 0.001)
    with pytest.raises(ValueError):
        target("IMP", 128, 1000.0, 0.001)


@pytest.mark.parametrize("f,band", BANDS)
def test_high_band(f, band):
    i = (1, 100.0, 0.1)
    v = (1, 2.0, -0.1)
    assert impedance(i, v, False, f + 1, True)[2] == pytest.approx(band)
    assert impedance(i, v, False, f, True)[2] < band
    assert impedance(i, v, False, f + 1, False)[2] == 0
    assert impedance((1, 10.0, 0.0), v, False, f + 1, True)[2] == pytest.approx(band * 0.5)


def test_phase_principal_value_and_ratio():
    for phase in [-179.9, -127.0, -30.0, 0.0, 89.8, 146.0, 179.9]:
        i = 2.45 * np.exp(-3.02j)
        v = i * 178.5 * np.exp(1j * np.radians(phase))
        for reverse in [False, True]:
            re, im, _, phi, mag = impedance((1, i.real, i.imag), (1, v.real, v.imag), reverse, 4.0, False)
            assert phi == pytest.approx(-phase if reverse else phase, abs=5.0e-5)
            assert mag == pytest.approx(178.5)
            assert complex(re, im) == pytest.approx((v / i).conjugate() if reverse else v / i, rel=1.0e-6)


def make(k="IMPE"):
    spec = Window(k, "fft24", 4, 128, 2.5, 0.0, 1.0, 2.5, 0.0, 1.0, [(100.0, 0.001, 120, 1.0e-5, 10.0)])

    def raw(v):
        a = np.rint((32768 + v) * 120).astype("<u4")
        return a.view("u1").reshape(-1, 4)[:, :3].tobytes()

    x = np.arange(128) * 2 * np.pi * 13 / 128
    return spec, raw(-400 * np.cos(x)) + raw(400 * np.cos(x - 0.37))


@pytest.mark.parametrize("method", ["IMP", "IMPT", "IMPE"])
def test_two_arrays_and_split(method):
    s, packet = make(method)
    axis = {
        "IMP": {},
        "IMPT": {"time": [0.2, 0.4, 0.6, 0.8]},
        "IMPE": {"potential": [-0.3, -0.1, 0.1, 0.3]},
    }[method]
    data = (
        header(s, axis, "synthetic")
        + pack(packet + packet[:33])
        + pack(packet[33:] + packet + packet[:-1])
    )
    output = read(io.BytesIO(data), "e", TraceName)
    name, (k, x, y, z) = output[0]
    assert len(x) == 3 and name.metadata["接收状态"] == "异常截断"
    if k == "Z":
        assert np.all(y > 0) and np.all(z == 100.0)
        assert np.allclose(np.hypot(x, y), 1.0e4, rtol=5.0e-6)
    else:
        assert len(output) == 3
        assert np.allclose(np.hypot(output[1][1][2], output[2][1][2]), y, rtol=5.0e-7)
        assert np.all(output[2][1][2] < 0.0)
    r = Receiver(s)
    assert r.feed(packet[: s.n * 3]) == [] and len(r.feed(packet[s.n * 3 :])) == 1
    assert not r.feed(bytes(s.size)) and r.close() == "invalid"


def test_known_circuit_and_missing_voltage_window():
    name, (k, x, y, f) = read(io.BytesIO(impedance_demo()), "e", TraceName)[0]
    assert k == "Z" and len(f) == 51
    z = 12 + 180 / (1 + 2j * np.pi * f * 180 * 0.00008)
    assert max(abs((x - 1j * y - z) / z)) < 3e-7
    assert name.metadata["每路窗长"] == 2048
    assert all(np.isfinite(v).all() for v in name.source.values())
    assert set(SPECTRAL_FIELDS[1:]).issubset(name.source)
    bad = impedance_demo()[:-100]
    n, (k, x, y, f) = read(io.BytesIO(bad), "t", TraceName)[0]
    assert 48 < len(f) < 51 and n.metadata["接收状态"] == "异常截断"


@pytest.mark.parametrize(
    "param,value",
    [
        ("mode", "wrong"),
        ("n", 55),
        ("n", 4),
        ("settings", []),
        ("settings", [[100.0, 0.0, 1, 2, 3]]),
        ("settings", [[100.0, 0.02, 1, 0, 10]]),
        ("length", 100000),
        ("adc_gain", np.nan),
    ],
)
def test_invalid(param, value):
    s, _ = make()
    with pytest.raises(ValueError):
        replace(s, **{param: value})

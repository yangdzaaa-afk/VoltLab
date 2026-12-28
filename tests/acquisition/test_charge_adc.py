import io
from dataclasses import replace

import numpy as np
import pytest

from voltlab.acquisition.decoders.adc import Receiver, single
from voltlab.acquisition.decoders.charge_adc import CC_WIDTH, SSF_WIDTH, Charge, SweepStep
from voltlab.acquisition.rx_capture import header, pack, read
from voltlab.formats.dataio import TraceName


def spec(m=0):
    return Charge(
        "CC",
        m,
        10,
        10.0,
        0.0,
        1.0,
        0.01,
        9.0,
        1.0e-4,
        "cathodic",
        1,
        (32332, 32768) if m >= 10 else (),
        1.0 if m >= 10 else None,
        m == 12,
    )


def ccraw(m=0):
    return b"".join(
        v.to_bytes(CC_WIDTH[m], "little")
        for v in (16384, 49152, 16385, 14000, 15000, 16384, 32768, 33000, 40112, 40000)
    )


@pytest.mark.parametrize("m", list(CC_WIDTH))
def test_cc_branch(m):
    s = spec(m)
    r = Receiver(s)
    raw = ccraw(m)
    data = [p for b in raw for p in r.feed(bytes([b]))]
    assert len(data) == 10 and r.close() == "payload"
    assert data[0].values[0] == pytest.approx(5.0e-6 if m < 10 else 5.0e-4)
    if m < 10:
        assert abs(data[1].charge) < 1.0e-12
    else:
        assert data[1].charge == pytest.approx(-0.0005)
    if m == 12:
        assert data[2].auxiliary[2:] == (True, 1)
        assert data[2].charge == pytest.approx(-0.000494)
        assert data[3].charge == pytest.approx(-0.000488)
        assert data[4].charge == pytest.approx(-0.000994 - (15000 - 32768) * 10 / 32768 * 1.0e-4)
    assert Receiver(s).feed(raw) == data
    a = Receiver(replace(s, positive="anodic")).feed(raw)
    assert a[1].charge == data[1].charge and a[1].values[0] == -data[1].values[0]
    stream = io.BytesIO(header(s, {}, "synthetic") + pack(raw[:3]) + pack(raw[3:-1]))
    name, (k, x, y, _) = read(stream, "X", TraceName)[0]
    assert k == "C" and len(x) == 9 and list(y) == [p.values[0] for p in data[:-1]]
    assert name.metadata["接收状态"] == "异常截断"
    assert x[-1] == single(single(0.01) * 9)


def test_cc_state_changes():
    s = replace(spec(12), initial=(12, 32766))
    r1, r2 = Receiver(s), Receiver(s)
    raw = ccraw(12)
    part = r1.feed(raw[:7])
    assert r1.state == "receiving"
    assert r2.feed(raw) == part + r1.feed(raw[7:])
    assert part[2].auxiliary[0] != 0.0
    assert Receiver(s).feed(raw)[3].auxiliary[0] == 0.0
    for n in [0, 1]:
        r = Receiver(s)
        assert len(r.feed(b"\x00\x80" * n + b"\x01\x40")) == n
        assert r.close() == "invalid"
        assert "缺少两个" in r.detail


def ssf(phase, mode, dual=False):
    reads = 4 if phase == "sweep" and mode != 1 else 1
    return SweepStep(
        "SSF",
        mode,
        8,
        10.0,
        0.0,
        1.0,
        0.03,
        9.8,
        1.0e-6,
        "anodic",
        phase,
        10 if mode >= 3 else 1,
        reads,
        2.5 if dual else None,
        0.001 if dual else None,
        1.0 if dual else None,
    )


@pytest.mark.parametrize(
    "phase,mode,dual",
    [(p, m, d) for p in SSF_WIDTH for m in SSF_WIDTH[p] for d in ((False, True) if m == 4 else (False,))],
)
def test_ssf(phase, mode, dual):
    s = ssf(phase, mode, dual)
    raw = b"".join(
        (v * s.divider).to_bytes(s.widths[0], "little")
        for v in ([16384, 49152] if dual else [16384]) * 8 * s.reads
    )
    points = Receiver(s).feed(raw)
    assert len(points) == 8 and points[0].values[0] == pytest.approx(-5e-6)
    if dual:
        assert points[0].auxiliary[0] == pytest.approx(-1.249)
    axis = {"segments": [[-0.35, 0.005, 8]]} if phase == "sweep" else {}
    name, (kind, x, y, _) = read(
        io.BytesIO(header(s, axis, "external") + pack(raw[:5]) + pack(raw[5:])), "x", TraceName
    )[0]
    assert kind == s.kind and len(x) == 8 and np.all(y == points[0].values[0])
    if phase == "hold":
        assert points[-1].charge == pytest.approx(-1.2e-6)
    else:
        assert points[-1].charge is None
    assert ("接收累积电量 / C" in name.source) == s.charge


@pytest.mark.parametrize(
    "attr,v",
    [
        ("calibration", None),
        ("initial", [1]),
        ("initial", [-1, 3]),
        ("tagged", 1),
        ("divider", 0),
        ("mode", 6),
        ("mode", 1),
        ("positive", None),
    ],
)
def test_invalid(attr, v):
    with pytest.raises(ValueError):
        replace(spec(12), **{attr: v})


def test_scan_limits():
    with pytest.raises(ValueError):
        replace(ssf("sweep", 4, True), divider=21)
    with pytest.raises(ValueError):
        replace(ssf("hold", 3), reads=2)

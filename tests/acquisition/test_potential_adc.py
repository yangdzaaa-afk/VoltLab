import io
from dataclasses import replace

import numpy as np
import pytest

from voltlab.acquisition.decoders.adc import Receiver, single
from voltlab.acquisition.decoders.potential_adc import MODES, Potential
from voltlab.acquisition.rx_capture import header, pack, read
from voltlab.formats.dataio import TraceName


def e(channel="IU"):
    return Potential(
        "ECN",
        5,
        5,
        10.0,
        0.0,
        2.0,
        0.05,
        channel,
        2,
        10 if "U" in channel else 1,
        "anodic" if "I" in channel else None,
        2.4,
        1e-6 if "I" in channel else None,
        second_scale=2.5 if channel == "IU" else None,
        second_zero=0.001 if channel == "IU" else None,
        second_gain=1.0 if channel == "IU" else None,
    )


@pytest.mark.parametrize("k,m", [(k, m) for k, mm in MODES.items() for m in mm if k != "ECN"])
def test_timing_voltage(k, m):
    s = Potential(k, m, 7, 10.0, 0.0, 1.0, 0.025, divider=8 if m >= 3 else 1)
    tag = b"\x01" + (b"\x63" if m == 1 else b"") if k in ("CP", "PSA") else b""
    raw = tag + int(16384 * s.divider).to_bytes(max(m, 2), "little")
    r = Receiver(s)
    points = [point for b in raw * 7 for point in r.feed(bytes([b]))]
    assert r.close() == "payload"
    assert len(points) == 7 and all(p.values == (5.0,) and p.auxiliary == tuple(tag) for p in points)
    inp = io.BytesIO(header(s, {}, "external") + pack(raw * 2) + pack(raw * 2 + b"\x63"))
    name, (kind, x, y, z) = read(inp, "test", TraceName)[0]
    assert z is None and kind == "V" and np.all(y == 5.0) and len(x) == 4
    assert name.metadata["接收状态"] == "异常截断"
    if k in ("CP", "PSA"):
        assert "0x63" in name.metadata["恢复提示"]
        assert np.all(name.source["状态字节"] == 1)
    else:
        assert "0x63" not in name.metadata["恢复提示"]


def test_cp_channel_and_codes():
    s = Potential(
        "CP", 3, 6, 10.0, 0.0, 1.0, 0.025, "I", 160, 1, "anodic", codes=(0, 3), special_range=True
    )
    word = (16384 * 160).to_bytes(3, "little")
    r = Receiver(s)
    points = r.feed(b"\x02" + word + b"\x03" + word + b"\x00")
    assert r.close() == "invalid" and r.offset == 8
    assert [p.code for p in points] == [0, 3]
    assert points[0].values == (-10.0,) and points[1].values[0] == pytest.approx(-0.005)
    assert "通道" in r.detail
    for code in (0, 1, 4, 99, 254):
        with pytest.raises(ValueError):
            s.sample(bytes([code]) + word, 1, 0)


@pytest.mark.parametrize("channel", ["I", "U", "IU"])
def test_noise_charge_and_voltage(channel):
    s = e(channel)
    raw = (16384 * 2).to_bytes(5, "little") + (
        (65535 * 2).to_bytes(5, "little") if channel == "IU" else b""
    )
    pt = s.sample(raw, 1, 0)
    assert pt.overflow
    inp = io.BytesIO(header(s, {}, "external") + pack(raw[:4]) + pack(raw[4:] + raw * 4))
    traces = read(inp, "test", TraceName)
    assert len(traces) == len(channel)
    assert tuple(d[0] for n, d in traces) == s.kinds
    name, (kind, x, y, z) = traces[0]
    assert name.metadata["溢出点数"] == 5 and np.all(y == pt.values[0])
    for values in name.source.values():
        assert np.isfinite(values).all()
    if channel == "U":
        assert kind == "U" and y[0] == 0.25 and pt.charge is None
    else:
        assert pt.charge == single(-pt.values[0] * single(0.05))
        assert pt.values[0] == pytest.approx((1 if channel == "I" else -1) * 2.5e-6)
        assert np.all(name.source["方向设置前电流 / A"] == -pt.values[0])
        assert replace(s, positive="cathodic").sample(raw, 1, 0).charge == pt.charge
        if channel == "IU":
            assert pt.values[1] == pytest.approx(-0.24989237)
            assert pt.auxiliary[1:] == (True, True)
            assert traces[1][1][2][0] == pt.values[1]


@pytest.mark.parametrize(
    "attr,v",
    [
        ("second_gain", None),
        ("amplification", 2),
        ("sensitivity", 0),
        ("overflow_at", None),
        ("special_range", True),
        ("channel", "E"),
        ("adc_zero", np.inf),
        ("codes", (0, 3)),
        ("method", "CA"),
        ("mode", 4),
    ],
)
def test_invalid(attr, v):
    with pytest.raises(ValueError):
        replace(e(), **{attr: v})

from dataclasses import replace
import io

import numpy as np
import pytest

from voltlab.acquisition.decoders.adc import Receiver, single
from voltlab.formats.dataio import TraceName
from voltlab.acquisition.decoders.pulse_adc import Pulse, WIDTH
from voltlab.acquisition.rx_capture import header, pack, pulse_demo, read


def config(k, m):
    return Pulse(
        k,
        m,
        3,
        10.0,
        0.0,
        1.0,
        5.0,
        0.2,
        "cathodic",
        None if k == "BE" else 1.0e-4,
        1,
        -0.02 if k == "DPV" else None,
        (1,) * len(WIDTH[k][m]) if k in ("DDPA", "TPA", "DPA") else (),
        4 if k in ("ACV", "SHACV") else None,
    )


def raw(spec, *words):
    return b"".join(v.to_bytes(w, "little") for v, w in zip(words, spec.widths, strict=True))


@pytest.mark.parametrize("method,mode", [(k, m) for k in WIDTH for m in WIDTH[k]])
def test_every_split(method, mode):
    s = config(method, mode)
    one = raw(s, *[32000 + 15 * j if w > 1 else 1 for j, w in enumerate(s.widths)])
    baseline = Receiver(s).feed(one * 3)
    assert len(baseline) == 3
    for i in range(1, len(one) + 1):
        r = Receiver(s)
        assert r.feed(one * 2 + one[:i]) == baseline[: 2 + (i == len(one))]
        if i == len(one):
            assert r.close() == "payload"
        else:
            assert r.close() == "partial"
            assert bytes(r.pending) == one[:i]
            assert r.offset == 2 * len(one)
        r = Receiver(s)
        assert r.feed(one[:i]) + r.feed(one[i:] + one * 2) == baseline
        assert r.close() == "payload"
    axis = {} if s.kind == "t" else {"segments": [[-0.3, 0.01, 3]]}
    out = read(
        io.BytesIO(header(s, axis, "synthetic") + pack(one + one[:1]) + pack(one[1:] + one[:-1])),
        "a",
        TraceName,
    )
    assert len(out) == len(s.labels) + (method == "BE")
    for j, (name, (kind, x, y, _)) in enumerate(out):
        assert len(x) == 2 and name.metadata["接收状态"] == "异常截断"
        rebuilt = b"".join(
            int(name.source[f"原码字节 {off + 1}–{min(off + 5, s.size)} / LE"][1]).to_bytes(
                min(5, s.size - off), "little"
            )
            for off in range(0, s.size, 5)
        )
        assert rebuilt == one
        assert list(y) == [p.charge if kind == "C" else p.values[j] for p in baseline[:2]]


def test_diff_direction_and_offset():
    d = config("DPV", 3)
    u = raw(d, 49152, 16384)
    a = d.sample(u, 1, 0)
    assert a.values[0] > 0 and not a.overflow
    assert replace(d, adc_zero=0.2).sample(u, 1, 0) == a
    for b in (replace(d, pulse=0.02), replace(d, positive="anodic")):
        assert b.sample(u, 1, 0).values == (-a.values[0],)
    assert config("DNPV", 3).sample(u, 1, 0).values == a.values
    assert d.sample(raw(d, 49153, 16384), 1, 0).overflow
    assert d.sample(raw(d, 16384, 16383), 1, 0).overflow


def test_signs_status_and_fixed_code():
    s = config("SWV", 3)
    p = s.sample(raw(s, 35000, 33000), 1, 0)
    other = s.sample(raw(s, 33000, 35000), 1, 0)
    assert p.values[0] == single(p.values[1] - p.values[2]) == -other.values[0]
    assert p.values[1] == other.values[2]
    h = config("HMV", 5)
    assert h.sample(raw(h, 5, 7, 0), 1, 0).overflow is False
    assert h.sample(raw(h, 35000, 33000, 2), 1, 0).overflow is True
    h = config("IPAD", 4)
    for x, y, flag in ((1, 65535, False), (32768, 1, True), (65535, 32768, True)):
        assert h.sample(raw(h, x, y, 32768), 1, 0).overflow is flag
    b = config("BE", 3)
    b2 = replace(b, fixed_code=3)
    assert b.sample(raw(b, 3, 38007), 1, 0) == b2.sample(raw(b2, 38007), 1, 0)
    r = Receiver(b)
    assert len(r.feed(raw(b, 3, 38007) + raw(b, 13, 20000))) == 1 and r.close() == "invalid"


def test_demo_and_large_block():
    traces = read(io.BytesIO(pulse_demo()), "a", TraceName)
    assert [name.metadata["通道"] for name, _ in traces] == ["差值", "正向", "反向"]
    diff, pos, neg = [v[2] for n, v in traces]
    assert len(diff) == 240
    np.testing.assert_array_equal(diff, np.float32(pos - neg))
    b = replace(config("DDPA", 1), length=4700)
    data = b"".join(raw(b, i, 2 * i, 3 * i, 4 * i) for i in range(b.length))
    traces = read(
        io.BytesIO(header(b, {}, "synthetic") + pack(data[:17]) + pack(data[17:])), "b", TraceName
    )
    assert len(traces) == 4
    for j in range(4):
        np.testing.assert_array_equal(
            traces[j][0].source[f"原码字节 {j * 5 + 1}–{(j + 1) * 5} / LE"], np.arange(4700) * (j + 1)
        )


@pytest.mark.parametrize(
    "attr,val",
    [
        ("positive", None),
        ("mode", 14),
        ("cycles", 1),
        ("length", 0),
        ("divider", 0),
        ("fixed_code", 0),
        ("special_range", 1),
        ("sensitivity", None),
        ("divisors", (2,)),
    ],
)
def test_constraints(attr, val):
    with pytest.raises(ValueError):
        replace(config("DPV", 3), **{attr: val})

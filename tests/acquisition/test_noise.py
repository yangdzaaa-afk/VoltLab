"""ECN keeps separate clocks, sign conventions and stage-specific calibration."""

from io import BytesIO
from struct import unpack

import numpy as np
import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import noise as m
from voltlab.acquisition.rx_capture import header, pack, read
from voltlab.data import TraceName

FIRST = dict(channel=1, span=10, zero=0.0, gain=1.0)
SECOND = dict(channel=2, span=10, zero=0.008, gain=0.994)
MID = 32768 * 50000


def make(**kw):
    return m.build(
        **dict(
            dict(channel="IU", interval=0.1, points=100, first=FIRST, second=SECOND, reference=[MID]),
            **kw,
        )
    )


def test_routes_and_words():
    p = make()
    slots = [b[0] for b, _ in p.setup]
    assert slots[-8:] == [93, 91, 92, 6, 6, 123, 7, 5]
    assert slots.count(2) == 0 and not isinstance(p, dummy.Internal)
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="ECN"))
    assert p.spec.size == 10 and p.spec.divider == 24750
    slot, n, *words = unpack("<39H", p.request)
    assert (slot, n) == (30, 37)
    assert words[:2] == [32768, 32768] and words[9:12] == [177, 2, 153]
    assert words[15:25] == [1, 0, 1, 1, 5, 2, 24750, 0, 0, 2]
    assert p.finish[0][0][0] == 47 and p.finish[0][1] == 3
    solo = make(channel="I", second=None, reference=[])
    assert solo.spec.divider == 49450 and solo.spec.size == 5
    assert all(body[0] != 7 for body, _ in solo.setup)
    assert solo.finish[0][0][0] == 1


@pytest.mark.parametrize("gain", m.GAINS)
def test_gain_and_reference(gain):
    value = MID - 1638400
    common = dict(reference=[MID + 300000, value, value + 1], amplification=gain)
    u = make(channel="U", second=None, **common)
    iu = make(**common)
    assert u.baseline == iu.baseline == m.single(-0.01)
    assert len(iu.reference) == 3
    offset = -2 if gain > 1 else -1
    assert u.setup[offset][0][0] == 11 and iu.setup[offset][0][0] == 5
    assert u.finish[0][0][0] == 47 and u.finish[0][1] == 0
    if gain == 1:
        assert int.from_bytes(u.setup[offset][0][4:6], "little") == 32800
        assert int.from_bytes(iu.setup[offset][0][4:6], "little") == 32799
    else:
        assert u.setup[-1][0][0] == 8 and iu.setup[-1][0][0] == 123


@pytest.mark.parametrize(
    "bad",
    [
        dict(reference=[]),
        dict(reference=[MID, MID]),
        dict(reference=[MID + 100000]),
        dict(reference=[True]),
        dict(reference=[-1]),
        dict(first=SECOND),
        dict(second=FIRST),
        dict(second=None),
        dict(channel="I"),
        dict(channel="E"),
        dict(points=99),
        dict(points=1_000_001),
        dict(interval=0.01),
        dict(positive=""),
        dict(amplification=True),
        dict(amplification=2),
        dict(second=dict(SECOND, gain=None)),
        dict(first=dict(FIRST, zero=0.2)),
        dict(channel="U", second=None, ratio=2.0),
    ],
)
def test_bad(bad):
    with pytest.raises(ValueError):
        make(**bad)


def test_native_timeline_pairing_and_direction():
    p = make()
    spec = p.spec
    dt = list(p.times())
    assert dt[-1] == 10.000001907348633
    block = b"".join(((32780 + i) * spec.divider + i).to_bytes(5, "little") for i in range(200))
    source = BytesIO(header(spec, {}, "external") + pack(block[:6]) + pack(block[6:]))
    pair = read(source, "双路", TraceName)
    name, (kind, time, current, _) = pair[0]
    assert kind == "t" and pair[1][1][0] == "U"
    np.testing.assert_array_equal(time, dt)
    np.testing.assert_array_equal(pair[1][1][1], dt)
    assert name.metadata["第二通道零点 / V"] == m.single(0.008)
    assert np.all(current > 0)
    np.testing.assert_array_equal(current, -name.source["方向设置前电流 / A"])
    for j, k in enumerate(("原码字节 1–5 / LE", "原码字节 6–10 / LE")):
        assert name.source[k][0] == int.from_bytes(block[j * 5 : j * 5 + 5], "little")
    solo = make(channel="I", reference=[], second=None)
    raw = (32780 * solo.spec.divider).to_bytes(5, "little")
    assert solo.spec.sample(raw, 1, 0).values[0] < 0

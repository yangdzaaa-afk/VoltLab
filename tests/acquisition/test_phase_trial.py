"""Run CP and PSA through their native byte readers with separate sampling clocks."""

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.acquisition.phased.signals import calibration
from voltlab.acquisition.phased.source import Source
from voltlab.data import TraceName, phases
from voltlab.experiments.station import resolve_phases


def source(key="cp", **fields):
    row = setup_row(key)
    row["fields"].update(fields)
    return Source(*resolve_phases(row), row)


def read(source):
    with source.open() as (fp, cap, _):
        while cap.advance(fp):
            pass
        assert cap.closed and cap.receiver.complete and not cap.issue
        assert tuple(cap.counts) == source.lengths and cap.count == source.planned
        return cap.traces(TraceName)


@pytest.mark.parametrize("first", ["c", "a"])
@pytest.mark.parametrize("switch", ["time", "potential"])
@pytest.mark.parametrize("dt", [0.0001, 0.0002, 0.00025, 0.0005, 0.001, 0.1, 1.0])
def test_asynchronous_holds_match_the_complete_native_decoder(first, dt, switch):
    z = source(
        dt=dt,
        cathTime=max(0.006, dt * 4),
        anTime=max(0.008, dt * 5),
        segments=3,
        lowT=max(0.005, dt * 2),
        highT=max(0.005, dt * 3),
        initial=first,
        switch=switch,
    )
    p = z.plan
    with z.open() as (_, cap, _):
        blocks = list(cap.stream)
    assert blocks[-1] == b"\x63"
    assert any(len(b) % cap.spec.size for b in blocks[:-1])
    full = p.decode(b"".join(blocks), calibration(p.span))
    assert full.complete
    traces = read(z)
    phases.validate(traces)
    for idx, (name, (kind, x, y, _)) in enumerate(traces):
        assert kind == ("t" if idx else "V")
        sel = [pt for pt in full.points if pt.channel == ("I" if idx else "E")]
        assert len(x) == z.lengths[idx]
        assert np.array_equal(x, [pt.elapsed for pt in sel])
        assert np.array_equal(y, [pt.value for pt in sel])
        raw = name.source
        for k, field in {
            "接收序号": "index",
            "状态字节": "tag",
            "通道内时间 / s": "time",
            "ADC 计数": "raw",
        }.items():
            assert np.array_equal(raw[k], [getattr(pt, field) for pt in sel])
        if cap.spec.mode == 1:
            assert np.all(raw["附带字节"] == 0x63)
        assert not y.flags.writeable and not x.flags.writeable
        assert len(phases.sections(name, x)) == 3
        if idx:
            assert np.array_equal(raw["量程码"], [p.codes[3 - pt.tag] for pt in sel])
            assert np.array_equal(raw["设定电位 / V"], [p.high if pt.tag == 2 else p.low for pt in sel])
        else:
            assert np.array_equal(
                raw["设定电流 / mA"], [p.cathodic if pt.tag == 0 else p.anodic for pt in sel]
            )
    assert sum(z.lengths) == len(full.points)


@pytest.mark.parametrize(
    "fields",
    [
        dict(),
        dict(ei=0.7, ef=0.2, qt=0, deposit=1.337, dt=0.005, duration=0.44),
        dict(deposit=0.001),
        dict(deposit=0),
    ],
)
def test_deposition_and_stripping_use_independent_clocks(fields):
    z = source("psa", **fields)
    p = z.plan
    items = read(z)
    phases.validate(items)
    name, (kind, x, y, _) = items[-1]
    assert kind == "V"
    assert x[0] == pytest.approx(p.timing.interval)
    assert np.allclose(name.source["累计时间 / s"], p.duration + p.quiet + x)
    assert name.source["接收序号"][0] == z.current_count + 1
    with z.open() as (_, cap, _):
        blocks = list(cap.stream)
    raw = b"".join(b for b in blocks if isinstance(b, bytes))
    d = p.decode(raw, calibration(p.span))
    assert np.array_equal(y, [pt.value for pt in d.points])
    if not z.current_count:
        assert len(items) == 1
        return
    name, (kind, t, i, _) = items[0]
    assert kind == "t" and 0 < t[0] <= t[-1] <= p.duration + 1e-7
    seen = [
        (int(tm), int(w).to_bytes(4, "little"))
        for block in blocks
        if isinstance(block, tuple)
        for tm, w in zip(*block, strict=True)
    ]
    projected = p.monitor(seen, calibration(10))
    assert np.array_equal(i, [pt.current for pt in projected])
    assert np.array_equal(name.source["原厂监测电量 / C"], [pt.native_charge for pt in projected])
    q = name.source["首末点间梯形积分 / C"]
    assert q[0] == 0 and q[-1] == pytest.approx(np.trapezoid(i, t))
    if len(i) >= 5:
        assert np.ptp(np.diff(t)) > 0.005
        assert q[-1] != pytest.approx(projected[-1].native_charge)


def test_invalid_plans_and_bad_order_cannot_be_interpreted_as_a_regular_curve():
    with pytest.raises(ValueError):
        resolve_phases(setup_row("cv"))
    with pytest.raises(ValueError):
        source("psa", deposit=0, duration=0.1, dt=0.1)
    with pytest.raises(ValueError):
        source("psa", dt=0.001, duration=10000)
    z = source(segments=2, lowT=0.3, highT=0.6, anTime=0.4, cathTime=0.5)
    items = read(z)
    name = items[1][0]
    before = name.source["接收序号"]
    name.source["接收序号"] = before.copy()
    name.source["接收序号"][0] = items[0][0].source["接收序号"][0]
    with pytest.raises(ValueError, match="分时记录"):
        phases.validate(items)
    with z.open() as (fp, cap, _):
        cap.stream = iter([b"\x63"])
        while cap.advance(fp):
            pass
        assert cap.issue and not cap.count

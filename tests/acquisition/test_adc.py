import io
import struct
from dataclasses import replace

import numpy as np
import pytest

from voltlab.acquisition.decoders.adc import (
    WIDTH,
    Channel,
    Receiver,
    decode,
    range_value,
    single,
    sweep,
    timed,
    word,
)
from voltlab.acquisition.rx_capture import demo, header, pack, read
from voltlab.experiments.thresholds import check_limit
from voltlab.formats.dataio import TraceName, bundle
from voltlab.reporting.datagrid import table_of
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def channel(**kwargs):
    params = dict(
        method="CV",
        mode=1,
        length=1200,
        full_scale=10.0,
        adc_zero=0.0,
        adc_gain=1.0,
        overflow_at=9.8,
        interval=0.01,
        step=0.001,
        rate=0.1,
        sensitivity=1e-6,
        positive="cathodic",
    )
    params.update(kwargs)
    return Channel(**params)


def test_word():
    assert word(bytes([1, 2, 3])) == 197121
    assert word(bytes([255] * 5)) == 2**40  # native float storage loses the least significant bit
    assert word(bytes([255] * 6)) == 2**48
    with pytest.raises(ValueError):
        word(b"")
    assert range_value(0) == 1 and range_value(0, True) == single(0.2)
    assert range_value(6, True) == pytest.approx(1e-7)
    with pytest.raises(ValueError):
        range_value(13)


@pytest.mark.parametrize(
    "spec",
    [
        {"rate": -0.1},
        {"step": 0},
        {"interval": np.nan},
        {"mode": 7},
        {"mode": True},
        {"positive": None},
        {"sensitivity": 0},
        {"mode": 14},
        {"adc_gain": 0},
        {"length": 0},
        {"length": 10.0},
        {"length": 10**9},
        {"reads": 2},
        {"adc_zero": 1e307},
        {"full_scale": 3.0},
        {"divider": 3},
        {"special_range": True},
        {"method": "IMP"},
    ],
)
def test_reject(spec):
    with pytest.raises(ValueError):
        channel(**spec)


@pytest.mark.parametrize("method", list(WIDTH))
@pytest.mark.parametrize("fragment", [1, 3, 7, 11, 131])
def test_all_boundaries(method, fragment):
    for mode, width in WIDTH[method].items():
        is_scan = method in ("CV", "LSV")
        divisor = 80 << ((width - 3) * 8) if width > 2 and mode != 14 else 1
        c = channel(
            method=method,
            mode=mode,
            length=31,
            step=0.001 if is_scan else None,
            rate=0.1 if is_scan else None,
            positive=None if method == "OCPT" else "cathodic",
            divider=divisor,
            reads=4 if is_scan and mode in (2, 4, 5, 6, 14) else 1,
            sensitivity=None if method == "OCPT" or mode == 14 else 1e-6,
        )
        r = Receiver(c)
        raw = b"".join(
            (bytes([j % 13]) if mode == 14 else b"")
            + int(31000 * divisor + j).to_bytes(2 if mode == 14 else width, "little")
            for j in range(c.length * c.reads)
        )
        assert r.feed(b"") == []
        out = []
        for i in range(0, len(raw), fragment):
            out.extend(r.feed(raw[i : i + fragment]))
        assert r.state == "payload" and r.offset == len(raw) and len(out) == c.length
        assert len(r.pending) == 0 and r.close() == "payload"
        for p in out:
            assert c.method == "OCPT" or p.value > 0
        assert out == Receiver(c).feed(raw)
        with pytest.raises(RuntimeError):
            r.feed(b"")
        r = Receiver(c)
        assert r.feed(raw[:-1]) == out[:-1]
        assert r.close() == "partial" and len(r.pending) == c.size - 1
        r = Receiver(c)
        assert r.feed(raw + b"x") == out and r.close() == "excess"
        assert r.pending == b"x"


def test_reject_invalid_range_in_earlier_tuple():
    c = channel(mode=14, reads=2, sensitivity=None)
    valid = bytes([0, 0, 0, 3, 1, 128])
    p = decode(c, valid, 1)
    assert p.adc == 32769 and p.code == 3 and p.sensitivity == single(0.001)
    r = Receiver(c)
    assert r.feed(valid + bytes([255]) + valid[1:] + valid) == [p]
    assert r.state == "invalid" and r.count == 1 and r.pending[0] == 255
    with pytest.raises(RuntimeError):
        r.feed(valid)


def test_calibration_order_threshold_and_averaging():
    c = channel(mode=2, reads=2, adc_zero=0.25, adc_gain=0.5, overflow_at=0.5)
    half = struct.pack("<HH", 30000, 35536)
    p = decode(c, half, 1)
    assert p.adc == 32768.0 and p.volts == -0.5 and not p.overflow
    assert p.value == single(0.5e-6) and p.charge == pytest.approx(5e-9)
    assert decode(c, bytes(4), 1).overflow
    n = decode(replace(c, positive="anodic"), half, 1)
    assert n.value == -p.value and n.charge == -p.charge


def test_potential_and_time():
    c = channel()
    x = list(sweep(c, 0.5, -0.1, 0.5, False))
    assert x[0] == 0.5 and x[600] == pytest.approx(-0.1) and x[-1] == pytest.approx(0.499)
    for raw, expected in [(1, 0.495), (2, 0.498)]:
        spec = channel(mode=raw, step=0.005, interval=0.05)
        assert next(sweep(spec, 0.5, -0.1, 0.5, False)) == pytest.approx(expected)
    t = channel(method="CA", step=None, rate=None, interval=0.1, length=100)
    assert list(timed(t))[-1] == 10.0
    assert list(timed(replace(t, method="i-t")))[-1] != 10.0


def test_transfer_and_vlt(tmp_path):
    path = tmp_path / "sample.vlrx"
    path.write_bytes(demo(True))
    items = bundle(path)
    ((name, (_, x, y, _)),) = items
    assert name.metadata["有效点数"] == 750 and "余 1 字节" in name.metadata["恢复提示"]
    assert name.metadata["溢出点数"] == 1 and name.source["溢出标志"][350] == 1
    assert len(x) == len(y) == 750 and "合成" in name
    labels, traces, notes = prepare(items, {"mode": "raw"})
    assert "第 351 点" in notes[0] and "接收累积电量" in notes[0]
    session = sessions.Session(items, {}, 1, folder=tmp_path)
    session.save_analysis()
    restored, _, _ = sessions.load(session.path)
    assert restored[0][0].metadata == name.metadata
    assert all(np.array_equal(a, b) for a, b in zip(table_of(items)[0][2], table_of(restored)[0][2]))


@pytest.mark.parametrize("cut", [1, 8, 12, 50])
def test_recover_complete_blocks_only(cut):
    a = demo()
    ((n, d),) = read(io.BytesIO(a[:-cut]), "test", TraceName)
    assert len(d[1]) < 1000 and n.metadata["接收状态"] == "异常截断"
    r = bytearray(a)
    r[-cut] ^= 1
    ((n, d),) = read(io.BytesIO(r), "test", TraceName)
    assert n.metadata["接收状态"] == "异常截断"
    with pytest.raises(ValueError):
        read(io.BytesIO(a[:15]), "test", TraceName)


def test_capture_has_no_dependency_on_packet_size():
    c = channel(length=88000, mode=14, sensitivity=None)
    axis = {"start": 0.5, "low": -0.1, "high": 0.5, "up": False}
    raw = bytes([4, 0, 128, 6, 0, 1]) * 44000
    prefix = header(c, axis, "external")
    for parts in (pack(raw), pack(raw[:2]) + pack(raw[2:])):
        ((n, d),) = read(io.BytesIO(prefix + parts), "test", TraceName)
        assert d[1][0] == 0.5 and len(d[1]) == 88000
        assert list(n.source["量程码"][:4]) == [4, 6, 4, 6]
        decoded = b"".join(int(code).to_bytes(3, "little") for code in n.source["原码字节 1–3 / LE"])
        assert decoded == raw
        event = check_limit(n, d, {"fields": {"charge": "1e-9"}})
        assert event["point"] == 2 and "potential" in event and "time" not in event


def test_status_after_overrun_or_rejection():
    c = channel(length=3)
    prefix = header(c, {"start": 0.5, "low": -0.1, "high": 0.5, "up": False}, "synthetic")
    for data in (pack(bytes(7)), pack(bytes(6)) + pack(b"x")):
        ((name, _),) = read(io.BytesIO(prefix + data), "test", TraceName)
        assert "还有" in name.metadata["恢复提示"]
    with pytest.raises(ValueError):
        read(io.BytesIO(bytes(1024)), "test", TraceName)

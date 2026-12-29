"""IPAD timing, fixed-range communication and stop behavior on a synthetic port."""

from struct import pack, unpack
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream, dummy
from voltlab.acquisition.checks import integrated as m

from .test_dummy import COEFF, Peer
from .test_dummy import bench as bench
from .test_remote_stream import internal_rows, receive


def settings():
    return dict(
        method="IPAD", levels=[0, 5, -2, 1, 10, -10], durations_ms=[50, 150, 150, 50, 50, 50], cycles=5
    )


def test_native_words():
    opts = settings()
    p = dummy.resolve(opts)
    opts["levels"][0] = 25
    assert p.settings() == settings() and p.count == 5 and p.interval == 0.5
    assert p.window_ms == 320
    slot, size, *words = unpack("<154H", p.request)
    assert (slot, size) == (85, 152)
    assert words[:8] == [1020, 2, 62, 0, 64011, 0, 62, 0]
    assert words[12:24] == [1020, 2, 62, 0, 601, 2, 77, 0, 601, 2, 77, 0]
    assert words[49:51] == [0, 65535] and words[61:63] == [333, 65069]
    assert words[72:76] == [655, 9830, 9830, 655] and sum(words[72:76]) == 20970
    assert words[84:90] == [32768, 32818, 32748, 32778, 32868, 32668]
    assert words[120:127] == [65535, 65069, 4, 0, 601, 2, 77]
    assert words[130:140] == [5, 0, 1, 1, 0, 0, 20970, 0, 0, 5]
    assert all(f[:2] != b"\x02\x00" for f, _ in (*p.setup, *p.finish))
    spec = p.channel(COEFF)
    assert list(dummy.coordinates(p, spec)) == [0.5, 1, 1.5, 2, 2.5]
    raw = pack("<HHI", 32900, 32600, 32780 * 20970)
    decoder = dummy.Decoder(spec)
    for i in range(5):
        r = decoder(raw, i)
        # 0x7C9BE0 stores the sum as single precision before division.
        # 21.02 returns this exact current, even with unity ADC gain.
        assert r.value == 3.662225651623885e-07
        assert r.components == (0.003662225790321827, 1320 / 32768, -1680 / 32768)
        assert r.charge == pytest.approx(r.value * 0.5 * (i + 1))


@pytest.mark.parametrize(
    "bad",
    [
        dict(levels=[0] * 5),
        dict(levels=[0] * 7),
        dict(levels=[True] * 6),
        dict(levels=[11] * 6),
        dict(levels=[-11] * 6),
        dict(levels=None),
        dict(levels="012345"),
        dict(cycles=4),
        dict(cycles=5.0),
        dict(cycles=True),
        dict(cycles=61),
        dict(cycles=60, durations_ms=[51, 150, 150, 50, 50, 50]),
        dict(durations_ms=[]),
        dict(durations_ms=[50, 150, 149, 50, 50, 50]),
        dict(durations_ms=[50, 150, 150, 50, 50, 49]),
        dict(durations_ms=[50, 150, 150, 50, 50, 1001]),
        dict(durations_ms=[50, 490, 491, 50, 50, 50]),
        dict(durations_ms=[50, 150, 150, 50, 50, 50.0]),
        dict(quiet=1),
        dict(sample_ms=1),
    ],
)
def test_bad(bad):
    with pytest.raises(ValueError):
        dummy.resolve(dict(settings(), **bad))


def test_counter_and_duration_boundaries():
    p = m.build([10, -10, 10, 0, 0, 0], [1000, 830, 150, 1000, 1000, 1000], 6)
    assert p.window_ms == 1000 and p.timing.low == 65534
    assert p.setup[9][0][4:] == pack("<H", 32768) and p.setup[17][0][4:] == pack("<H", 32868)
    assert m.build([0] * 6, list(m.MINIMUM_MS), 60).count == 60


@pytest.mark.parametrize("end", ["complete", "check", "stop", "short", "high", "low", "peak", "mean"])
def test_acquire(bench, end):
    go, received, trace = bench
    p = dummy.resolve(settings())
    row = pack("<HHI", 32900, 32600, 32780 * 20970)
    abnormal = {
        "high": (65535, 32760, 32768),
        "low": (32775, 0, 32768),
        "peak": (37000, 32760, 32768),
        "mean": (32800, 32760, 37000),
    }
    data = row * 5
    if end in abnormal:
        top, bottom, mean = abnormal[end]
        data = row * 2 + pack("<HHI", top, bottom, mean * 20970) + row * 2
    if end == "short":
        data = row * 2 + row[:7]
    peer = Peer(p, data, 0.2 if end == "check" else 0)
    if end in ("complete", "stop"):
        go(peer, p, 3 if end == "stop" else None)
    else:
        with pytest.raises(IOError):
            go(peer, p)
    assert not peer.steps and trace["exit_sequence"] == "sent"
    assert peer.stops == (0 if end == "check" else 2)
    assert len(received) == {"short": 2, "check": 0, "complete": 5}.get(end, 3)
    slots = [r["slot"] for r in trace["steps"]]
    assert 2 not in slots and slots.count(85) == int(end != "check")


def test_remote(monkeypatch):
    p = dummy.resolve(settings())
    raw = pack("<HHI", 32900, 32600, 32780 * 20970)
    rows = internal_rows(monkeypatch, settings(), p.interval, p.count, raw)
    trace, data, specs, _ = receive(rows, internal=settings(), dt=p.interval, count=p.count)
    assert trace["closed"] and len(data) == 5 and specs[0].method == "IPAD"
    with pytest.raises(ValueError, match="条件"):
        receive(rows, internal=dict(settings(), levels=[0] * 6), dt=p.interval, count=p.count)


def test_cli(monkeypatch):
    stream = Mock(return_value=0)
    monkeypatch.setattr(bench_stream, "stream", stream)
    start = "--port COM8 --baud 115200 --isolated --stream --internal IPAD".split()
    args = "--ipad 5 0 50 5 150 -2 150 1 50 10 50 -10 50".split()
    for bad in (
        [],
        args[:-1],
        args + ["--rate", "20"],
        args + ["--points", "7"],
        args + ["--width", "10"],
        args + ["--steps", "50", "5", "0", "100"],
    ):
        with pytest.raises(SystemExit):
            main(start + bad)
    stream.assert_not_called()
    assert main(start + args) == 0
    stream.assert_called_once_with("COM8", 0.5, 5, internal=settings())

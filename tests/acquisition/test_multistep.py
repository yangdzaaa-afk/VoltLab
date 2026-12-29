"""Independent STEP schedule, ADC, remote protocol and stop checks. No instrument."""

from struct import unpack
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream, dummy
from voltlab.acquisition.checks import multistep

from .test_dummy import COEFF, Peer
from .test_dummy import bench as bench
from .test_remote_stream import internal_rows, receive


def settings():
    return dict(method="STEP", sample_ms=50, cycles=2, levels=[5, -5, 0], durations_ms=[100, 150, 50])


def test_schedule_frame_and_clock():
    options = settings()
    p = dummy.resolve(options)
    options["levels"][0] = 25
    assert p.settings() == settings()
    assert list(p.schedule()) == [
        (i, j, mv) for i in (1, 2) for j, mv, n in [(1, 5, 2), (2, -5, 3), (3, 0, 1)] for _ in range(n)
    ]
    assert p.count == 12 and p.interval == 0.05 and p.timing.low == 24800
    slot, size, *words = unpack("<154H", p.request)
    assert (slot, size) == (82, 152)
    assert words[:72] == [0] * 72
    assert words[72:84] == [2, 3, 1] + [0] * 9
    assert words[84:96] == [32818, 32718] + [32768] * 10
    assert words[96:108] == [1] * 3 + [0] * 9
    assert words[130:137] == [12, 0, 1, 1, 4, 0, 24800]
    assert words[139] == words[143] == 2
    assert not any(cmd[:2] == b"\2\0" for cmd, _ in (*p.setup, *p.finish))
    spec = p.channel(COEFF)
    times = list(dummy.coordinates(p, spec))
    assert times == pytest.approx([i * 0.05 for i in range(1, 13)])
    decode = dummy.Decoder(spec)
    raw = (32600 * 24800).to_bytes(4, "little")
    for i in range(12):
        sample = decode(raw, i)
        assert sample.charge == pytest.approx((i + 1) * sample.value * 0.05, abs=1e-12)


@pytest.mark.parametrize(
    "bad",
    [
        dict(levels=[11, 0, 0]),
        dict(levels=[False, 0, 0]),
        dict(levels=[-11, 0, 0]),
        dict(sample_ms=15),
        dict(sample_ms=50.0),
        dict(cycles=True),
        dict(cycles=0),
        dict(cycles=11),
        dict(durations_ms=[50, 5, 50]),
        dict(durations_ms=[50, 55, 50]),
        dict(durations_ms=[50, 0, 50]),
        dict(durations_ms=[15000, 100, 100]),
        dict(levels=[0] * 13, durations_ms=[50] * 13),
        dict(levels=[]),
        dict(durations_ms=None),
        dict(mv=0),
        dict(levels=[0], cycles=1, durations_ms=[50]),
        dict(sample_ms=10, levels=[0], cycles=1, durations_ms=[6010]),
        dict(levels="555"),
    ],
)
def test_invalid_plans(bad):
    with pytest.raises(ValueError):
        dummy.resolve(dict(settings(), **bad))


@pytest.mark.parametrize("ms", multistep.INTERVALS_MS)
def test_second_page(ms):
    p = multistep.build(list(range(-6, 6)), [ms] * 12, ms, 5)
    assert len(list(p.schedule())) == p.count == 60
    assert p.channel(COEFF).divider == min(65535, ms * 500 - 200)
    assert unpack("<12H", p.request[172:196]) == tuple(32768 + 10 * i for i in range(-6, 6))
    assert dummy.resolve(p.settings(), p.interval, p.count) == p


@pytest.mark.parametrize("end", ["complete", "check", "stop", "short"])
def test_acquire(bench, end):
    go, received, trace = bench
    p = dummy.resolve(settings())
    raw = (32780 * p.timing.low).to_bytes(4, "little")
    data = raw * 7 + b"\0" if end == "short" else raw * p.count
    peer = Peer(p, data, 0.2 if end == "check" else 0)
    if end in ("short", "check"):
        with pytest.raises(IOError):
            go(peer, p)
    else:
        go(peer, p, 7 if end == "stop" else None)
    assert not peer.steps and trace["exit_sequence"] == "sent"
    assert peer.stops == (2 if end in ("stop", "short") else 0)
    assert len(received) == {"short": 7, "check": 0, "stop": 7, "complete": 12}[end]
    slots = [r["slot"] for r in trace["steps"]]
    assert 2 not in slots and slots.count(82) == int(end != "check")


def test_same_counts_different_schedule(monkeypatch):
    p = dummy.resolve(settings())
    raw = (32788 * p.timing.low).to_bytes(4, "little")
    rows = internal_rows(monkeypatch, settings(), p.interval, p.count, raw)
    trace, data, specs, _ = receive(rows, internal=settings(), dt=p.interval, count=p.count)
    assert trace["closed"] and len(data) == 12 and specs[0].method == "STEP"
    other = dict(settings(), durations_ms=[150, 50, 100])
    with pytest.raises(ValueError, match="条件"):
        receive(rows, internal=other, dt=p.interval, count=p.count)


def test_cli(monkeypatch):
    stream = Mock(return_value=0)
    monkeypatch.setattr(bench_stream, "stream", stream)
    start = "--port COM8 --baud 115200 --isolated --stream --internal STEP".split()
    args = "--steps 50 2 5 100 -5 150 0 50".split()
    for bad in (
        [],
        args[:-1],
        args + ["--rate", "20"],
        args + ["--interval", "0.1"],
        args + ["--points", "11"],
        args + ["--width", "10"],
        args + ["11", "50"],
    ):
        with pytest.raises(SystemExit):
            main(start + bad)
    stream.assert_not_called()
    assert main(start + args) == 0
    stream.assert_called_once_with("COM8", 0.05, 12, internal=settings())

"""SSF scheduling, raw widths and shutdown using synthetic device replies."""

from struct import pack, unpack
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream, dummy
from voltlab.acquisition.decoders.charge_adc import volts

from .test_dummy import COEFF, Peer
from .test_dummy import bench as bench
from .test_remote_stream import internal_rows, receive


def settings():
    return dict(
        method="SSF", sample_ms=50, increment=4, pairs=[[-10, 10, 20, 5, 150], [10, -6, 10, 0, 200]]
    )


def raw_data(p):
    return [pack("<I", pos.divider * (32760 + i)) * pos.reads for i, pos in enumerate(p.positions)]


def test_schedule_and_packet():
    s = settings()
    p = dummy.resolve(s)
    s["pairs"][1][0] = -100
    assert p.settings() == settings() and p.count == 16 and p.duration == 2.95 and p.interval == 0.4
    slot, n, *w = unpack("<154H", p.request)
    assert (slot, n) == (81, 152)
    assert w[:16] == [23870, 1, 0, 0, 601, 2, 77, 0, 3036, 2, 16, 0, 601, 2, 77, 0]
    assert w[48:52] == [4] * 4 and w[60:64] == [2500, 24800, 5000, 24800]
    assert w[72:76] == [20, 3, 16, 4] and w[84:88] == [32668, 32818, 32868, 32768]
    assert w[96:108] == [1] * 4 + [0] * 8 and w[108:114] == [1, 0, 1, 1, 1, 1]
    assert w[124:127] == [601, 2, 77] and w[132:137] == [4, 1, 4, 10, 24800]
    s = p.channel(COEFF)
    assert s.parts == (
        (1, 5, 4, 25000, 200),
        (2, 3, 1, 24800, 50),
        (3, 4, 4, 50000, 400),
        (4, 4, 1, 24800, 50),
    )
    assert list(dummy.coordinates(p, s)) == [
        0.2,
        0.4,
        0.6,
        0.8,
        1,
        1.05,
        1.1,
        1.15,
        1.55,
        1.95,
        2.35,
        2.75,
        2.8,
        2.85,
        2.9,
        2.95,
    ]
    assert [pos.mv for pos in p.positions] == [-6, -2, 2, 6, 10, 5, 5, 5, 6, 2, -2, -6, 0, 0, 0, 0]
    assert [pos.native_x for pos in p.positions] == pytest.approx(
        [
            -0.006,
            -0.002,
            0.002,
            0.006,
            0.010,
            0.05,
            0.1,
            0.15,
            0.006,
            0.002,
            -0.002,
            -0.006,
            0.05,
            0.1,
            0.15,
            0.2,
        ]
    )
    dec = dummy.Decoder(s)
    data = [dec(raw, i) for i, raw in enumerate(raw_data(p))]
    assert data[3].charge is None and data[5].charge == pytest.approx(data[5].value * 0.05)
    assert data[12].charge == pytest.approx(data[12].value * 0.05)


def test_two_rounding_ties():
    assert volts(157075440, 4800, 10, 0.007, 0.993) == -0.020556369796395302
    assert volts(157022880, 4800, 10, 0.007, 0.993) == -0.023921603336930275


def test_skip_and_retained_timer():
    p = dummy.sweep_step.build([[10, -10, 10, 0, 0], [0, 0, 50, 0, 0], [-10, 10, 20, -6, 0]], 10, 1)
    w = unpack("<154H", p.request)[2:]
    assert w[96:102] == (1, 0, 0, 0, 1, 0) and w[16:19] == w[124:127] == (23870, 1, 16)
    assert p.positions[20].segment == 5
    assert p.duration == 3


@pytest.mark.parametrize(
    "bad",
    [
        dict(sample_ms=15),
        dict(sample_ms=False),
        dict(increment=1.0),
        dict(increment=0),
        dict(increment=11),
        dict(increment=3),
        dict(pairs=[]),
        dict(pairs=[[0, 0, 10, 0, 0]]),
        dict(pairs=[[0] * 5] * 7),
        dict(pairs=[[0, 10, 10, 0, 200]]),
        dict(pairs=[[10, 10, 50, -1, 100]]),
        dict(pairs=[[0, 0, 10, 0, 235]]),
        dict(pairs=[[0, 0, 10, 11, 150]]),
        dict(pairs=[[True, 10, 10, 0, 200]]),
        dict(pairs=[[-10, 10, 11, 3, 0]]),
        dict(pairs=[[-10, 10, 10, 5, 29500]]),
        dict(pairs=[[0, 0, 10, 0, 6010]], sample_ms=10),
        dict(external=True),
    ],
)
def test_invalid_settings(bad):
    with pytest.raises(ValueError):
        dummy.resolve(dict(settings(), **bad))


@pytest.mark.parametrize("mode", ["complete", "check", "short", "large", "stop", "range"])
def test_wire(bench, mode):
    go, readings, trace = bench
    p = dummy.resolve(settings())
    raw = raw_data(p)
    if mode == "short":
        raw = raw[:8] + [raw[8][:15]]
    if mode == "large":
        # Cancelling excursions must trip the guard even with a zero mean.
        raw[0] = pack("<4I", *(25000 * i for i in (39000, 26536, 32768, 32768)))
    if mode == "range":
        raw[5] = pack("<I", 65535 * 24800 + 1)
    peer = Peer(p, b"".join(raw), 0.2 if mode == "check" else 0.0)
    if mode in ("stop", "complete"):
        go(peer, p, 5 if mode == "stop" else None)
    else:
        with pytest.raises(ValueError if mode == "range" else IOError):
            go(peer, p)
    assert not peer.steps and trace["exit_sequence"] == "sent"
    count = dict(stop=5, large=1, short=8, complete=16, check=0, range=5)[mode]
    assert readings == raw[:count]
    assert peer.stops == (0 if mode in ("check", "complete") else 2)
    assert all(r["slot"] != 2 for r in trace["steps"])
    assert sum(r["slot"] == 81 for r in trace["steps"]) == int(mode != "check")


def test_remote_across_segments(monkeypatch):
    p = dummy.resolve(settings())
    rows = internal_rows(monkeypatch, settings(), p.interval, p.count, b"1234")
    raw = raw_data(p)
    records = [r for r in rows if r["event"] == "point"]
    for row, data in zip(records, raw, strict=True):
        row["raw"] = data.hex()

    def take():
        return receive(rows, internal=settings(), dt=p.interval, count=p.count)

    trace, points, specs, _ = take()
    assert trace["closed"] and [b for b, t in points] == raw and specs[0].length == 16
    records[5]["raw"] = raw[4].hex()
    with pytest.raises(ValueError):
        take()
    records[5]["raw"] = raw[5].hex()
    rows[1]["spec"]["parts"] = ((1, 5, 4, 25001, 200), *rows[1]["spec"]["parts"][1:])
    with pytest.raises(ValueError):
        take()


def test_cli(monkeypatch):
    stream = Mock(return_value=0)
    monkeypatch.setattr(bench_stream, "stream", stream)
    start = "--port COM8 --baud 115200 --isolated --stream --internal SSF".split()
    args = "--ssf 50 4 -10 10 20 5 150 10 -6 10 0 200".split()
    for bad in (
        [],
        args[:-1],
        args + ["--rate", "20"],
        args + ["--points", "5"],
        args + ["--interval", ".2"],
    ):
        with pytest.raises(SystemExit):
            main(start + bad)
    stream.assert_not_called()
    assert main(start + args) == 0
    stream.assert_called_once_with("COM8", 0.4, 16, internal=settings())

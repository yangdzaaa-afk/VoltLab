"""Replay the saved external scan and stop queues on a memory-only 21.02 host.

Preserve the actual data windows, ESC queue snapshots and exit echo. The host
clock and any pre-scan monitor readings are simulated separately. This tool
never changes a recording, a port lock, or an incomplete acquisition status.
"""

import argparse
from hashlib import sha256
from math import log10
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from voltlab.acquisition import trailer
from voltlab.acquisition.decoders.adc import Channel, ExtendedChannel, single
from voltlab.experiments import sample_route
from voltlab.workflow import sessions

from .cv_tail import TailHost
from .daily_native import forbid_serial
from .dummy import OBJ, X, Y
from .sample_quiet import WithQuiet


class Host(WithQuiet, TailHost):
    abort = False


def compare(exe, path):
    if not __debug__:
        raise ValueError("逐字节核对必须启用断言")
    forbid_serial()
    before = sha256(path.read_bytes()).digest()
    [(name, (axis, x, y, _))], _, status = sessions.load(path, single_input=True)
    trace = name.metadata["样品采集核查"]
    series, stop = trace["series"], trace["stop"]
    native, program, audit = sample_route.resolve(name.metadata["实验方案"])
    f = audit["operationalPlan"]["fields"]
    if program.get("openCircuitCenter"):
        sample_route.lsv_center.verify(trace)
        native, f = sample_route.lsv_center.compile_sweep(
            audit["operationalPlan"], program, trace, trace["envelope"]
        )
    spec = series["spec"]
    assert trace["source"] == "sample-usb" and trace["closed"]
    assert axis == "E" and spec["method"] in ("CV", "LSV")
    assert native.timing.count == series["received"] == len(x) == len(y)
    assert spec["reads"] == native.reads and series["conversions"] == len(x) * native.reads
    assert not series.get("partial_hex") and not series.get("window_prefix_hex")
    assert spec["mode"] == native.timing.mode in (4, 5, 14)
    width = 3 if spec["mode"] == 14 else spec["mode"]
    words = [name.source[f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"] for i in range(native.reads)]
    assert all(np.array_equal(col, col.astype(np.int64)) for col in words)
    raw = b"".join(int(col[j]).to_bytes(width, "little") for j in range(len(x)) for col in words)
    receipt = trailer.inspect(stop)
    assert receipt.marker and not receipt.interrupted and not receipt.missing
    first, mid, end = stop["before_esc"], *stop["after_esc"]
    assert 0 <= first <= mid == receipt.excess < end == len(receipt.tail)
    assert stop["replies"] in (["55", "aa"], ["e0e0e0e0e055", "aa"])
    head, rest = (bytes.fromhex(part) for part in stop["replies"])
    tail = receipt.tail
    h = Host(exe)
    h.phase = -1
    h.parts = tail[:first], tail[first:mid], tail[mid:], b"", head, rest
    start, low, high, h.up = sample_route.scan_bounds(f)
    h.a, h.lo, h.hi = [v * 1000 for v in (start, low, high)]
    h.legs, h.rate, h.seconds = int(f.get("cl", 1)), int(f["v"]), float(f["qt"])
    source = SimpleNamespace(
        method=spec["method"],
        mv=h.a,
        width=max(abs(h.hi), abs(h.lo)),
        interval=native.timing.interval,
        count=len(x),
        sensitivity=single(float(f["sens"])),
        range_code=round(-log10(float(f["sens"]))),
        timing=native.timing,
        step_mv=native.reads,
        up=h.up,
        rate=h.rate,
    )
    h.replay(
        source,
        raw=raw,
        internal=False,
        zero=spec["adc_zero"],
        gain=spec["adc_gain"],
        check=bytes.fromhex(series["startup_raw_hex"]),
    )
    assert not h.halted and h.phase == 6 and h.cursor == len(h.rx)
    assert h.get(OBJ + 0x1340) == len(x)
    assert np.array_equal(x, h.series(X, len(x)))
    host_y = np.asarray(h.series(Y, len(y)))
    arithmetic = series.get("arithmetic")
    assert arithmetic in (None, sample_route.ADC_ARITHMETIC)
    corrected = ExtendedChannel(**spec)
    previous = Channel(**spec)
    stored_diff = len(np.flatnonzero(y != host_y))
    # An old file can retain the earlier rounding. Require both exact results,
    # never treat an unexplained tolerance as a match.
    for i, actual in enumerate(y):
        word = raw[i * corrected.size : (i + 1) * corrected.size]
        value = corrected.sample(word, i, 0).value
        assert value == host_y[i]
        assert actual == (value if arithmetic else previous.sample(word, i, 0).value)
    assert h.records[h.boundary - 1][0][2:] == native.request == bytes.fromhex(series["request_hex"])
    assert h.reads == [len(raw), 0, 0, 0, mid + 1, len(tail) + len(head) + len(rest) - mid - 1]
    assert h.records[h.boundary][1] == tail + head + rest
    assert [tx[2:] for tx, _ in h.records[h.boundary :]] == [pkt for pkt, _ in native.finish]
    assert sha256(path.read_bytes()).digest() == before
    return dict(
        storedState=status,
        historicRoundingDifferences=stored_diff,
        method=program["method"],
        points=len(x),
        adcBytes=len(raw),
        extra=receipt.excess,
        beforeESC=first,
        betweenESC=mid - first,
        readsTo55=h.reads[4],
        readsToAA=h.reads[5],
        repeatedRange=spec["mode"] == 14 and trailer.repeated_scan_range(stop, raw[-3:]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("vlt", type=Path, nargs="+")
    args = parser.parse_args()
    for vlt in args.vlt:
        print(compare(args.exe, vlt))

"""Standalone scripted HMV input, no serial or rotary controller."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks.common import CHECK
from voltlab.acquisition.requests import RDE_ZERO_HEADER, RDE_ZERO_WORDS
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(**kw):
    f = {k: FIELDS[k][1] for k in METHODS["hmv"][1]}
    f.update(
        ei=".385",
        ef=".275",
        si="5",
        cycles="1",
        rpm="0",
        modulation="0",
        modfreq="2.5",
        qt=".12",
        sens="0.001",
    )
    f.update(kw)
    return dict(design(), tech="hmv", fields=f)


def transcript(row, fault=None):
    peer = Replay(design(), fault if fault == "stop" else None)
    wire = peer.wire
    del wire.events[33:]
    scan, p, _ = sample_route.resolve(row)
    wire.primary = scan.request

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    start = round((32768 - 32768 * p["previewSetpointV"] / 10) * 50000).to_bytes(4, "little")
    for k, (pkt, _) in enumerate(scan.setup):
        if k == 18:
            tx(ocpt_run._packet(2))
        tx(pkt, start if pkt == CHECK else b"")
        if pkt == RDE_ZERO_HEADER:
            wire.events.append((RDE_ZERO_WORDS, b"W" if fault == "ack" else bytes([0x80])))
            if fault == "ack":
                break
    if fault != "ack":
        tx(scan.request)
    wire.words = []
    div = scan.wave.divider
    for i in range(p["points"]):
        a, b = 32818 - 2 * i, 32720 + i
        if i == 4 and fault in ("overcurrent", "half"):
            a = b = 39232
        wire.words.append(
            (div * a + i).to_bytes(5, "little")
            + (div * b - i).to_bytes(5, "little")
            + bytes([int(fault == "status" and i == 4)])
        )
    if fault == "half":
        read = wire.read

        def first(size):
            if getattr(wire, "streaming", False) and wire.index == 4:
                wire.index += 1
                return wire.words[4][:5]
            return read(size)

        wire.read = first
    if fault in ("overcurrent", "status", "half", "stop"):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in scan.finish:
        tx(pkt)
    if fault == "reset":
        wire.events[-4] = (b"reset rejected", b"")
    return peer

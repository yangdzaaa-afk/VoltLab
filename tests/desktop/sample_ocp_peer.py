"""A finite open-circuit voltage source for desktop tests."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.experiments import sample_ocp, sample_route


def experiment(**changes):
    fields = dict(duration="1.2", dt="0.03", el="0.299", eh="0.301", clockPolicy="exact")
    fields.update(changes)
    return dict(design(), tech="ocp", name="Open circuit", fields=fields)


def transcript(row, fault=None):
    peer = Replay(design(), fault if fault == "stop" else None)
    wire = peer.wire
    del wire.events[15:]
    native, _, _ = sample_route.resolve(row)
    ch = sample_ocp.channel(native, [dict(channel=1, span=10.0, zero=0.0, gain=1.0)])
    wire.primary = native.request
    assert all(p[0] != 2 for p, _ in native.setup)

    def tx(pkt):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, b"")])

    for packet, _ in native.setup:
        tx(packet)
    tx(native.request)
    wire.words = [
        int((32768 + (0, 10, -10)[i % 3]) * ch.divider).to_bytes(ch.size, "little")
        for i in range(ch.length)
    ]
    if fault in ("saturation", "first", "second"):
        wire.words[{"saturation": 4, "first": 0, "second": 1}[fault]] = int(65530 * ch.divider).to_bytes(
            ch.size, "little"
        )
    if not native.count_end or fault in ("stop", "saturation", "first", "second"):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    if fault in ("prequeued", "inflight", "matching", "different"):
        word = wire.words[-1]
        if fault == "prequeued":
            wire.words[-1] += word
        else:
            wire.events[-2] = (bytes([27]), bytes(2) if fault == "different" else word)
    wire.finish_at = len(wire.events)
    for pkt, _ in native.finish:
        tx(pkt)
    if fault in ("matching", "different"):
        wire.events[wire.finish_at] = (bytes([85]), bytes([224]) * 5 + bytes([85]))
    if fault == "exit":
        wire.events[-1] = (b"exit mismatch", b"")
    return peer

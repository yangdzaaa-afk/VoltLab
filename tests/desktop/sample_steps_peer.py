"""USB peer for a potentiostatic step. Finite replies and no I/O."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks.common import CHECK
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(method, **changes):
    f = {k: FIELDS[k][1] for k in METHODS[method][1]}
    f.update(ei="0.30007", qt="0", sens="0.001")
    if method == "step":
        f.update(steps="0.32:0.3,0.24:0.6,0.30:0.15", cycles="2", dt="0.015")
    else:
        f.update(count="3", pulse="0.125", fast="0.005")
        f.update(dict(el="0.25", eh="0.33773", pn="n") if method == "ca" else dict(ef="0.378"))
    f.update(changes)
    return dict(design(), name=method.upper() + " test", tech=method, fields=f)


def transcript(row, fault=None):
    peer = Replay(design(), fault if fault == "stop" else None)
    wire = peer.wire
    del wire.events[33:]
    native, program, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    wire.primary = native.request
    startup = round((32768 - program["previewSetpointV"] * 32768 / 10) * 50000).to_bytes(4, "little")

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    index = 19 if row["tech"] == "step" else 17
    for i, (pkt, _) in enumerate(native.setup):
        if i == index:
            tx(ocpt_run._packet(2))
        tx(pkt, startup if pkt == CHECK else b"")
    tx(native.request)
    wire.words = [
        int((32768 + (10 if (i // 5) % 2 == 0 else -13)) * spec.divider + i % 5).to_bytes(
            spec.size, "little"
        )
        for i in range(spec.length)
    ]
    if fault == "overcurrent":
        wire.words[4] = (41000 * spec.divider).to_bytes(spec.size, "little")
    if fault in ("stop", "overcurrent"):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in native.finish:
        tx(pkt)
    if fault == "exit":
        wire.events[-1] = (b"exit mismatch", b"")
    return peer

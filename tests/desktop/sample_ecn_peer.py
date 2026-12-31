"""Paired and single synthetic ECN frames, including references and partial words."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks import noise
from voltlab.acquisition.checks.common import CHECK
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(**kw):
    fields = {k: FIELDS[k][1] for k in METHODS["ecn"][1]}
    fields.update(dict(duration="12", dt=".4", qt=".025", sens="1e-5", gain="10", signal="both") | kw)
    return dict(design(), name="noise", tech="ecn", fields=fields)


def transcript(row, fault=None):
    replay = Replay(design(), None)
    p, program, _ = sample_route.resolve(row)
    w = replay.wire
    del w.events[15:]
    coeff = [dict(channel=j, span=10.0, zero=0.0, gain=1.0) for j in (1, 2)]
    ref = (32910 * 50000, 32910 * 50000 + 3) if "U" in p.channel else ()
    plan = p.configure(coeff, 1.0, ref)
    spec = plan.spec
    w.primary = plan.request
    w.fault = fault

    def tx(pkt, reply=b""):
        w.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    values = iter(ref)
    for packet, _ in plan.setup:
        response = b""
        if packet == CHECK:
            response = ((35000 if fault == "zero" else 32768) * 50000).to_bytes(4, "little")
        elif packet == noise.REFERENCE:
            response = (40000 * 50000 if fault == "reference" else next(values)).to_bytes(4, "little")
        tx(packet, response)
        if packet == CHECK and fault == "zero" or packet == noise.REFERENCE and fault == "reference":
            break
    w.words = []
    if fault not in ("zero", "reference"):
        tx(plan.request)
        for i in range(p.count):
            a = (32762 + i % 15) * p.divider + i
            b = (32783 - i % 9) * p.divider - i
            if i == 5:
                if fault == "bad":
                    b = 65536 * p.divider
                if fault in ("trip", "early"):
                    a = 48211 * p.divider
                if fault == "overflow":
                    b = 65300 * p.divider
            w.words.append(
                a.to_bytes(5, "little") + (b.to_bytes(5, "little") if spec.channel == "IU" else b"")
            )
        fragment = b""
        if fault in ("split", "early"):
            fragment = w.words[5][:5]
            w.words[5:] = [fragment]
            original = w.read

            def split(size):
                if w.index == 6 and not w.data and getattr(w, "streaming", False):
                    w.ready.set()
                    w.release.wait(0.04)
                    return b""
                return original(size)

            w.read = split
        w.events.extend(
            [(b"\x1b", b""), (b"\x1b", b"\0" + ocpt_run.MARKER if fault == "tail" else ocpt_run.MARKER)]
        )
    w.finish_at = len(w.events)
    for packet, _ in plan.finish:
        tx(packet)
    if fault == "exit":
        w.events[-1] = (b"invalid exit", b"")
    orig = w.write

    def send(pkt):
        n = orig(pkt)
        w.monitor_filter = False
        return n

    w.write = send
    return replay

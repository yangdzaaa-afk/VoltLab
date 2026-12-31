"""Synthetic slot-7 polls followed by a finite tagged stream, no USB access."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run, sample_psa
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(**kw):
    fields = {k: FIELDS[k][1] for k in METHODS["psa"][1]}
    fields.update(
        ei=".24",
        ef=".36",
        current=".24",
        deposit=".12",
        qt=".03",
        dt=".025",
        duration=".15",
        psaGuard="3",
    )
    fields.update(kw)
    return dict(design(), name="stripping", tech="psa", fields=fields, currentBasis="density")


def transcript(row, fault=None):
    replay = Replay(design(), None)
    plan, program, _ = sample_route.resolve(row)
    wire = replay.wire
    del wire.events[33:]
    coeff = [dict(channel=1, zero=0.0, gain=1.0, span=s) for s in (10.0, 2.5)]
    v, _, setup, wire.primary = sample_psa.parameters(plan, coeff, 1.0, replay.review(row, program))

    def tx(pkt):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, b"")])

    monitor_at = None
    for cmd, _ in setup:
        if cmd == sample_psa.MONITOR:
            monitor_at = len(wire.events) + 2
        else:
            tx(cmd)
    tx(wire.primary)
    wire.fault = fault
    wire.words, wire.polls = [], []
    count = {"once": 1, "empty": 0, "window": 82}.get(fault, 16)
    for i in range(count):
        value = (plan.end - plan.dep) * (i + 1) / count + plan.dep
        n = round((32768 - value * v.amplification * 32768 / v.full_scale) * v.divider)
        tag = 3 if fault == "tag" and i == 3 else int(plan.dep > plan.end)
        wire.words.append(bytes([tag]) + bytes(int(v.mode == 1)) + n.to_bytes(max(2, v.mode), "little"))
    if fault not in ("missing", "window"):
        wire.words.append(b"\x63")
    if fault == "half":
        remaining = wire.words[4][1:]
        wire.words[4:] = [wire.words[4][:1]]
        read = wire.read

        def split(size):
            if wire.index == 5 and not wire.data and getattr(wire, "streaming", False):
                wire.ready.set()
                wire.release.wait(0.04)
                return b""
            return read(size)

        wire.read = split
        wire.events.extend([(bytes([27]), remaining), (bytes([27]), ocpt_run.MARKER)])
    elif fault in ("tag", "stop", "missing", "window"):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in plan.finish:
        tx(pkt)
    write = wire.write

    def send(pkt):
        if wire.at == monitor_at:
            if pkt == sample_psa.MONITOR:
                n = 49000 if fault == "trip" and len(wire.polls) == 3 else 32710 + len(wire.polls) % 20
                raw = (n * 9999).to_bytes(4, "little")
                wire.polls.append(raw)
                wire.data.extend(raw)
                wire.at -= 2
                if len(wire.polls) >= 3 and fault == "deposition":
                    wire.ready.set()
                return len(pkt)
            if pkt == plan.finish[0][0]:
                wire.at = wire.finish_at + 2
        n = write(pkt)
        if wire.at == monitor_at and len(wire.polls) == 2 and pkt == b"\xaa":
            if fault in ("duplicate", "lost_aa", "wrong_aa", "trailing"):
                wire.data[:] = bytes.fromhex(
                    {"duplicate": "55aa", "lost_aa": "55", "wrong_aa": "55ab", "trailing": "55aa01"}[
                        fault
                    ]
                )
        wire.monitor_filter = False
        return n

    wire.write = send
    if fault == "exit":
        wire.events[-1] = (b"bad exit", b"")
    return replay

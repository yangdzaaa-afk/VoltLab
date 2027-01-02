"""Strict two-stream BE peer. USB access is never needed."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks.common import CHECK
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(**changes):
    fields = {k: FIELDS[k][1] for k in METHODS["be"][1]}
    fields.update(
        ei=".3435", pre=".2664", preTime="1.1", dt=".05", auto="on", beGuard="3", charge="0.000008"
    )
    fields.update(changes)
    return dict(design(), name="BE test", tech="be", area=".25", fields=fields)


def transcript(row, fault=None):
    peer = Replay(design(), None)
    review = peer.review
    peer.review = lambda r, p: dict(review(r, p), maxCurrentA=0.0003)
    wire = peer.wire
    del wire.events[33:]
    stages, program, audit = sample_route.resolve(row)
    main, pre = stages.main, stages.pre
    start = round((32768 - program["previewSetpointV"] * 32768 / 10) * 50000).to_bytes(4, "little")
    wordsets = {}
    wire.began = []
    wire.primary = main.request
    wire.raw = []

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    def run(stage, before):
        tx(stage.request)
        end = ocpt_run.MARKER
        if (fault == "handoff" and before) or (fault == "excess" and not before):
            end = b"\x04" + end
        wire.events.extend([(b"\x1b", b""), (b"\x1b", end)])
        spec = stage.channel(dict(zero=0.0, gain=1.0))
        data = []
        for i in range(min(5000, spec.length)):
            j = i // program["group"]
            delta = -250 if before else 1200
            if fault == "negative" and not before:
                delta = -1200
            if fault == "ratio" and not before:
                delta = 1200 if j < 3 else -599
            if fault == "zero" and not before and not j:
                delta = 0
            if fault == "overcurrent" and not before and i == 3:
                delta = 14000
            code = 5 if stage.automatic and i % 3 == 1 and fault != "ratio" else 4
            if fault == "high_codes":
                code = (9, 10, 11, 12, 11, 10)[i % 6]
            if fault == "range" and not before and i == 2:
                code = 249
            word = int((32768 + delta) * spec.divider).to_bytes(spec.mode, "little")
            data.append((bytes([code]) if stage.automatic else b"") + word)
        wordsets[wire.at + len(wire.events) - 3] = data

    for pkt, _ in (pre or main).setup:
        tx(pkt, start if pkt == CHECK else b"")
    if pre:
        run(pre, True)
        if fault not in ("stop_pre", "handoff"):
            for pkt, _ in pre.finish:
                tx(pkt)
    if fault not in ("stop_pre", "handoff"):
        run(main, False)
    wire.finish_at = len(wire.events)
    for pkt, _ in main.finish:
        tx(pkt)
    if fault == "exit":
        wire.events[-1] = (b"exit mismatch", b"")
    write = wire.write

    def send(pkt):
        at = wire.at
        out = write(pkt)
        if at in wordsets:
            wire.began.append(pkt)
            wire.words = wordsets[at]
            wire.index = 0
            wire.streaming = True
            if fault == "stop_pre" or (fault == "stop" and pkt == main.request):
                wire.fault = "stop"
        return out

    wire.write = send
    return peer

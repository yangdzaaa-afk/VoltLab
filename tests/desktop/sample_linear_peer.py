"""Independent, finite SCV and Tafel USB transcripts. No device access."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks import quiet
from voltlab.acquisition.checks.common import CHECK
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(method, **changes):
    fields = {k: FIELDS[k][1] for k in METHODS[method][1]}
    fields.update(ei=".45176", ef=".39176", segments="2", qt="0", sens=".001")
    if method == "scv":
        fields.update(si="2.5", period=".037", sample=".0054", segments="3")
    else:
        fields.update(si="1", slow="7.318", hold=".08", auto="on")
    fields.update(changes)
    return dict(design(), name=method.upper() + " synthetic", tech=method, fields=fields)


def transcript(row, fault=None):
    replay = Replay(design(), fault if fault == "stop" else None)
    wire = replay.wire
    del wire.events[33:]
    native, program, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    wire.primary = native.request
    wire.returned = False
    wire.vertex_count = 0
    startup = round((32768 - program["previewSetpointV"] * 32768 / 10) * 50000).to_bytes(4, "little")

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    def esc(extra=b"", *, repeated=b""):
        wire.events.extend([(b"\x1b", repeated), (b"\x1b", extra + ocpt_run.MARKER)])

    for i, (pkt, _) in enumerate(native.setup):
        if i == 17:
            tx(ocpt_run._packet(2))
        tx(pkt, startup if pkt == CHECK else b"")
    tx(native.request)
    width = spec.size
    per = program["pointsPerLeg"]
    wire.words = []
    for i in range(spec.length):
        raw = 42000 if i == 4 and fault == "overcurrent" else 32732 + i % 60
        code = 12 if i + 1 == per and fault == "pico" else 5 if i + 1 == per else 3 + i % 2
        if i == 4 and fault == "overcurrent":
            code = 3
        wire.words.append(
            bytes((code,)) + raw.to_bytes(2, "little")
            if spec.mode == 14
            else (raw * spec.divider).to_bytes(width, "little")
        )
    if row["tech"] == "tafel" or fault in ("stop", "overcurrent"):
        tag = wire.words[per - 1][:1]
        repeated = tag if fault in ("echo-range", "range-hold-stop", "turn-fixed") else b""
        if fault == "turn-wrong":
            repeated = b"\x06"
        esc({"turn-extra": b"extra", "turn-late": tag}.get(fault, b""), repeated=repeated)
    if native.turnaround and fault not in (
        "stop",
        "overcurrent",
        "turn-extra",
        "turn-late",
        "turn-wrong",
        "turn-fixed",
    ):
        for pkt, _ in native.turnaround[:2]:
            tx(pkt)
        reverse = native.turnaround[-1][0]
        if spec.mode == 14:
            reverse = reverse[:18] + bytes([wire.words[per - 1][0], 0]) + reverse[20:]
        if fault not in ("hold-current", "hold-stop", "range-hold-stop"):
            tx(reverse)
            esc(repeated=wire.words[-1][:1] if fault == "echo-range" else b"")
        old_write = wire.write

        def write(pkt):
            if pkt == quiet.VERTEX:
                assert wire.events[wire.at][0] in (reverse, ocpt_run._packet(1))
                wire.vertex_count += 1
                code = 40000 if fault == "hold-current" else 32733
                wire.data.extend((code * 50000).to_bytes(4, "little"))
                wire.at -= 2
                wire.ready.set()
                return len(pkt)
            n = old_write(pkt)
            if pkt == reverse:
                wire.returned = wire.streaming = True
            return n

        wire.write = write
        old_read = wire.read

        def read(size):
            if fault == "return-stop" and wire.returned and wire.index == per + 4 and wire.streaming:
                wire.ready.set()
                wire.release.wait(0.03)
                return b""
            return old_read(size)

        wire.read = read
    wire.finish_at = len(wire.events)
    for pkt, _ in native.finish:
        tx(pkt)
    return replay

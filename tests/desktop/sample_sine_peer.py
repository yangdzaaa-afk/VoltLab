"""Portable synthetic AC transcripts. The native comparator checks the encoder."""

from struct import pack, unpack
from threading import Event

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.calibration import DAC_REFERENCES, converter_fields
from voltlab.acquisition.checks import sine
from voltlab.acquisition.checks.common import CHECK
from voltlab.acquisition.link660 import ADC_RECORD_QUERY
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(method, **kw):
    fields = {k: FIELDS[k][1] for k in METHODS[method][1]}
    fields.update(
        ei=".2616",
        ef=".3156",
        si="4.5",
        amp="17.25",
        freq="53",
        period=".125",
        qt="0",
        sens=".001",
        bias="off",
        auto="off",
    )
    fields.update(kw)
    return dict(design(), name=method.upper() + " synthetic", tech=method, fields=fields)


def calibration(wire, valid=True):
    (j,) = [i for i, (pkt, _) in enumerate(wire.events) if pkt == ADC_RECORD_QUERY]
    v = list(unpack("<18I", wire.events[j][1]))
    if valid:
        for i, ref in enumerate(DAC_REFERENCES):
            v[11 + 2 * i] += round(32768 * 50000 * ref * (0.975 + 0.01 * i) / 10)
    raw = pack("<18I", *v)
    wire.events[j] = (ADC_RECORD_QUERY, raw)
    return converter_fields(raw[:4], raw)


def transcript(row, fault=None):
    replay = Replay(design(), None)
    wire = replay.wire
    del wire.events[33:]
    wire.connected = False
    wire.pause = Event()
    cal = calibration(wire, fault != "calibration")
    p, program, _ = sample_route.resolve(row)
    wave = sine.waveform(p, cal["dac"][p.band - 2]["factor"] if fault != "calibration" else 1.0)
    wire.primary = p.request
    startup = round((32768 - p.initial * 32768 / 10) * 50000).to_bytes(4, "little")
    key = p.identifier.to_bytes(2, "little")

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    for i, (pkt, _) in enumerate(p.setup):
        if i == 19:
            tx(ocpt_run._packet(2))
        if pkt == sine.QUERY:
            tx(pkt, key)
            for request, values in wave.tables:
                tx(request)
                wire.events.append((values, b"\x00"))
            tx(pkt, key if fault != "id" else ((p.identifier + 1) % 65536).to_bytes(2, "little"))
        elif pkt == sine.PROFILE:
            tx(pkt, b"\x03" if fault == "profile" else b"\x00")
        else:
            tx(pkt, startup if pkt == CHECK else b"")
    tx(p.request)
    divisor = p.timing.low * (p.groups >> 2)
    count = program["points"]
    wire.words = []
    for i in range(count):
        groups = (32709 + i * 2, 32746 + i, 32788 + i * 3, 32753 - i)
        extra = (32856, 32655)
        if i == 4:
            if fault == "current":
                groups = (38100,) * 4
            if fault == "aux":
                extra = (33001, 28070)
            if fault == "bad-word":
                groups = (65536,) * 4
        wire.words.append(
            b"".join((g * divisor + 1).to_bytes(5, "little") for g in groups) + pack("<HH", *extra)
        )
    limit = (
        4
        if fault in ("aux", "current", "bad-word", "stop", "prefix", "broken-ack")
        else count - 1
        if fault == "last"
        else count
    )
    wire.events.extend([(b"\0", b"")] * limit)
    wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in p.finish:
        tx(pkt)
    base = wire.write

    def write(pkt):
        if pkt == ocpt_run._packet(2):
            wire.connected = True
        if pkt == b"\0" and fault == "broken-ack" and wire.index == 5:
            return 0
        if (
            wire.at > 33
            and wire.at < wire.finish_at
            and pkt == ocpt_run._packet(11, 32768)
            and fault in ("profile", "id")
            and wire.events[wire.at][0] != pkt
        ):
            wire.at = wire.finish_at + 2
        return base(pkt)

    wire.write = write
    normal = wire.read

    def read(size):
        if getattr(wire, "streaming", False):
            if fault in ("last", "prefix", "stop") and wire.index >= limit:
                if fault == "prefix" and wire.index == limit:
                    wire.index += 1
                    return wire.words[limit][:13]
                if fault == "last" and wire.index == limit:
                    raw = normal(size)
                    wire.pause.set()
                    return raw
                wire.pause.set()
                wire.release.wait(0.01)
                return b""
            if fault == "current" and wire.index == 4:
                return normal(5)
            if fault == "aux" and wire.index == 4:
                return normal(21)
        return normal(size)

    wire.read = read
    return replay

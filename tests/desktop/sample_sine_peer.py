"""Portable synthetic AC transcripts. The native comparator checks the encoder."""

from struct import pack, unpack
from threading import Event

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.calibration import DAC_REFERENCES, converter_fields
from voltlab.acquisition.checks import ft_scan, sine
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
    if method == "ftacv":
        fields = {k: FIELDS[k][1] for k in METHODS[method][1]}
        fields.update(
            ei=".32746",
            ef=".64",
            segments="2",
            amp="31",
            freq="12.5",
            points="32",
            total="8192",
            qt="0",
            sens="1e-3",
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
    ft = program["method"] == "FTACV"
    wave = (ft_scan if ft else sine).waveform(
        p, cal["dac"][p.band - 2]["factor"] if fault != "calibration" else 1.0
    )
    wire.primary = p.request
    startup = round((32768 - p.initial * 32768 / 10) * 50000).to_bytes(4, "little")
    key = p.identifier.to_bytes(2, "little")

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    for i, (pkt, _) in enumerate(p.setup):
        if i == (21 if ft else 19):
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
    if ft:
        from math import pi, sin

        limit = 127
        wire.words = [
            pack("<H", 32768 + round(250 * sin(2 * pi * i / p.grid.points)))
            for i in range(program["points"])
        ]
        if fault == "current":
            wire.words[31] = pack("<H", 49000)
    else:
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
        if p.compensated:
            _bias_script(wire, program["automatic"], fault)
        elif program["automatic"]:
            controls_at = len(wire.events)
            # Four ordinary points. At the next position the native selector
            # moves 3->4->5->4 and then stays at 4 despite the weak signal.
            for i in range(4):
                wire.words[i] = wire.words[i][:20] + pack("<HH", 35100, 30500)
            small = wire.words[4]
            peak = small[:20] + pack("<HH", 65100, 501)
            wire.words[4:4] = [small, small, peak]
            wire.events.extend([(b"\0", b"")] * 8)
            if fault in ("limit-trial", "railed", "inverted"):
                hi, lo = {
                    "limit-trial": (40100, 32300),
                    "railed": (65535, 32000),
                    "inverted": (32121, 33000),
                }[fault]
                wire.words[4] = small[:20] + pack("<HH", hi, lo)
            elif fault != "short-trial":
                wire.events.append((b"\x01\x04", b""))
                if fault not in ("stop-trial", "partial-trial"):
                    wire.events.extend([(b"\x01\x05", b""), (b"\x01\x04", b"")])
                    wire.events.extend([(b"\0", b"")] * (2 * (count - 4) - int(fault == "decision-only")))
        else:
            wire.events.extend([(b"\0", b"")] * limit)
    tail = ocpt_run.MARKER
    if fault == "guard-and-tail":
        # Synthetic lower monitor limit with no range or next-point ACK.
        # A different, unframed word sequence follows ESC in lieu of a marker.
        assert program["automatic"]
        del wire.events[controls_at:]
        wire.words[0] = wire.words[0][:20] + pack("<HH", 33400, 27100)
        tail = bytes(range(24))
    if fault == "extra":
        tail = bytes.fromhex("7788") + tail
    if fault == "ft-tail":
        tail = (b"\x00\x80" if p.grid.segments == 2 else b"") + b"\x55" + b"\xe0" * 15 + b"\x55\x55"
    wire.events.extend([(b"\x1b", b""), (b"\x1b", tail)])
    wire.finish_at = len(wire.events)
    for pkt, _ in p.finish:
        tx(pkt)
    base = wire.write

    def write(pkt):
        if fault == "bias-short" and pkt == b"\x02\0\x80":
            return 1
        if fault == "bias-stop" and pkt == b"\x02\0\x80":
            sent = base(pkt)
            wire.pause.set()
            wire.release.wait(2)
            return sent
        if fault == "short-trial" and pkt == b"\x01\x04":
            return 1
        if fault == "decision-only" and pkt == b"\x00" and wire.index == len(wire.words):
            wire.pause.set()
        if pkt == ocpt_run._packet(2):
            wire.connected = True
        if pkt == b"\0" and fault == "broken-ack" and wire.index == 5:
            return 0
        if (
            wire.at > 33
            and wire.at < wire.finish_at
            and pkt == p.finish[0][0]
            and fault in ("profile", "id")
            and wire.events[wire.at][0] != pkt
        ):
            wire.at = wire.finish_at + 2
        return base(pkt)

    wire.write = write
    normal = wire.read

    def read(size):
        if getattr(wire, "streaming", False):
            if fault in ("stop-trial", "partial-trial") and wire.index >= 5:
                if wire.index == 5 and fault == "partial-trial":
                    wire.index += 1
                    return wire.words[5][:13]
                wire.pause.set()
                wire.release.wait(0.01)
                return b""
            if fault in ("last", "prefix", "stop") and wire.index >= limit:
                if fault == "prefix" and wire.index == limit:
                    wire.index += 1
                    return wire.words[limit][: (1 if ft else 13)]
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


def _bias_script(wire, automatic, fault):
    """Independent replies for unit DAC ratio and a 45/53 Hz sine."""

    # Two ordinary points at code 4, then a gain redistribution at the
    # third potential. The two peak words have an exact zero midpoint.
    def frame(i, high, low):
        return wire.words[i][:20] + pack("<HH", high, low)

    weak = wire.words[0]
    trial = frame(2, 64100, 1436)
    for i in range(len(wire.words)):
        wire.words[i] = frame(i, 35450, 30030)
    wire.words[2] = frame(2, 39000, 30000)
    wire.words.insert(2, trial)
    if automatic:
        wire.words.insert(0, weak)
        wire.events.extend([(b"\0", b""), (b"\x01\x04", b"")])
    zeroes = 3 if automatic else 2
    wire.events.extend([(b"\0", b"")] * (2 * zeroes))
    if fault == "bias-short":
        return
    wire.events.append((b"\x02\0\x80", b""))
    if fault == "bias-stop":
        return
    wire.events.extend([(b"\x43", b""), (b"\x01\x57\x7f", b"")])
    wire.events.extend([(b"\0", b"")] * (zeroes - 1))
    if fault == "bias-bound":
        # Neither the residual nor the bias alone reaches 1 mA.
        j = 4 + int(automatic)
        wire.words[j] = frame(j, 64100, 1450)
        return
    wire.events.extend([(b"\0", b"")] * (zeroes * (len(wire.words) - 4 - int(automatic))))

"""USB peer for a potentiostatic step. Finite replies and no I/O."""

from tests.desktop.test_sample_route import Replay, design
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks.common import CHECK
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS


def experiment(method, **changes):
    f = {k: FIELDS[k][1] for k in METHODS[method][1]}
    f.update(ei="0.30007", qt="0", sens="0.001")
    if method == "ipad":
        f.update(
            ei=".31512",
            peak=".45",
            ret=".1819",
            stay=".235",
            ox=".48357",
            red=".18254",
            repeat="10",
            forward=".1731",
            backward=".246",
            t1=".0621",
        )
    elif method in ("dpa", "ddpa", "tpa"):
        f.update(ei="0.32104", e1=".33512", e2=".23999", repeat="12", t1=".079", t2=".135")
        if method == "tpa":
            f.update(e3=".26", ef=".34", t3=".055")
        else:
            f.update(clean=".31134", cleanT=".041")
            if method == "ddpa":
                f.update(e3=".3467", e4=".2819", clean2=".2919", cleanT2=".05", t3=".067", t4=".088")
    elif method in ("dpv", "npv", "swv", "dnpv"):
        f.update(ei=".26", ef=".34", si="4")
        if method != "npv":
            f.update(amp="25")
        if method == "swv":
            f.update(freq="15")
        else:
            f.update(sample="0.0167", period="0.2")
            if method == "dnpv":
                f.update(width1="0.05", width2="0.045")
            else:
                f.update(width="0.05")
    elif method == "ssf":
        f.update(ei=".31456", si="2", dt=".015", sequence=".24:.32:100:.318:.15,.32:.25:500:.267:.09")
    elif method == "step":
        f.update(steps="0.32:0.3,0.24:0.6,0.30:0.15", cycles="2", dt="0.015")
    else:
        f.update(count="3", pulse="0.125", fast="0.005")
        f.update(dict(el="0.25", eh="0.33773", pn="n") if method == "ca" else dict(ef="0.378"))
    f.update(changes)
    return dict(design(), name=method.upper() + " test", tech=method, fields=f)


def transcript(row, fault=None, *, ratio_bytes=None):
    peer = Replay(design(), fault if fault == "stop" else None)
    wire = peer.wire
    del wire.events[33:]
    native, program, audit = sample_route.resolve(row)
    if ratio_bytes is not None:
        from voltlab.acquisition import chi660

        ratio = chi660.ratio_value(ratio_bytes)
        native = sample_route.adc(audit["operationalPlan"], ratio=ratio)
        wire.events[:] = [(p, ratio_bytes if p == chi660.RATIO_QUERY else r) for p, r in wire.events]
    auxiliary = (
        dict(zero=0.0, gain=1.0, channel=2, span=10.0) if program.get("auxiliaryVoltage") else None
    )
    spec = sample_route.channel(
        native, audit, dict(zero=0.0, gain=1.0, channel=1, span=10.0), auxiliary=auxiliary
    )
    wire.primary = native.request
    startup = round((32768 - program["previewSetpointV"] * 32768 / 10) * 50000).to_bytes(4, "little")

    def tx(pkt, reply=b""):
        wire.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

    index = 19 if row["tech"] in ("step", "dnpv", "dpa", "ddpa", "tpa", "ipad", "ssf") else 17
    if row["tech"] == "step" and program.get("stepResolutionMV") == 0.2:
        index += 1
    for i, (pkt, _) in enumerate(native.setup):
        if i == index:
            tx(ocpt_run._packet(2))
        tx(pkt, startup if pkt == CHECK else b"")
    tx(native.request)
    width = (
        5
        if program.get("control") == "pulse-time"
        else program["mode"]
        if program.get("control") == "pulse-scan"
        else spec.size
    )
    words = program.get("words", 1)
    if auxiliary and row["tech"] != "ssf":
        width, words = spec.size // 2, 2
    divisors = (1,) if row["tech"] == "ssf" else getattr(spec, "divisors", ()) or (spec.divider,) * words
    wire.words = [
        b"".join(
            int((32768 + (10 if (i // 5) % 2 == 0 else -13) + j * 18) * divisors[j] + i % 5).to_bytes(
                width, "little"
            )
            for j in range(words)
        )
        for i in range(spec.length)
    ]
    if fault == "overcurrent":
        wire.words[4] = b"".join((41000 * d).to_bytes(width, "little") for d in divisors)
    if fault == "bad_half":
        wire.words[4] = wire.words[4][:width] + bytes([255]) * width
    if row["tech"] == "ssf":
        wire.words = []
        for i in range(spec.length):
            frame, j = spec.at(i)
            levels = [32748 + (i + 7 * k) % 41 for k in range(frame.reads)]
            if i == 4 and fault == "overcurrent":
                levels[:2] = [41000, 24536]
            if frame.dual:
                # Keep a voltage probe far above the current limit in ADC
                # space. It must never be interpreted as a second current.
                aux = 65535 if i == 4 and fault == "bad_half" else 34816 + i % 4
                levels = [v for value in levels for v in (value, aux)]
            wire.words.append(
                b"".join(
                    (value * frame.divider).to_bytes(w, "little")
                    for value, w in zip(levels, frame.widths, strict=True)
                )
            )
        frame = spec.at(4)[0]
        width = frame.widths[0]
        divisors = (frame.divider,)
    if row["tech"] == "ipad":
        from struct import pack

        wire.words = [
            pack("<HHI", 32954 + i, 32502 - i, (32737 + i) * spec.divider + i * 13)
            for i in range(spec.length)
        ]
        if fault in ("overcurrent", "bad_half", "ipad_low", "ipad_mean"):
            hi, lo, mean = {
                "overcurrent": (43000, 32740, 32768),
                "bad_half": (32500, 32701, 32768),
                "ipad_low": (33000, 24000, 32768),
                "ipad_mean": (32900, 32500, 36900),
            }[fault]
            wire.words[4] = pack("<HHI", hi, lo, mean * spec.divider)
        width = 2
        divisors = (1, 1, spec.divider)
    if fault in ("part_stop", "part_trip"):
        read = wire.read
        wire.fragment = (
            (41000 * divisors[0]).to_bytes(width, "little")
            if fault == "part_trip"
            else wire.words[4][:-1]
            if row["tech"] == "ssf" and auxiliary
            else wire.words[4][: width - 1]
            if row["tech"] == "ssf"
            else wire.words[4][:3]
            if row["tech"] == "ipad"
            else bytes.fromhex("34815d10")
        )

        def split(size):
            if getattr(wire, "streaming", False) and wire.index == 4 and wire.fault != "stop":
                wire.fault = "stop"
                assert size > len(wire.fragment)
                return wire.fragment
            if fault == "part_trip" and wire.fault == "stop" and getattr(wire, "streaming", False):
                raise AssertionError("过流后不应再读下一段")
            return read(size)

        wire.read = split
    if fault in ("stop", "part_stop", "part_trip", "overcurrent", "bad_half") or row["tech"] in (
        "dnpv",
        "ipad",
        "dpa",
        "ddpa",
        "tpa",
    ):
        wire.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
    wire.finish_at = len(wire.events)
    for pkt, _ in native.finish:
        tx(pkt)
    if fault == "exit":
        wire.events[-1] = (b"exit mismatch", b"")
    return peer

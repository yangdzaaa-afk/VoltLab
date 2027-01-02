"""Check AC sample requests, both DAC tables, ACKs and all three ADC channels offline."""

import argparse
import struct
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition.checks import current_bias, quiet, sine
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.scan_axis import staircase
from voltlab.experiments import sample_route, sine_range
from voltlab.experiments.methods import FIELDS, METHODS

from .alternating import AlternatingHost
from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, X, Y
from .sample_quiet import WithQuiet


class Host(WithQuiet, AlternatingHost):
    abort = False

    def control(self, em, *args):
        if self.cursor == len(self.rx) and self.frames[-1][0] == 67:
            # Force the native table-generation branch. WithQuiet uses
            # self.current for the independent quiet-time readouts.
            self.rx += struct.pack("<H", 0xFFFF)
        else:
            super().control(em, *args)

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x139C, current_bias.SINE_MODES.index(self.plan.bias))
        self.put(OBJ + 0xFF0, int(self.plan.automatic))


def automatic_raw(scan, record, raw):
    if record is not None:
        t = record[0][0].metadata["样品采集核查"]["series"]
        words = [raw[i : i + 24] for i in range(0, len(raw), 24)]
        for trial in reversed(t["range_trials"]):
            words.insert(trial["index"] - 1, bytes.fromhex(trial["raw_hex"]))
        return b"".join(words)
    if scan.compensated:
        d = scan.timing.low * (scan.groups >> 2)
        # A centering step, a near-rail input with a same-position retry,
        # the opposite polarity and a no-op. The first weak signal raises
        # the initial range when automatic selection is enabled.
        reads = [(33000, 32500)] if scan.parameters.automatic else []
        if not scan.parameters.automatic and scan.parameters.code == 1:
            reads = [(36600, 29000)] * scan.timing.count
        else:
            reads += [(64100, 1436), (39000, 30000), (36000, 22000)]
            reads += [(35600, 30200)] * (scan.timing.count - 2)
        return b"".join(
            b"".join((d * (32748 + i + j) + i).to_bytes(5, "little") for j in (7, 21, -3, -15))
            + struct.pack("<HH", *peaks)
            for i, peaks in enumerate(reads)
        )
    # Six upward steps, one accepted point, a reduction and a small
    # signal. The reduction inhibits subsequent upward transitions.
    d = scan.timing.low * (scan.groups >> 2)
    tiny = (33197, 32280)
    reads = [tiny] * 6 + [(39100, 21288), (65300, 470)] + [tiny] * (scan.timing.count - 1)
    return b"".join(
        b"".join((d * (32761 + i + j) + i).to_bytes(5, "little") for j in (7, 21, -3, -15))
        + struct.pack("<HH", *peaks)
        for i, peaks in enumerate(reads)
    )


def decisions(scan, spec, raw):
    replies = bytearray()
    accepted = []
    waits = []
    ranger = sine_range.Ranger(scan, spec, 0.25) if scan.feedback else None
    for start in range(0, len(raw), 24):
        data = raw[start : start + 24]
        i = len(accepted)
        if ranger:
            feedback = ranger.decide(data, i)
            replies.extend(feedback.control)
            waits.extend(ms for block, ms in feedback.blocks if ms)
            ranger.advance(feedback)
            if feedback.repeat:
                continue
        accepted.append((ranger.spec if ranger else spec).sample(data, i, 0))
        replies.append(0)
    assert len(accepted) == scan.timing.count
    return accepted, bytes(replies), tuple(waits)


def compare(host, row, *, ratio=1.0, factors=(1.0,) * 4, record=None):
    from voltlab.experiments.native_program import adc

    _, pr, audit = sample_route.resolve(row)
    raw = None
    zero, gain = 0.002, 0.997
    if record is not None:
        from voltlab.workflow.sample_bytes import _words

        t = record[0][0].metadata["样品采集核查"]
        assert len(record) == 3 and t["series"]["state"] == "complete"
        ratio = t["ratio"]
        factors = [c["factor"] for c in t["calibration"]["dac"]]
        zero, gain = (t["series"]["spec"][k] for k in ("adc_zero", "adc_gain"))
        raw = _words(record[0][0], pr["points"], 24).tobytes()
    scan = adc(audit["operationalPlan"], ratio=single(ratio))
    p = scan.parameters
    plan = SimpleNamespace(
        method=p.method,
        automatic=p.automatic,
        bias=p.bias,
        compensated=scan.compensated,
        mv=1000 * p.start,
        end_mv=1000 * p.stop,
        width=1000 * max(abs(p.start), abs(p.stop)),
        up=p.start < p.stop,
        step_mv=p.step * 1000,
        amplitude_mv=p.amplitude * 1000,
        frequency=p.frequency,
        period_ms=p.period * 1000,
        interval=p.period,
        range_code=p.code,
        sensitivity=single(10**-p.code),
        phase_count=scan.groups,
        timing=scan.timing,
        count=scan.timing.count,
    )
    if scan.feedback:
        raw = automatic_raw(scan, record, raw)
    host.seconds = pr.get("quietSeconds", 0)
    host.profile = 0
    host.em.mem_write(0xD915E8, struct.pack("<f", ratio))
    host.em.mem_write(0xD915F0, struct.pack("<4f", *factors))
    check = round((32768 - 32768 * p.start / 10) * 50000).to_bytes(4, "little")
    host.replay(plan, internal=False, zero=zero, gain=gain, check=check, raw=raw)
    assert host.cursor == len(host.rx)
    assert host.get(OBJ + 0x1340) == plan.count
    assert host.get(OBJ + 0x1AA8) & 65535 == scan.identifier
    assert host.f(0x1624) == scan.timing.interval
    assert bool(host.codes) == bool(host.seconds)
    spec = sample_route.channel(scan, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    assert host.current == [quiet.current(v, spec) for v in host.codes]
    expected = []
    wave = sine.waveform(scan, single(factors[scan.band - 2]))
    setup = sample_route.external_setup(scan, p.method)
    for i, (pkt, delay) in enumerate(setup):
        if pkt == sine.QUERY:
            expected.append((pkt, b"", ()))
            expected.extend((cmd, data, ()) for cmd, data in wave.tables)
            continue
        waits = (17,) if pkt[0] == 2 else (100, 5, 10) if delay == 115 else (delay,) if delay else ()
        expected.append((pkt, b"", waits))
        if i and setup[i - 1][0] == quiet.AUX_ZERO:
            expected.extend((quiet.CURRENT, b"", ()) for _ in host.codes)
    points, acks, delays = decisions(scan, spec, host.raw)
    expected.append((scan.request, acks + bytes([27, 27]), (*delays, 100, 100)))
    expected.extend((pkt, b"", (ms,) if ms else ()) for pkt, ms in scan.finish)
    for (tx, echo), (packet, _, _) in zip(host.records, expected, strict=True):
        assert tx == ECHO + packet and echo == ECHO, (tx.hex(), packet.hex())
    assert host.tx == b"".join(ECHO + pkt + suffix for pkt, suffix, _ in expected)
    assert [(i, d) for i, d in host.waits if d != 1] == [
        (i, t) for i, (_, _, waits) in enumerate(expected, 1) for t in waits
    ]
    coords = staircase(spec, dict(start=p.start, stop=p.stop, increment=p.step, legs=1))
    for i, x in enumerate(coords):
        point = points[i]
        assert host.series(X + 4 * i, 1)[0] == x
        for j, y in enumerate(point.values):
            assert host.series(Y + 4 * (i + j * plan.count), 1)[0] == y
            if record is not None:
                assert record[j][1][1][i] == x and record[j][1][2][i] == y
    return plan.count


def verify(exe, *, automatic=False, bias=False):
    forbid_serial()
    host = Host(exe)
    total = cases = 0
    for tech, end in (("acv", 10000), ("shacv", 5000)):
        for i, f in enumerate(
            (
                0.1,
                0.75,
                1.0,
                3.17,
                5.001,
                6.1,
                9.991,
                10.0,
                10.01,
                17.4,
                100.0,
                120.0,
                850.0,
                1000.0,
                1777.0,
                end,
            )
        ):
            for j in range(2):
                cfg = {k: FIELDS[k][1] for k in METHODS[tech][1]}
                a, b = (".36643", ".34412") if j else (".28928", ".31685")
                cfg.update(
                    ei=a,
                    ef=b,
                    si="4.2",
                    freq=str(f),
                    period=str(max(0.181, 0.11 + 1 / f)),
                    sens="1e-" + str(1 + (i + 5 * j) % 12),
                    qt="0.06" if i % 3 else "0",
                    amp=str((1.67, 8.8, 12.1, 44, 46, 79.2, 120, 360)[(i * 2 + j) % 8]),
                    auto="on" if automatic else "off",
                    bias=("below1", "below100", "on")[(i + j) % 3] if bias else "off",
                )
                row = dict(
                    tech=tech,
                    name="Synthetic alternating scan",
                    fields=cfg,
                    basis="rhe",
                    ref=dict(kind="total", offset=".3"),
                    area="",
                )
                total += compare(
                    host, row, ratio=(1.012 if j else 0.996), factors=(0.987, 1.018, 0.991, 1.006)
                )
                cases += 1
    return cases, total


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请勿禁用断言")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("exe", type=Path)
    cli.add_argument(
        "--auto", action="store_true", help="Include repeated range trials before each accepted point"
    )
    cli.add_argument(
        "--bias",
        action="store_true",
        help="Check frequency gates, current compensation and trial replies",
    )
    args = cli.parse_args()
    print(
        "ACV / SHACV matched %d programs and %d three-channel frames"
        % verify(args.exe, automatic=args.auto, bias=args.bias)
    )

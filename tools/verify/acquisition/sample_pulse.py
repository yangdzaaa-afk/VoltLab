"""Exercise the 21.02 pulse voltage programs offline, including non-integer origins."""

import argparse
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.scan_axis import staircase
from voltlab.experiments import sample_pulse, sample_route
from voltlab.experiments.methods import FIELDS, METHODS

from .daily_native import forbid_serial
from .dummy import OBJ, X, Y
from .pulse_scan import PulseHost
from .sample_quiet import WithQuiet
from .sample_steps import check_control


class Host(WithQuiet, PulseHost):
    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        self.put(OBJ + 0xFFC, int(p.open1))
        self.floats(
            {
                0x15D8: p.end_mv / 1000,
                0x15EC: p.step_mv / 1000,
                0x1628: p.amplitude_mv / 1000,
                0x1614: p.hold_ms / 1000,
                0x1618: p.second_ms / 1000,
                0x161C: p.sample_us / 1_000_000,
                0x162C: p.frequency,
            }
        )


def original(row, count):
    c = sample_pulse.settings(row)
    f = row["fields"]
    return SimpleNamespace(
        method=c["method"],
        open1=f.get("open1") == "on",
        mv=c["start_mv"],
        end_mv=c["end_mv"],
        width=max(abs(c["start_mv"]), abs(c["end_mv"])),
        up=c["end_mv"] > c["start_mv"],
        step_mv=c["step_mv"],
        amplitude_mv=c.get("amplitude_mv", 0),
        hold_ms=c.get("width_ms", 0),
        second_ms=c.get("second_ms", 0),
        frequency=c.get("frequency", 0),
        sample_us=c.get("sample_us", 0),
        period_ms=c["period_ms"] if "period_ms" in c else 1000 / c["frequency"],
        interval=c["period_ms"] / 1000 if "period_ms" in c else 1 / c["frequency"],
        range_code=-Decimal(str(f["sens"])).normalize().as_tuple().exponent,
        sensitivity=single(float(f["sens"])),
        count=count,
    )


def compare(host, row, abort=False, *, records=None, buffered=False):
    if buffered:
        # Simulate the original host's deferred transfer only. The ordinary
        # sample execution path requires two live half-cycle checks.
        from voltlab.experiments.native_program import adc, describe
        from voltlab.experiments.operating_plan import compile_operating_plan

        audit = compile_operating_plan(row)
        native = adc(audit["operationalPlan"])
        program = describe(row)
        assert program["readout"] == "buffered" and program["method"] == "SWV"
        assert not program["dispatchable"] and not records and not abort
    else:
        native, program, audit = sample_route.resolve(row)
    source = original(audit["operationalPlan"], program["points"])
    host.seconds, host.abort = program.get("quietSeconds", 0.0), abort
    check = round((32768 - source.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
    if program.get("correctedWindowUS") == 510:
        # Capture the actual 21.02 bug first. Never compare against a
        # synthetic host reply or silently count this as 510 µs parity.
        assert source.sample_us == 510 and source.method in ("DPV", "NPV")
        assert not abort
        host.replay(source, zero=0.007, gain=0.993, internal=False, check=check)
        assert not host.halted and host.cursor == len(host.rx)
        assert host.get(OBJ + 0x1B94) == 3 and host.get(OBJ + 0x1B78) == 1
        assert native.timing.mode == 4 and native.timing.low == 255
        # 511 requests a 4-byte ADC sample with 255 complete 2 µs ticks.
        # The full command and all points are checked against that path.
        source.sample_us = 511
    if records is not None:
        from voltlab.workflow import sample_bytes

        name = records[0][0]
        t = name.metadata["样品采集核查"]["series"]
        assert t["request_hex"] == native.request.hex() and t["received"] == source.count
        raw = sample_bytes._words(
            name, source.count, program.get("frameBytes", program["words"] * 4)
        ).tobytes()
        host.replay(
            source,
            raw=raw,
            zero=t["spec"]["adc_zero"],
            gain=t["spec"]["adc_gain"],
            internal=False,
            check=bytes.fromhex(t["startup_raw_hex"]),
        )
    else:
        host.replay(source, zero=0.007, gain=0.993, internal=False, check=check)
    assert not host.halted and host.cursor == len(host.rx)
    assert host.get(OBJ + 0x19A8) == int(abort)
    count = host.get(OBJ + 0x1340)
    assert count == (0 if abort else source.count)
    spec = sample_route.channel(native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    check_control(host, native, program, spec, abort, host_end=source.method == "DNPV")
    coords = staircase(
        spec,
        dict(start=source.mv / 1000, stop=source.end_mv / 1000, increment=source.step_mv / 1000, legs=1),
    )
    for i, x in enumerate(host.series(X, count)):
        p = spec.sample(host.raw[i * spec.size : (i + 1) * spec.size], i, 0)
        assert x == next(coords), (i, x)
        for j, val in enumerate(p.values):
            y = host.series(Y + 4 * (j * count + i), 1)[0]
            assert y == val, (source.method, i, j, y, val)
            if records is not None:
                assert records[j][1][1][i] == x and records[j][1][2][i] == y
    return count


def design(
    tech, code, amp=25, start=-0.03109, end=0.02891, step=3, qt=0.0, width=50, sample=16700, freq=15
):
    f = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    f.update(ei=str(start), ef=str(end), si=str(step), qt=str(qt), sens=f"1e-{code}")
    if tech != "npv":
        f["amp"] = str(amp)
    if tech == "swv":
        f["freq"] = str(freq)
    else:
        f["width1" if tech == "dnpv" else "width"] = str(width / 1000)
        f["sample"] = str(sample / 1e6)
        f["period"] = "0.2"
        if tech == "dnpv":
            f["width2"] = "0.045"
    return dict(name="Pulse " + tech, tech=tech, fields=f, basis="raw", area="")


def square_cases():
    # Exercise both sides of each relay and pole transition, and all
    # five ADC modes. Never pass a buffered program to an instrument.
    for code in range(1, 13):
        for hz in (1, 1.9073486328125, 10.25, 490, 500.5, 1200, 1250.75, 100000):
            yield code, hz
    for code, hz in (
        (8, 8.33525),
        (8, 83.35252),
        (8, 100),
        (7, 833.52525),
        (7, 1000),
        (5, 8335.25),
        (6, 10000),
        (4, 83352.51),
        (5, 100000),
    ):
        for delta in (-0.1, 0.1):
            if hz + delta <= 100000:
                yield code, hz + delta


def verify_square(host):
    runs = total = 0
    for code, hz in square_cases():
        buffered = hz > 1200.0061
        row = design("swv", code, freq=hz, qt=0 if buffered or runs % 2 else 0.07)
        total += compare(host, row, buffered=buffered)
        runs += 1
    return runs, total


def verify_windows(host):
    count = points = 0
    for method in ("dpv", "npv"):
        for width, period, sample in (
            (1000, 10000, 100),
            (1000, 10000, 500),
            (1001, 10001, 500),
            (1022, 12300, 511),
            (1234, 20123, 510),
            (3510, 10000, 510),
            (4000, 20000, 1500),
            (10000, 100000, 5000),
            (10001, 37821, 2017),
            (50660, 111234, 16667),
            (500000, 1100000, 131070),
            (500000, 1100000, 131071),
            (500000, 1100000, 131072),
            (502001, 1111991, 191717),
            (1000000, 2000000, 250000),
            (7500000, 20000000, 2500000),
            (10000000, 50000000, 5000000),
        ):
            for code in (3, 7, 8, 9, 12):
                row = design(method, code, qt=0.07 if code in (3, 9) else 0.0, sample=sample)
                row["fields"].update(period=str(period / 1e6), width=str(width / 1e6))
                points += compare(host, row)
                count += 1
    return count, points


def verify(exe):
    forbid_serial()
    host = Host(exe)
    runs, total = verify_square(host)
    windows, points = verify_windows(host)
    runs += windows
    total += points
    for m in sorted(sample_pulse.SCANS):
        total += compare(host, design(m, 4, start=-2.5, end=2.5, step=1))
        runs += 1
        for code in range(1, 13):
            for w, us, hz in (
                (10, 5000, 100),
                (11, 5000, 99),
                (50, 16700, 8),
                (35, 5000, 9),
                (20, 7000, 15),
            ):
                row = design(
                    m, code, amp=-7 if m == "dpv" and code % 2 else 25, width=w, sample=us, freq=hz
                )
                try:
                    total += compare(host, row)
                except Exception:
                    print(m, code, w, us, hz)
                    raise
                runs += 1
            for abort in (False, True):
                total += compare(host, design(m, code, start=0.02099, end=-0.03901, qt=0.07), abort)
                runs += 1
    for us, w1, w2, period in (
        (1000, ".024999", ".025", ".05"),
        (8001, ".016002", ".016002", ".05"),
        (2006, ".032", ".035", ".1"),
        (2069, ".302", ".51", "1.1"),
        (131070, ".51", ".42", "1.25"),
        (131071, "1.210007", "1.5", "4.556321"),
        (131072, "3.478", "1.11", "10"),
        (500000, "10", "9", "50"),
    ):
        row = design("dnpv", 8, sample=us, qt=0.07)
        row["fields"].update(width1=w1, width2=w2, period=period, open1="on")
        for abort in (False, True):
            total += compare(host, row, abort)
            runs += 1
    return runs, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("21.02 original pulse scans and points:", verify(parser.parse_args().exe))

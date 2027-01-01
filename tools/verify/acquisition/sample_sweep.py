"""Run 21.02 CV and LSV against independent synthetic conversion windows."""

import argparse
import struct
from decimal import Decimal
from math import log10
from pathlib import Path
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.decoders.adc import single, sweep
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, Host, X, Y
from .we1_range_native import ScanHost


class Receiver(ScanHost):
    def __init__(self, exe):
        super().__init__(exe)
        for address in (0x7C99F0, 0x7C9A80, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=address, end=address)

    def settings_boundary(self):
        super().settings_boundary()
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))
        self.put(OBJ + 0xFB4, int(self.end is not None))
        if self.end is not None:
            self.floats({0x15D8: self.end})

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 13:
            return super().observe(em, addr, *args)
        Host.observe(self, em, addr, *args)
        assert self.cursor == len(self.rx) and not self.payload
        mode = self.get(OBJ + 0x1B94)
        width = {2: 2, 4: 4, 5: 5, 6: 5, 14: 2}[mode]
        div = int(self.f(0x1E3C)) if mode in (4, 5, 6) else 1
        per_mv = round(0.001 / self.f(0x1890)) if mode == 6 else 1
        reads = self.plan.step_mv * per_mv
        assert abs(reads - round(reads)) < 1e-8
        conversions = self.get(OBJ + 0x1B88) * round(reads)
        assert 0 < conversions <= 200000 and 0 < div < 1 << 24
        self.raw = b"".join(
            (bytes([3 + i % 4]) if mode == 14 else b"")
            + (div * (32758 + (i * 13) % 20) + i % div).to_bytes(width, "little")
            for i in range(conversions)
        )
        self.payload = True
        self.rx += self.raw


def compare(h, row, ratio=1.0):
    native, program, audit = sample_route.resolve(row)
    if ratio != 1.0:
        native = sample_route.adc(audit["operationalPlan"], ratio=ratio)
    fields = audit["operationalPlan"]["fields"]
    a, lo, hi, up = sample_route.scan_bounds(fields)
    h.a, h.lo, h.hi, h.up = a * 1000, lo * 1000, hi * 1000, up
    h.legs, h.rate = int(fields.get("cl", 1)), float(fields["v"])
    h.end = float(fields["endE"]) if fields.get("endE") else None
    h.ratio = ratio
    auto = fields["auto"] == "on"
    code = 3 if auto else round(-log10(float(fields["sens"])))
    h.plan = SimpleNamespace(
        method=program["method"],
        range_code=code,
        sensitivity=single(10.0**-code),
        mv=h.a,
        interval=0.001,
        count=32,
        rate=h.rate,
        width=10,
        up=h.up,
        step_mv=float(fields["si"]),
        timing=SimpleNamespace(mode=14 if auto else 4),
    )
    target = sample_route.setpoint(native, program["method"], ratio)
    check = round((32768 - target * 32768 / 10) * 50000).to_bytes(4, "little")
    h.replay(h.plan, internal=False, partial=True, check=check)
    n = h.get(OBJ + 0x1340)
    assert not h.halted and h.cursor == len(h.rx) and n == program["points"]
    setup = sample_route.external_setup(native, program["method"])
    expected = (*setup, (native.request, 200), *native.finish)
    waits = [0] * len(expected)
    for i, ms in h.waits:
        waits[i - 1] += ms
    for (tx, rx), (pkt, ms), delay in zip(h.records, expected, waits, strict=True):
        assert tx == ECHO + pkt and rx == ECHO and delay == ms, (tx.hex(), pkt.hex(), delay, ms)
    assert h.tx == b"".join(
        tx + (b"\x1b\x1b" if i == len(setup) else b"") for i, (tx, _) in enumerate(h.records)
    )
    spec = sample_route.channel(native, audit, dict(zero=h.f(0x1820), gain=h.f(0x1828)))
    assert len(h.raw) == n * spec.size
    assert list(sweep(spec, a, lo, hi, up)) == list(h.series(X, n))
    for i, y in enumerate(h.series(Y, n)):
        point = spec.sample(h.raw[i * spec.size : (i + 1) * spec.size], i, 0.0)
        assert y == point.value, (i, y, point.value)
    return n, len(h.raw)


def verify(exe):
    forbid_serial()
    h = Receiver(exe)
    rates = (
        0.001,
        0.1,
        0.5,
        0.51,
        0.515,
        0.9998,
        1,
        1.01,
        1.125,
        2.125,
        5.11,
        7.5,
        7.62939453125,
        9.98,
        10,
        10.1,
        50.08,
        100.3,
        200.1,
        251.25,
        501,
        510,
        781.25,
        1001,
        1562.5,
        3000,
    )
    runs = points = size = 0
    for tech in ("cv", "lsv"):
        for auto in (False, True):
            for i, rate in enumerate(rates):
                if auto and rate > 10:
                    continue
                f = {k: FIELDS[k][1] for k in METHODS[tech][1]}
                code = 1 + i % 12
                f.update(v=str(rate), qt="0", sens=f"1e-{code}", auto="on" if auto else "off", si="2")
                for direction in (1, -1):
                    row = dict(name="Native sweep", tech=tech, basis="raw", area="", fields=f)
                    if tech == "cv":
                        f.update(
                            ei=".000743",
                            el="-.017257",
                            eh=".016743",
                            cl=str(1 + i % 4),
                            pn="p" if direction == 1 else "n",
                            endE=".008743" if direction == 1 else "-.007257",
                        )
                    else:
                        f.update(
                            ei=".016743" if direction < 0 else "-.017257",
                            ef=".016743" if direction > 0 else "-.017257",
                        )
                    n, b = compare(h, row)
                    runs += 1
                    points += n
                    size += b
    return runs, points, size


def verify_wide(exe):
    from tests.desktop.test_sample_sweep_levels import design

    forbid_serial()
    h = Receiver(exe)
    runs = points = size = 0
    for code, ratio in enumerate((single(0.9872), 1.0, single(1.00321)), start=3):
        for method in ("cv", "lsv"):
            row = design(method)
            f = row["fields"]
            f.update(sens=f"1e-{code}", qt="0")
            for rate, auto in ((0.5, False), (2.125, True), (6.5, False), (32.5, False), (750, False)):
                f.update(v=str(rate), auto="on" if auto else "off")
                n, b = compare(h, row, ratio)
                runs += 1
                points += n
                size += b
    # Independent boundaries exercise the pre-grouping single-precision
    # increment, including windows where a direct V/1000 would shift X.
    for s in range(1, 65):
        row = design("lsv")
        row["fields"].update(ei="1.4", ef=str(Decimal("1.4") + Decimal(16 * s) / 1000), qt="0", si=str(s))
        n, b = compare(h, row)
        runs += 1
        points += n
        size += b
    return runs, points, size


def verify_fine(exe):
    """Vary direction, storage interval, input range and analog clock independently."""
    from tests.desktop.test_sample_scan import scan

    forbid_serial()
    h = Receiver(exe)
    runs = points = size = 0
    for tick in range(1, 10):
        for j, rate in enumerate((0.001, 0.63, 1.05, 36.5, 73.33, 151.75, 199)):
            row = scan("lsv", False)
            steps = 12 + 120 // tick
            distance = Decimal((-1) ** (j + tick) * steps * tick) / 10000
            row["fields"].update(
                ei=".25",
                ef=str(Decimal(".25") + distance),
                si=str(Decimal(tick) / 10),
                v=str(rate),
                sens=f"1e-{1 + (j * 2 + tick) % 12}",
            )
            n, b = compare(h, row)
            assert n == steps and b == 5 * n * tick
            runs += 1
            points += n
            size += b
    row = scan("lsv", False)
    row["fields"].update(ei="-3", ef="3.6", v="32.5", si=".8", sens="1e-4")
    n, b = compare(h, row)
    assert n == 8250 and b == 5 * n * 4
    return runs + 1, points + n, size + b


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--wide", action="store_true")
    cases.add_argument("--fine", action="store_true")
    args = parser.parse_args()
    print(
        "Native 21.02 CV/LSV matched runs, points and raw bytes",
        (verify_fine if args.fine else verify_wide if args.wide else verify)(args.exe),
    )

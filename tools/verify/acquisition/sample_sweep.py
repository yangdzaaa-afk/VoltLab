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
    auxiliary = False
    header_only = False
    turned_count = None

    def __init__(self, exe):
        super().__init__(exe)
        for address in (0x7C99F0, 0x7C9A80, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=address, end=address)

    def settings_boundary(self):
        super().settings_boundary()
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))
        self.put(OBJ + 0xFB4, int(self.end is not None))
        if self.auxiliary:
            self.put(OBJ + 0x19B4, 1)
        if self.end is not None:
            self.floats({0x15D8: self.end})

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 13:
            return super().observe(em, addr, *args)
        Host.observe(self, em, addr, *args)
        assert self.cursor == len(self.rx) and not self.payload
        if self.header_only:
            self.halted = "before raw"
            em.emu_stop()
            return
        mode = self.get(OBJ + 0x1B94)
        assert (mode >= 40) == self.auxiliary
        width = {1: 2, 2: 2, 3: 2, 4: 4, 5: 5, 6: 5, 14: 2, 42: 2, 44: 4, 45: 5, 46: 5, 54: 4}[mode]
        div = int(self.f(0x1E3C)) if mode in (4, 5, 6, 44, 45, 46, 54) else 1
        per_mv = round(0.001 / self.f(0x1890)) if mode in (6, 46) else 1
        reads = 1 if mode in (1, 3) else self.plan.step_mv * per_mv
        assert abs(reads - round(reads)) < 1e-8
        # The synthetic input length changes after a manual turn. Never
        # change the nominal count in the original request or host object.
        conversions = (self.turned_count or self.get(OBJ + 0x1B88)) * round(reads)
        assert 0 < conversions <= 200000 and 0 < div < 1 << 24
        self.raw = b"".join(
            (bytes([3 + i % 4]) if mode in (14, 54) else b"")
            + (div * (32758 + (i * 13) % 20) + i % div).to_bytes(width, "little")
            + (
                (bytes([4 + i % 3]) if mode == 54 else b"")
                + (div * (31321 + (i * 79) % 3000) + (19 * i) % div).to_bytes(width, "little")
                if self.auxiliary
                else b""
            )
            for i in range(conversions)
        )
        self.payload = True
        self.rx += self.raw


class PairedReceiver(Receiver):
    auxiliary = True

    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x717540, 0x71B750)


def compare(h, row, ratio=1.0, *, center=None, buffered=False):
    if buffered:
        from voltlab.experiments.native_program import compile_requests

        audit = sample_route.compile_operating_plan(row)
        program = compile_requests(audit)
        assert program["readout"] == "buffered" and not program["dispatchable"]
        native = sample_route.adc(audit["operationalPlan"])
        assert native.timing.mode == 1
    else:
        native, program, audit = sample_route.resolve(row)
    if ratio != 1.0:
        native = sample_route.adc(audit["operationalPlan"], ratio=ratio)
    fields = audit["operationalPlan"]["fields"]
    if program.get("openCircuitCenter"):
        from .transport import OBJ as HOST

        assert center is not None and center["ratio"] == ratio
        native, fields = sample_route.lsv_center.compile_sweep(
            audit["operationalPlan"],
            program,
            dict(ratio=ratio, lsv_center=center),
            dict(minPotentialV=-10, maxPotentialV=10),
        )
        assert fields["ei"] == h.ocp.floats(HOST + 0x15CC, 1)[0]
        assert fields["ef"] == h.ocp.floats(HOST + 0x15D8, 1)[0]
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
    assert not h.halted and h.cursor == len(h.rx) and n == (h.turned_count or program["points"])
    setup = sample_route.external_setup(native, program["method"])
    expected = (*setup, (native.request, 0 if buffered else 200), *native.finish)
    waits = [0] * len(expected)
    for i, ms in h.waits:
        waits[i - 1] += ms
    for (tx, rx), (pkt, ms), delay in zip(h.records, expected, waits, strict=True):
        assert tx == ECHO + pkt and rx == ECHO and delay == ms, (tx.hex(), pkt.hex(), delay, ms)
    ending = (b"\x12" if h.turned_count else b"") + b"\x1b\x1b"
    assert h.tx == b"".join(
        tx + (ending if i == len(setup) and not buffered else b"") for i, (tx, _) in enumerate(h.records)
    )
    other = None
    if h.auxiliary:
        other = dict(zero=h.f(0x1824), gain=h.f(0x182C))
        gap = h.get(OBJ + 0x1348) // 2
        pos = h.get(OBJ + 0x1980) + 4 * gap
        voltage = struct.unpack(f"<{n}f", h.em.mem_read(pos, 4 * n))
    spec = sample_route.channel(native, audit, dict(zero=h.f(0x1820), gain=h.f(0x1828)), auxiliary=other)
    assert len(h.raw) == n * spec.size
    axis = sweep(spec, a, lo, hi, up)
    if h.turned_count:
        h.check_turn(axis, fields)
    else:
        assert list(axis) == list(h.series(X, n))
    charge = 0.0
    for i, y in enumerate(h.series(Y, n)):
        frame = h.raw[i * spec.size : (i + 1) * spec.size]
        point = spec.sample(frame, i, charge)
        assert y == point.value, (i, y, point.value)
        if h.auxiliary:
            assert spec.voltage(frame) == voltage[i], (i, spec.voltage(frame), voltage[i])
        charge = point.charge
    if h.auxiliary:
        assert charge == h.f(0x1814), (charge, h.f(0x1814))
    return n, len(h.raw)


class TurnReceiver(Receiver):
    """Inject a UI event and Windows queue observations, never a coordinate or stop."""

    def __init__(self, exe, auxiliary, *, send_after=3, backlog=None):
        super().__init__(exe)
        self.auxiliary = auxiliary
        self.send_after, self.backlog = send_after, backlog
        if auxiliary:
            self.load(0x717540, 0x71B750)
        self.put(0xBF8730, self.ui + 0x300)  # MessageBeep after host-side direction change
        self.stub(self.ui + 0x300, 1)
        pump = 0x719E85 if auxiliary else 0x71679B
        self.em.hook_add(UC_HOOK_CODE, self.key, begin=pump, end=pump)

    def key(self, em, address, *args):
        if self.get(OBJ + 0x1340) == self.send_after:
            self.polls = []
            self.put(0xE175C8, 1)

    def _windows(self, em, address, *args):
        from unicorn.x86_const import UC_X86_REG_ESP

        super()._windows(em, address, *args)
        sp = em.reg_read(UC_X86_REG_ESP)
        if self.api[address] == b"ClearCommError" and self.get(sp) in (0x716838, 0x719F20):
            n = self.get(OBJ + 0x1340)
            queued = self.backlog if self.backlog is not None else len(self.raw) // self.turned_count
            if n != self.send_after + 1:
                queued = 0
            self.polls.append((n, queued))
            self.put(self.get(sp + 12) + 4, queued)

    def check_turn(self, axis, fields):
        from voltlab.experiments.cv_reverse import Control

        sent = bytearray()
        port = SimpleNamespace(write=lambda data: sent.extend(data) or len(data))
        control = Control(axis, fields)
        queues = dict(self.polls)
        for i, value in enumerate(self.series(X, self.turned_count), 1):
            assert next(axis) == value
            port.in_waiting = queues.get(i)
            assert control.boundary(port, i, lambda: False) == (i == self.turned_count)
            # The reader may already be acquiring the next window when the operator clicks.
            if i == self.send_after - 1:
                control.request(0, 1)
        event = control.events[0]
        assert sent == b"\x12" and event["sentAfter"] == self.send_after
        assert self.polls == list(enumerate(event["queuedBytes"], self.send_after + 1))
        assert event["appliedAfter"] == self.send_after + (1 if self.backlog == 0 else 2)


def verify_reverse(exe):
    from tests.desktop.test_sample_scan import scan

    forbid_serial()
    runs = points = size = 0
    for auxiliary in (False, True):
        h = TurnReceiver(exe, auxiliary)
        for rate, auto, si in (
            (0.5, False, 1),
            (2, False, 1),
            (20, False, 2),
            (5, True, 2),
            (200 if auxiliary else 500, False, 1),
        ):
            row = dict(scan("cv", auto), basis="raw")
            row["fields"].update(
                ei="0",
                el="-.018",
                eh=".018",
                cl="2",
                v=str(rate),
                si=str(si),
                aux="on" if auxiliary else "off",
            )
            h.turned_count = 29 if si == 1 else 21 if auxiliary and auto else 20
            n, b = compare(h, row)
            runs += 1
            points += n
            size += b
    # Compare identical nominal scans. Even one pending byte defers the host
    # turn by another whole window. The actual ADC words do not determine X.
    row = dict(scan("cv"), basis="raw")
    row["fields"].update(ei="0", el="-.027", eh=".027", cl="2", si="1", sens=".0001")
    for backlog in (0, 1):
        h = TurnReceiver(exe, False, send_after=6, backlog=backlog)
        h.turned_count = 42 if not backlog else 44
        n, b = compare(h, row)
        runs += 1
        points += n
        size += b
    return runs, points, size


def verify_pause(exe):
    """Pump the native common UI flags, never inject a serial pause or stop reply."""
    from .it_stream_clock import ClockHost, PairedClock, timed_voltage_us

    forbid_serial()
    total = points = nbytes = 0
    for method, hosts in (
        ("CV", (Receiver, PairedReceiver)),
        ("LSV", (Receiver, PairedReceiver)),
        ("i-t", (ClockHost, PairedClock)),
    ):
        for host in hosts:
            for resume in (False, True):
                h = host(exe)
                h.load(0x70CC30, 0x70CDFF)
                times = []

                def key(em, address, *args):
                    if address == 0x70CBAF and h.payload and not times and h.get(OBJ + 0x1340) == 3:
                        times.append((h.cursor, len(h.tx)))
                        h.put(0xE175C4, 1)
                    if address == 0x70CC6A:
                        times.append((h.cursor, len(h.tx)))
                        h.put(0xE175C4 if resume else 0xE175C0, 0 if resume else 1)

                for site in (0x70CBAF, 0x70CC6A):
                    h.em.hook_add(UC_HOOK_CODE, key, begin=site, end=site)
                if method == "i-t":
                    us = 6000 if h.auxiliary else 2000
                    h.sens = single(0.0001)
                    h.program = timed_voltage_us(0.005, us, 67, 4, ratio=1.0, auxiliary=h.auxiliary)
                    h.input_points = None if resume else 3
                    plan = SimpleNamespace(
                        method=method, range_code=4, sensitivity=h.sens, mv=5, interval=us / 1e6, count=67
                    )
                    h.replay(plan, internal=False)
                else:
                    h.a = 0 if method == "CV" else -10
                    h.lo, h.hi, h.up, h.legs, h.end, h.rate, h.ratio = (
                        -10,
                        10,
                        True,
                        2 if method == "CV" else 1,
                        None,
                        20.0,
                        1.0,
                    )
                    h.turned_count = None if resume else 3
                    plan = SimpleNamespace(
                        method=method,
                        range_code=3,
                        sensitivity=single(0.001),
                        mv=h.a,
                        interval=0.001,
                        count=32,
                        rate=h.rate,
                        width=10,
                        up=True,
                        step_mv=1,
                        timing=SimpleNamespace(mode=4),
                    )
                    check = round((32768 - h.a * 32768 / 10000) * 50000).to_bytes(4, "little")
                    h.replay(plan, internal=False, partial=True, check=check)
                n = h.get(OBJ + 0x1340)
                assert (
                    not h.halted and h.cursor == len(h.rx) and n == (h.get(OBJ + 0x1B88) if resume else 3)
                )
                assert len(times) == 2 and times[0][0] == times[1][0] and times[1][1] == times[0][1] + 1
                baseline = b"".join(tx for tx, _ in h.records)
                k = times[0][1]
                ending = b"\x13\x11\x1b\x1b" if resume else b"\x13\x1b"
                assert h.tx == baseline[:k] + ending + baseline[k:]
                slot = next(
                    i
                    for i, (tx, _) in enumerate(h.records, 1)
                    if tx[2] == (26 if method == "i-t" else 13)
                )
                # One initial delay, then 100 ms after each pause-control
                # write including the stop inside 0x70CC30. On resume the
                # normal two-ESC termination contributes one final delay.
                assert [ms for i, ms in h.waits if i == slot] == [100] * (4 if resume else 3)
                total += 1
                points += n
                nbytes += len(h.raw)
    return total, points, nbytes


def verify_center(exe):
    from unittest.mock import patch

    from tests.desktop.test_sample_scan import scan
    from voltlab.acquisition import chi660

    from .ocp import Spot
    from .replies import Replies

    forbid_serial()
    h = Receiver(exe)
    h.ocp = Spot(exe)
    z = 32768 * 50000
    cal = struct.pack(
        "<18I", *([z] * 4 + [round(z * 1.9), round(z * 1.96)] * 2 + [32768, 16384] + [z] * 8)
    )
    runs = points = size = 0
    for direction in (1, -1):
        for mv, auto in ((-273.46, False), (0, True), (154.21, True), (3628.45, False)):
            row = scan("lsv", auto)
            f = row["fields"]
            f.update(openCircuit="on", si="1")
            if direction > 0:
                f["ei"], f["ef"] = f["ef"], f["ei"]
            raw = sample_route.resolve(row)[2]["operationalPlan"]["fields"]
            endpoints = tuple(float(raw[k]) for k in ("ei", "ef"))
            expected = h.ocp.capture(cal, 0, round(z * (1 - mv / 10000)), sweep=endpoints)
            peer = Replies(zip(h.ocp.records, h.ocp.responses, strict=True))
            trace = {}
            with patch.object(chi660, "sleep", lambda _: None):
                ratio, _ = sample_route.lsv_center.measure(chi660.Link(peer, trace))
            assert not peer.steps and not peer.in_waiting
            center = trace["lsv_center"]
            assert center["potential_V"] == expected
            n, b = compare(h, row, ratio, center=center)
            runs += 1
            points += n
            size += b
    return runs, points, size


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


def verify_fast(exe):
    """Compare fine vertices, grouped measurements and both sides of the buffer switch."""
    from tests.desktop.test_sample_scan import scan

    forbid_serial()
    h, dual = Receiver(exe), PairedReceiver(exe)
    matches = []
    for tick in range(1, 10):
        unit = Decimal(tick) / 10000
        a = Decimal(".25")
        for j, rate in enumerate((0.57, 19.25, 199)):
            row = scan("cv")
            sign = (-1) ** (j + tick)
            leg = 12 + 60 // tick
            row["fields"].update(
                v=str(rate),
                si=str(unit * 1000),
                cl=str(j + 2),
                pn="p" if sign > 0 else "n",
                eh=str(a + unit * leg),
                el=str(a - unit * (leg + 2)),
                endE=str(a + sign * (-1) ** (j + 1) * 3 * unit),
            )
            matches.append(compare(h, row))
            if j == 1 and tick in (1, 2, 5):
                row["fields"].update(aux="on")
                matches.append(compare(dual, row))
    cases = (
        (3000.5, 2, 2),
        (3000.6, 2, 4),
        (3000.7, 2, 3),
        (3125, 2, 3),
        (3126, 2, 3),
        (5000, 1, 1),
        (5011.53, 2, 3),
        (6000, 2, 3),
        (6000.01, 2, 1),
        (6250, 3, 3),
        (6250.1, 4, 3),
        (10000, 2, 1),
        (10023.06, 10, 3),
        (12500, 5, 3),
        (12501, 8, 3),
        (15000, 5, 3),
        (15000.002, 5, 1),
        (24000, 64, 3),
        (24999, 10, 3),
        (25000, 10, 1),
    )
    for tech in ("cv", "lsv"):
        for i, (rate, step, mode) in enumerate(cases):
            row = scan(tech)
            unit = Decimal(step) / 1000
            a = Decimal(".25")
            f = row["fields"]
            f.update(si=str(step), v=str(rate), sens=f"1e-{1 + i % 12}")
            sign = (-1) ** i
            if tech == "cv":
                f.update(
                    pn="p" if sign > 0 else "n",
                    cl=str(i % 4 + 1),
                    el=str(a - 11 * unit),
                    eh=str(a + 10 * unit),
                    endE=str(a + 4 * unit),
                )
            else:
                f.update(ef=str(a + sign * 22 * unit))
            matches.append(compare(h, row, buffered=mode == 1))
            assert h.get(OBJ + 0x1B94) == mode
    # A short first leg reaches the coarse DAC range without having to
    # replay tens of thousands of points. Include both single and dual ADC.
    for host, step, rate in ((dual, ".2", 13), (h, ".8", 63), (h, "10", 23000)):
        row = scan("cv")
        row["fields"].update(
            v=str(rate), si=step, cl="1", eh=".33", el="-6.27", aux="on" if host.auxiliary else "off"
        )
        matches.append(compare(host, row))
    # 0x713E21 and 0x717765 select full/half PC history, respectively.
    # Check the original step rewrite before any ADC input. This is
    # evidence about 21.02's memory limit, not about firmware capacity.
    for host, turns in ((dual, 1600), (h, 3200)):
        host.header_only = True
        host.ratio, host.up, host.rate, host.end = 1.0, True, 20, None
        for extra in (0, 1):
            host.legs = turns + extra
            host.a, host.lo, host.hi = 0, -79 * extra, 80 - 79 * extra
            p = SimpleNamespace(
                method="CV",
                range_code=3,
                sensitivity=single(0.001),
                mv=0,
                interval=0.001,
                count=32,
                rate=20,
                width=10,
                up=True,
                step_mv=1,
            )
            host.replay(p, internal=False, partial=True)
            assert host.halted == "before raw" and host.f(0x15FC) == single(0.001 * (1 + extra))
    return len(matches), sum(x for x, _ in matches), sum(y for _, y in matches)


def verify_auxiliary(exe):
    from tests.desktop.test_sample_scan import scan
    from tests.desktop.test_sample_sweep_levels import design

    from .sample_quiet import WithQuiet
    from .sample_quiet import compare as compare_quiet

    forbid_serial()

    class Monitored(WithQuiet, PairedReceiver):
        pass

    h = PairedReceiver(exe)
    runs = points = size = 0
    for method in ("cv", "lsv"):
        for automatic in (False, True):
            rates = (0.001, 0.57, 2.1, 3.814, 3.815, 6.25, 10)
            if not automatic:
                rates += (0.9998, 1.04, 83.5, 100.04, 100.05, 194, 249.99)
            for i, rate in enumerate(rates):
                row = scan(method, automatic)
                f = row["fields"]
                f.update(
                    aux="on",
                    v=str(rate),
                    si="1" if not automatic and rate < 1 else str(1 + i % 4),
                    sens=f"1e-{i % 12 + 1}",
                )
                for sign in (-1, 1):
                    if method == "cv":
                        f.update(
                            pn="p" if sign == 1 else "n",
                            eh=".274",
                            el=".226",
                            cl=str(1 + i % 4),
                            endE=".262" if sign == 1 else ".238",
                        )
                    else:
                        f.update(ef=".274" if sign == 1 else ".226")
                    n, b = compare(h, row)
                    runs += 1
                    points += n
                    size += b
            row = design(method)
            row["fields"].update(qt="0", aux="on", auto="on" if automatic else "off", v="5")
            n, b = compare(h, row, ratio=single(1.00321))
            runs += 1
            points += n
            size += b
            row = scan(method, automatic)
            row["fields"].update(aux="on", sens="0.001")
            native, p, audit = sample_route.resolve(row)
            q = Monitored(exe)
            q.seconds = 0
            q.abort = False
            target = sample_route.setpoint(native, p["method"], 1.0)
            compare(h, row)
            for k in ("a", "lo", "hi", "up", "legs", "rate", "end", "ratio"):
                setattr(q, k, getattr(h, k))
            compare_quiet(q, h.plan, native, 0.035, target)
    for si in (".1", ".2", ".5"):
        row = scan("lsv")
        row["fields"].update(aux="on", si=si, ef=".23", v="7.25")
        n, b = compare(h, row)
        runs += 1
        points += n
        size += b
    return runs, points, size


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--wide", action="store_true")
    cases.add_argument("--fine", action="store_true")
    cases.add_argument("--fast", action="store_true")
    cases.add_argument("--auxiliary", action="store_true")
    cases.add_argument("--center", action="store_true")
    cases.add_argument("--reverse", action="store_true")
    cases.add_argument("--pause", action="store_true")
    args = parser.parse_args()
    print(
        "Native 21.02 CV/LSV/i-t pause runs, points and raw bytes"
        if args.pause
        else "Native 21.02 CV/LSV matched runs, points and raw bytes",
        (
            verify_pause
            if args.pause
            else verify_reverse
            if args.reverse
            else verify_center
            if args.center
            else verify_auxiliary
            if args.auxiliary
            else verify_fast
            if args.fast
            else verify_fine
            if args.fine
            else verify_wide
            if args.wide
            else verify
        )(args.exe),
    )

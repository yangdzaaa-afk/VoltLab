"""Compare the internal resistor route to the original with synthetic USB input.

Runs only native numerical and communication fragments in Unicorn. The second
route is a negative control for the internal/external selection. It never opens
a device and is not available in the desktop or in the acquisition helper.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from tools.verify.acquisition.ocpt_run import ECHO, FRAME, OBJ, Host, X, Y
from voltlab.acquisition import dummy
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

VIEW = 0x2800000
SOURCE = FRAME - 0x325C
DEFAULT_CHECK = (32768 * 50000).to_bytes(4, "little")


class InternalHost(Host):
    def __init__(self, exe):
        super().__init__(exe)
        self.map_pages(FRAME - 0x7000, FRAME - 0x6000)
        self.map_pages(VIEW + 0x800000, VIEW + 0x803000)
        for lo, hi in (
            (0x4F3E18, 0x4F3E80),
            (0xC28368, 0xC2838A),
            (0x4E7167, 0x4E7179),
            (0x4F126E, 0x4F12A6),
            (0x4E73EE, 0x4E7424),
            (0x6D5E70, 0x6D615E),
            (0x431800, 0x431861),
            (0x70DD70, 0x70DF30),
            (0x709D50, 0x70B270),
            (0x70E110, 0x713B60),
            (0x733830, 0x7354C0),
            (0x713C90, 0x717535),
            (0x71DCA0, 0x722160),
            (0x728020, 0x728BD0),
            (0x722160, 0x725CE0),
            (0xD91544, 0xD91548),
            (0x725CE0, 0x726A56),
            (0x729D50, 0x72AC14),
            (0x74E640, 0x74F610),
            (0x73A770, 0x746430),
            (0x74CD80, 0x74DE50),
        ):
            self.load(lo, hi)
        self.stub(0x491390, 3)  # 0x491528 RET 0x0C: display, X, Y
        self.em.hook_add(UC_HOOK_CODE, self.diff, begin=0x73B343, end=0x73B343)
        for addr in (0x7C9BE0, 0x7C9D00):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=addr, end=addr)
        for site in (0x706C87, 0x706D31, 0x706D74):
            self.em.hook_add(UC_HOOK_CODE, self.check_input, begin=site, end=site)

    def diff(self, em, *_):
        # DPA stores only the two measured currents in its output array.
        # Capture the computed difference before that local is reused.
        addr = em.reg_read(UC_X86_REG_EBP) - 0x24
        self.difference.append(struct.unpack("<f", em.mem_read(addr, 4))[0])

    def selector(self, internal):
        # The macro condition has selected one of these two assignments.
        for start, text in ((0x4F3E18, "dummyon"), (0x4F3E4C, "dummyoff")):
            ptr = self.get(start + 1)
            assert self.em.mem_read(ptr, 2 * len(text) + 2).decode("utf-16le") == text + "\0"
        self.put(FRAME - 0x1AAC, VIEW)
        self.put(FRAME - 0x6630, VIEW)
        self.put(VIEW + 0x8024FC, 1 - internal)
        entry = 0x4F3E32 if internal else 0x4F3E66
        self.run(entry, end=entry + 16)
        self.run(0x4E7167, end=0x4E7179)
        assert self.get(SOURCE + 0xFAC) == internal
        self.put(OBJ + 0xFAC, self.get(SOURCE + 0xFAC))

    def range_pair(self, sensitivity):
        # Run the sensitivity conversion, both view assignments, and both
        # independent transfers into the instrument object's stack image.
        self.put(FRAME - 0x1AAC, VIEW)
        self.put(FRAME - 0x6630, VIEW)
        self.em.mem_write(FRAME - 0x10, struct.pack("<f", sensitivity))
        self.em.mem_write(FRAME - 0xAA4, bytes(0x200))
        self.run(0x4F126E, end=0x4F12A6)
        self.run(0x4E73EE, end=0x4E7424)
        return self.get(SOURCE + 0x12FC), struct.unpack("<f", self.em.mem_read(SOURCE + 0x1608, 4))[0]

    def settings_boundary(self):
        self.selector(self.internal)
        # The complete common method entry executes the hold-field transfer.
        self.put(OBJ + 0xF68, 0)
        index, value = self.range_pair(self.plan.sensitivity)
        assert index + 1 == self.plan.range_code and value == self.plan.sensitivity
        self.put(OBJ + 0x12FC, index)
        self.put(OBJ + 0xF18, 0)  # positive anodic convention
        if (
            self.plan.method in ("CV", "LSV")
            and getattr(getattr(self.plan, "timing", None), "mode", None) == 14
        ):
            self.put(OBJ + 0xFF0, 1)
        self.floats({0x1608: value, 0x15CC: self.plan.mv / 1000})
        if self.plan.method == "STEP":
            p = self.plan
            # 0x703656 copies positions 7–12 from the second editor page.
            # Initialising 12 adjacent words is incorrect for the common entry.
            self.floats({0x15F4: p.cycles, 0x15FC: p.interval, 0x1610: 0})
            for i in range(12):
                offset = 4 * (i % 6) + (0x60 if i >= 6 else 0)
                level = p.levels[i] if i < len(p.levels) else 0
                count = p.samples[i] if i < len(p.samples) else 0
                self.floats({0x16F8 + offset: level / 1000, 0x1728 + offset: count * p.sample_ms / 1000})
        if self.plan.method in dummy.SWEEPS:
            p = self.plan
            width = p.width / 1000
            segments = 2 if p.method == "CV" else 1
            self.floats(
                {
                    0x15D8: width if p.up else -width,
                    0x15DC: width,
                    0x15E0: -width,
                    0x15E8: p.rate / 1000,
                    0x15F0: int(p.up),
                    0x15F4: segments,
                    0x15F8: segments,
                    0x15FC: 0.001,
                    0x1604: 0.001,
                }
            )
        if isinstance(self.plan, dummy.linear_steps.Scan):
            p = self.plan
            self.floats({0x15D8: p.end_mv / 1000, 0x15F4: p.segments, 0x15F8: p.segments})
            if p.method == "SCV":
                self.floats(
                    {0x15EC: p.step_mv / 1000, 0x161C: p.sample_us / 1e6, 0x1624: p.period_ms / 1000}
                )
        if self.plan.method in dummy.STEPS:
            assert self.get(0xD91544) == 256000  # original maximum point count
            p = self.plan
            width = p.width / 1000
            self.floats(
                {
                    0x15D8: width if p.up else -width,
                    0x15DC: width,
                    0x15E0: -width,
                    0x15F0: int(p.up),
                    0x15F4: p.segments,
                    0x15F8: p.segments,
                    0x15FC: p.interval,
                    0x1604: p.interval,
                    0x1614: p.hold_ms / 1000,
                }
            )
            if isinstance(p, dummy.chrono.Program):
                self.floats(
                    {
                        0x15D8: p.first_mv / 1000,
                        0x15DC: max(p.first_mv, p.second_mv) / 1000,
                        0x15E0: min(p.first_mv, p.second_mv) / 1000,
                    }
                )
        if self.plan.method in dummy.amperometric.MEASURED:
            p = self.plan
            first = p.width / 1000 if p.up else -p.width / 1000
            values = (0, first, -first, 0, -first, first) if p.method == "DDPA" else (0, first, -first)
            durations = (p.hold_ms,) * len(values)
            if isinstance(p, dummy.amperometric.Sequence):
                values = [v / 1000 for v in p.levels_mv]
                durations = p.times_ms
            self.put(OBJ + 0xFFC, 0)
            self.floats(
                {
                    0x15EC: 0,
                    0x15D8: values[2] if p.method == "TPA" else 0,
                    0x15F4: p.count,
                    **{0x16F8 + 4 * j: value for j, value in enumerate(values)},
                    **{0x1728 + 4 * j: ms / 1000 for j, ms in enumerate(durations)},
                }
            )
        if self.plan.method in dummy.pulses.PERIODS:
            p = self.plan
            self.floats(
                {
                    0x15D8: -p.mv / 1000,
                    0x15DC: p.width / 1000,
                    0x15E0: -p.width / 1000,
                    0x15EC: 0.001,
                    0x15F0: int(p.up),
                    0x15F4: 1,
                    0x15F8: 1,
                    0x15FC: 0.001,
                    0x1604: 0.001,
                    0x1614: 0.05,
                    0x1618: 0.05,
                    0x161C: 0.0167,
                    0x1624: p.period_ms / 1000,
                    0x1628: 0.005,
                    0x162C: 1000 / p.period_ms,
                }
            )
            if isinstance(p, dummy.pulse_scan.Scan):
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
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def check_input(self, em, addr, *_):
        if addr == 0x706C87:
            assert self.cursor == len(self.rx)
            self.rx += self.check
        elif addr == 0x706D31:
            self.halted = "connection"
            em.emu_stop()
        elif addr == 0x706D74:
            self.start_V = struct.unpack("<f", em.mem_read(FRAME - 0x10, 4))[0]

    def next_byte(self, em, *_):
        # Stop at the next requested byte. Never synthesize the rest of a
        # recorded measurement when replaying an interrupted run.
        if self.partial and self.payload and self.cursor == len(self.rx):
            self.halted = "end of recorded prefix"
            em.emu_stop()

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (13, 16, 19, 20, 22, 26, 69, 70, 71, 72, 82):
            return
        n = self.get(OBJ + 0x1B88)
        size = self.get(OBJ + 0x1B94)
        divider = int(self.f(0x1E3C))
        if self.plan.method == "SCV":
            # 0x1B88 is a per-leg count, whereas the receiver reads every leg.
            n *= int(self.f(0x15F4))
        if self.plan.method == "STEP":
            divider = self.get(OBJ + 0x1B78)
        if self.plan.method == "DNPV":
            divider = int.from_bytes(self.records[-1][0][54:58], "little")  # 2 echo + 4 header + 24 words
        parts = 2 if self.plan.method in ("DPV", "SWV", "DNPV") else 1
        if self.plan.method in dummy.amperometric.MEASURED:
            # In slots 69–71 the shared object word is the first open
            # phase, not the number of ADC bytes.
            assert size == int(getattr(self.plan, "open1", False))
            # An incremented TPA has a separate potential-dependent end.
            # Keep the real repeat field in the object and feed only the
            # independently predicted number of frames. Replay must consume all.
            n = self.plan.count if self.plan.method == "TPA" and self.f(0x15EC) else int(self.f(0x15F4))
            size = 5
            words = struct.unpack_from("<56H", self.records[-1][0], 6)
            offsets = {"DPA": (35, 37), "DDPA": (35, 37, 41, 43), "TPA": (37,)}[self.plan.method]
            parts = len(offsets)
            divisors = tuple(words[j] + 65536 * words[j + 1] for j in offsets)
            assert divisors == self.plan.divisors
            if self.raw is None and isinstance(self.plan, dummy.amperometric.Sequence):
                self.raw = b"".join(
                    (d * (32760 + (i % 30)) + i).to_bytes(5, "little") for i in range(n) for d in divisors
                )
            divider = divisors[0]
        if self.plan.method in ("CV", "LSV"):
            parts = getattr(self.plan, "step_mv", 1)
            assert 1 <= parts <= 20
        assert (
            2
            <= n
            <= (
                256000
                if self.plan.method
                in (
                    "CV",
                    "LSV",
                    "SCV",
                    "TAFEL",
                    "i-t",
                    *dummy.STEPS,
                    "STEP",
                    "DPV",
                    "NPV",
                    "DNPV",
                    "SWV",
                    "DPA",
                    "DDPA",
                    "TPA",
                )
                and n * {"SWV": 3, "DPA": 2, "DDPA": 4}.get(self.plan.method, 1) <= 256000
                and self.get(OBJ + 0x1348) == 256000
                and self.get(OBJ + 0x197C) == 0x3500000
                and self.get(OBJ + 0x1980) == 0x3700000
                else 4000
            )
        )
        if self.plan.method == "SWV" and size in (0, 1):
            # Rapid mode transmits two unscaled 16-bit conversions per point.
            size, divider = 2, 1
        if size == 14:
            assert self.plan.method in ("CV", "LSV", "TAFEL") and self.plan.timing.mode == 14
            size = 3
            if self.raw is None:
                self.raw = b"".join(
                    bytes([i % 12 + 1]) + (32780 + i % 10).to_bytes(2, "little") for i in range(n * parts)
                )
        else:
            assert (
                size in (4, 5)
                or size == 3
                and self.plan.method in ("SCV", "CA", "CC", "STEP", "SWV", "DPV", "NPV")
                or size == 2
                and self.plan.method == "SWV"
            ) and divider > 0
        if self.raw is None:
            self.raw = b"".join(
                (divider * (32760 + (i % 30)) + i).to_bytes(size, "little") for i in range(n * parts)
            )
        size *= parts
        assert self.cursor == len(self.rx)
        if self.partial:
            assert 0 < len(self.raw) < n * size and len(self.raw) % size == 0
        else:
            assert len(self.raw) == n * size
        self.payload = True
        self.rx += self.raw

    def replay(
        self, plan, *, raw=None, check=DEFAULT_CHECK, internal=True, zero=0.007, gain=0.993, partial=False
    ):
        self.partial, self.payload = partial, False
        self.plan, self.check, self.internal = plan, check, int(internal)
        self.start_V = None
        self.difference = []
        self.init(
            plan.interval, plan.count * plan.interval, NUMBER[plan.method], raw=raw, zero=zero, gain=gain
        )

    def verify(self, plan, **kw):
        self.replay(plan, **kw)
        coeff = dict(channel=1, span=10.0, zero=self.f(0x1820), gain=self.f(0x1828))
        connection = dummy.preflight(self.check, coeff, plan.mv)
        assert connection["passed"] == (self.halted != "connection")
        if not connection["passed"]:
            assert len(self.records) == 13
            return 0
        assert self.start_V == connection["potential_V"]
        count = len(self.raw) // plan.channel(coeff).size
        assert self.get(OBJ + 0x1340) == count and self.cursor == len(self.rx)
        if self.partial:
            assert self.halted == "end of recorded prefix"
        if plan.method in ("CV", "LSV") and plan.timing.mode == 14:
            from voltlab.acquisition.decoders.adc import range_value

            assert self.f(0x1E5C) == range_value(self.raw[-3])
        else:
            assert self.f(0x1E5C) == plan.sensitivity
        turn = getattr(plan, "turnaround", ())
        expected = [*plan.setup, (plan.request, 0), *turn]
        if not self.partial:
            expected.extend(plan.finish)
        external_adc = not self.internal and plan.method in (
            "CV",
            "LSV",
            "TAFEL",
            "IPAD",
            "SCV",
            "i-t",
            "DPV",
            "NPV",
            "SWV",
            "DNPV",
            *dummy.STEPS,
            "STEP",
            *dummy.amperometric.MEASURED,
        )
        switch = 19 if plan.method in (*dummy.amperometric.MEASURED, "DNPV", "STEP", "IPAD") else 17
        if external_adc:
            # Check the independent host transcript, including the two
            # separate 1 ms sleeps around the external switch.
            assert expected[16][0][:2] == b"\x22\0"
            expected.insert(switch, (b"\x02\0\0\0", 17))
        elif not self.internal:
            assert [k for k, _ in self.frames].count(2) == 1
            assert len(self.records) == len(expected) + 1
            assert [tx for tx, _ in self.records if tx[2:4] != b"\x02\0"] == [
                ECHO + tx for tx, _ in expected
            ]
            return plan.count
        assert sum(slot == 2 for slot, _ in self.frames) == int(external_adc)
        waits = []
        launch = (
            len(plan.setup) + 1 + int(external_adc)
            if plan.method not in ("SCV", *dummy.STEPS, "STEP", "NPV", "DPV", "SWV") and not self.partial
            else -1
        )
        stops = {launch, launch + len(turn)}
        for i, ((tx, echo), (frame, delay)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + frame, (i, tx.hex(), frame.hex())
            if delay:
                waits.append((i, delay))
            if external_adc and i in (switch, switch + 1):
                waits.append((i, 1))
            if i in stops:
                waits.extend([(i, 100), (i, 100)])
        assert self.waits == waits, (self.waits, waits)
        assert self.tx == b"".join(
            row[0] + (bytes((27, 27)) if i in stops else b"") for i, row in enumerate(self.records, 1)
        )
        spec = plan.channel(coeff)
        decode = dummy.Decoder(spec)
        axis = dummy.coordinates(plan, spec)
        for i, (x, y) in enumerate(zip(self.series(X, count), self.series(Y, count), strict=True)):
            p = decode(self.raw[i * spec.size : (i + 1) * spec.size], i)
            time = next(axis)
            assert time == x, (i, x, time)
            if plan.method in dummy.amperometric.MEASURED:
                parts = len(spec.widths)
                for j, val in enumerate(p.values[-parts:]):
                    offset = self.get(OBJ + 0x1348) * j // parts if self.partial else count * j
                    actual = self.series(Y + (offset + i) * 4, 1)[0]
                    assert val == actual, (i, j, val, actual)
                if plan.method == "DPA":
                    assert p.values[0] == self.difference[i]
                continue
            assert p.value == y, (i, x, time, y, p.value)
            if plan.method == "SWV":
                for j in (1, 2):
                    offset = self.get(OBJ + 0x1348) * j // 3 if self.partial else count * j
                    actual = self.series(Y + (offset + i) * 4, 1)[0]
                    assert actual == p.values[j], (i, j, actual, p.values[j])
        if p.charge is not None:
            assert decode.charge == self.f(0x1814), (decode.charge, self.f(0x1814))
        return count


def verify(exe):
    host = InternalHost(exe)
    for i in range(12):
        expected = single(10 ** (-i - 1))
        assert host.range_pair(expected) == (i, expected)
    count = total = 0
    for mv in dummy.LEVELS:
        for dt in (0.02, 0.05, 0.1, 0.125, 0.2, 0.25, 0.5):
            for n in (2, 3, 10, 35, 60, 100, 300, 600):
                if n * dt <= 30:
                    plan = dummy.amperometry(mv, dt, n)
                    total += host.verify(plan)
                    count += 1
            host.verify(dummy.amperometry(mv, dt, 10), internal=False)
        for v in (-0.125, -0.10001, -0.09999, 0, 0.09999, 0.10001, 0.125):
            raw = int((32768 - (v + mv / 1000) * 32768 / 10) * 50000).to_bytes(4, "little")
            host.verify(dummy.amperometry(mv, 0.1, 5), check=raw, zero=0, gain=1)
    for method in dummy.SWEEPS:
        for width in dummy.SPANS:
            for rate in [20] if method == "SCV" else dummy.RATES:
                for up in (True, False):
                    plan = dummy.sweep_check(method, width, rate, up)
                    total += host.verify(plan)
                    count += 1
                    host.verify(plan, internal=False)
    for method in dummy.STEPS:
        for width in dummy.STEP_MV[method]:
            for hold in dummy.HOLD_MS:
                for segments in (1, 2):
                    for up in (False, True):
                        plan = dummy.step_check(method, width, hold, segments, up)
                        total += host.verify(plan)
                        count += 1
                        host.verify(plan, internal=False)
                        raw = (32767 * plan.timing.low + 1).to_bytes(4, "little") * 12
                        assert host.verify(plan, raw=raw, partial=True) == 12
    current = dummy.amperometric
    for method in current.MEASURED:
        for width in current.WIDTHS:
            for ms in current.HOLD_MS:
                for cycles in current.REPEATS:
                    for up in (False, True):
                        plan = current.cycle_check(method, width, ms, cycles, up)
                        total += host.verify(plan)
                        count += 1
                        host.verify(plan, internal=False)
                        cut = host.raw[: 3 * 5 * len(plan.divisors)]
                        assert host.verify(plan, raw=cut, partial=True) == 3
    for method, periods in dummy.pulses.PERIODS.items():
        for width in dummy.pulses.LIMITS:
            for period in periods:
                for up in (False, True):
                    plan = dummy.pulses.pulse_check(method, width, period, up)
                    total += host.verify(plan)
                    count += 1
                    host.verify(plan, internal=False)
                    cut = host.raw[: 4 * plan.channel(dict(zero=0, gain=1)).size]
                    assert host.verify(plan, raw=cut, partial=True) == 4
    for method in (*dummy.SWEEPS, "i-t"):
        plan = (
            dummy.sweep_check(method, 20, 20, True) if method != "i-t" else dummy.amperometry(0, 0.2, 15)
        )
        spec = plan.channel(dict(zero=0.007, gain=0.993))
        raw = (32768 * int(spec.divider)).to_bytes(spec.size, "little") * 4
        assert host.verify(plan, raw=raw, partial=True) == 4
    return count, total


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("内置电阻方法核查 %d 组、%d 点，未连接仪器。" % verify(parser.parse_args().exe))

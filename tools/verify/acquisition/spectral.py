"""Compare finite 99-mode FFT checks to 21.02 without starting the vendor GUI."""

import argparse
import struct
from pathlib import Path

import numpy as np
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from tools.verify.acquisition.dummy import DEFAULT_CHECK, ECHO, OBJ, InternalHost, X, Y
from tools.verify.acquisition.fft_adc import vector
from voltlab.acquisition import dummy
from voltlab.acquisition.checks import quiet
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.adc import single

SITES = (0x75F242, 0x75F6E7)


class SpectralHost(InternalHost):
    def check_transactions(self, expected, route, tables=None, *, pause=None):
        """Compare the native wire, including the WE1 route and both 1 ms waits."""
        tables = tables or {}
        if hasattr(self, "reference_bias"):
            expected = self.reference_bias(expected)
        if route is not None:
            expected.insert(route, (b"\x02\x00\x00\x00", 17))
        assert all(echo == ECHO for _, echo in self.records)
        assert [tx for tx, _ in self.records] == [ECHO + packet for packet, _ in expected]
        assert self.tx == b"".join(ECHO + cmd + tables.get(cmd, b"") for cmd, _ in expected)
        waits = []
        for i, (packet, ms) in enumerate(expected, 1):
            if packet == quiet.CURRENT and ms:
                waits.append((i - 1, ms))
            elif ms:
                parts = {}
                if packet[0] == 11 and ms in (12, 112, 1012):
                    parts = {12: (2, 10), 112: (2, 10, 100), 1012: (2, 10, 1000)}
                if packet[0] == 117:
                    parts = {110 + t: (100, t, 10) for t in (5, 30, 300, 3000, 30000)}
                elif packet[0] == 123:
                    parts = {105: (5, 100), 1005: (5, 1000)}
                waits.extend((i, t) for t in parts.get(ms, (ms,)))
            if pause and i == pause[0]:
                waits.append(pause)
            if route is not None and i in (route, route + 1):
                waits.append((i, 1))
        assert waits == self.waits, (waits, self.waits)

    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x75B510, 0x7643C0),
            (0x7C6400, 0x7C8200),
            (0x7323C0, 0x733830),
            (0x791E90, 0x792080),
            (0x7C9370, 0x7C9770),
            (0x51C1F0, 0x51C27F),
            (0x588BE0, 0x588C1F),
        ):
            self.load(lo, hi)
        self.map_pages(0x3100000, 0x3150000)
        for x, data in (
            (0xBA4004, "dd442404d9fac3"),
            (0xBA3EC0, "dd442404d9fec3"),
            (0xBA55E0, "dd442404d9ffc3"),
            (0xBA55C0, "dd442404dd44240cd9f3c3"),
        ):
            self.map_pages(x, x + 16)
            self.em.mem_write(x, bytes.fromhex(data))
        for site in SITES:
            self.em.hook_add(UC_HOOK_CODE, self.output, begin=site, end=site)

    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        for offset, val in (
            (0xFF0, 0),
            (0xFF4, 0),
            (0x13D0, 0 if p.automatic else p.range_code),
            (0x1368, 1),  # Route the voltage gain to the second input.
            (0x198C, 0x3100000),
            (0x1990, 0x3120000),
        ):
            self.put(OBJ + offset, val)
        self.floats(
            {
                0x15D8: (p.target_mv if p.target_mv is not None else -p.mv) / 1000,
                0x15DC: 0.02,
                0x15E0: -0.02,
                0x15EC: p.step_mv / 1000,
                0x1604: 1.0,
                0x1620: p.count,
                0x1628: p.amplitude_mv / 1000,
                0x162C: p.frequency,
            }
        )
        self.em.mem_write(0xE177AC, struct.pack("<f", self.voltage["zero"]))
        self.em.mem_write(0xD9161C, struct.pack("<f", self.voltage["gain"]))

    def run(self, entry, *args, **kw):
        if entry == 0x702570:
            kw["limit"] = 120_000_000
        return super().run(entry, *args, **kw)

    def output(self, em, addr, *_):
        i = len(self.original)
        if addr == SITES[1]:
            if self.partial and i == len(self.frames_in):
                self.halted = "prefix"
                em.emu_stop()
            return
        bp = em.reg_read(UC_X86_REG_EBP)
        self.original.append(
            tuple(struct.unpack("<f", em.mem_read(bp - off, 4))[0] for off in (0xC4, 0x64, 0x8C))
        )
        # Simulated USB completion times. The timed target is 1 s. Avoid
        # discarding windows just because emulator calls have no wire latency.
        self.ticks = self.get(OBJ + 0x1F3C) + (i + 1) * 1000 - 1

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 99:
            return
        i = len(self.original)
        assert self.get(OBJ + 0x1B88) == sp.N and self.cursor == len(self.rx)
        if not self.get(OBJ + 0x1B94):
            assert self.get(OBJ + 0x1B9C) == 2
            if self.simulate:
                self.frames_in.append(self.synthesize(i))
            self.rx += self.frames_in[i][:8]
        else:
            assert self.get(OBJ + 0x1B9C) == 63
            assert self.get(OBJ + 0x136C) > 0
            bp = self.get(em.reg_read(UC_X86_REG_EBP))
            dt, amp = [struct.unpack("<f", em.mem_read(bp - off, 4))[0] for off in (0x94, 0xC0)]
            f, t, d, s, a = self.spec.window().settings[0]
            assert (self.f(0x162C), dt, self.get(OBJ + 0x1B9C), self.f(0x1E5C), amp) == (f, t, d, s, a)
            assert (self.f(0x18A0), self.f(0x18A4)) == (10.0, 10.0)
            self.rx += self.frames_in[i][8:]

    def synthesize(self, i):
        center = self.get(OBJ + 0x136C)
        p = 2 * np.pi * center * np.arange(sp.N) / sp.N
        amplitude = self.plan.amplitude_mv / 1000
        u = amplitude * np.sin(p)
        cur = -amplitude / (1000 + i * 3) * np.sin(p - 0.1 - 0.01 * i)
        raw = struct.pack("<HHI", 32960, 32576, 32768 * sp.N)
        raw += vector(
            (32768 + (cur / self.f(0x1E5C) * self.f(0x1828) + self.f(0x1820)) * 32768 / 10) * 63
        )
        raw += vector((32768 + (u * sp.VOLTAGE_GAIN * self.f(0x182C) + self.f(0x1824)) * 32768 / 10) * 63)
        return raw

    def verify(
        self,
        plan,
        *,
        frames=None,
        ratio=1.0,
        current=None,
        voltage=None,
        check=DEFAULT_CHECK,
        internal=True,
    ):
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        current = current or dict(zero=single(0.007), gain=single(0.993))
        self.voltage = voltage or dict(zero=single(0.008), gain=single(0.994))
        self.spec = (
            plan.channel(current, self.voltage, external=True)
            if type(plan) is sp.Check and not internal
            else plan.channel(current, self.voltage)
        )
        self.simulate = frames is None
        self.frames_in = [] if self.simulate else list(frames)
        self.original = []
        n = plan.count if self.simulate else len(frames)
        assert 0 < n <= plan.count
        self.replay(
            plan,
            check=check,
            internal=internal,
            zero=current["zero"],
            gain=current["gain"],
            partial=n < plan.count,
        )
        assert self.cursor == len(self.rx)
        assert (
            self.start_V
            == dummy.preflight(check, dict(channel=1, span=10.0, **current), plan.mv)["potential_V"]
        )
        assert self.get(OBJ + 0x1340) == n == len(self.original) == len(self.frames_in)
        expected = [
            *plan.setup(ratio),
            *(cmd for i, x in enumerate(plan.positions()) if i < n for cmd in plan.steps(i, x, ratio)),
        ]
        if not self.partial:
            expected.extend(plan.finish())
        self.check_transactions(expected, None if internal else 19)
        if plan.method == "IMPE":
            assert tuple(plan.positions())[:n] == self.series(X, n)
        else:
            assert self.series(X, n) == tuple(range(1, n + 1))
        for i, raw in enumerate(self.frames_in):
            pkt, _ = self.spec.sample(raw, i + 1)
            assert (*pkt.values, pkt.auxiliary[14]) == self.original[i], (i, pkt.values, self.original[i])
            offset = self.get(OBJ + 0x1348) // 2 if self.partial else n
            assert self.series(Y + 4 * i, 1)[0] == pkt.values[0]
            assert self.series(Y + 4 * (i + offset), 1)[0] == pkt.values[1]
        return n


class _GridTrial(sp.Check):
    """Check the native endpoint rule independently of the external load limits."""

    def channel(self, current, voltage):
        # Same independent decoder for each window, up to our 11-window test bound.
        assert self.method == "IMPE" and 2 <= self.count <= 11
        return sp.Check(self.method, self.frequency, 11, 2, self.up).channel(current, voltage)


def verify_clocks(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    host = SpectralHost(exe)
    cases = points = 0
    # Both sides of the DDS word split, guard boundaries, 0.001 rounding
    # and timer minima that differ from calculations on the requested Hz.
    for f in (1001, 2007, 2361, 3051, 3052, 4321, 6577, 8192, 9999):
        for method in ("IMPE", "IMPT"):
            amplitude = 2 if (f % 2 == 1) == (method == "IMPE") else 5
            p = sp.Check(method, f, 5, 5 if method == "IMPE" else 0, True, amplitude_mv=amplitude)
            check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
            points += host.verify(
                p, internal=False, check=check, current=dict(zero=0.0, gain=1.0), ratio=single(1.005)
            )
            cases += 1
    return cases, points


class RangeHost(SpectralHost):
    """Feed known ranges without involving the configured WE1 dummy cell."""

    def synthesize(self, i):
        # ADC amplitudes below the protected pilot thresholds on every range.
        center = self.get(OBJ + 0x136C)
        phase = 2 * np.pi * center * np.arange(sp.N) / sp.N
        # Inject a small independent second-channel signal on every gain.
        v = 0.002 * self.plan.ac.gain * np.sin(phase)
        cur = -0.02 * np.sin(phase - 0.01 * i)
        return (
            struct.pack("<HHI", 32834, 32702, 32768 * sp.N)
            + vector((32768 + cur * 32768 / 10) * 63)
            + vector((32768 + v * 32768 / 10) * 63)
        )


class RangeTransitionHost(RangeHost):
    """Trigger a native downshift in memory, never on the passive WE1 path."""

    next_code = None

    def observe(self, em, addr, *args):
        from dataclasses import replace

        if addr == 0x7CC592 and self.frames[-1][0] == 99 and self.next_code is None:
            InternalHost.observe(self, em, addr, *args)
            assert not self.get(OBJ + 0x1B94) and self.cursor == len(self.rx)
            assert self.f(0x1E5C) == sp.imp_range.sensitivity(4)
            delta = 7373  # about 225 µA peak at 100 µA/V, above the WE1 guard
            raw = struct.pack("<HHI", 32768 + delta, 32768 - delta, 32768 * sp.N)
            span = delta * 10 / 32768
            self.next_code = sp.pilot_code(4, span, -span)
            assert self.next_code == 3
            self.spec = replace(self.spec, code=self.next_code)
            self.rx += raw
            return
        super().observe(em, addr, *args)

    def check_transactions(self, expected, route, tables=None):
        from dataclasses import replace

        p = self.plan
        assert p.automatic and self.next_code == 3
        next_plan = replace(p, range_code=self.next_code)
        switched = list(p.setup(1.0))
        switched.extend(p.pilot_steps(p.mv / 1000, 1.0, 4))
        for i, x in enumerate(p.positions()):
            switched.extend(next_plan.steps(i, x, 1.0))
        switched.extend(p.finish())
        super().check_transactions(switched, route)


def verify_transition(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    points = 0
    for method in ("IMPE", "IMPT"):
        p = sp.Check(method, 2361, 5, 5 if method == "IMPE" else 0, True, amplitude_mv=2, automatic=True)
        check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        channel = dict(zero=0.0, gain=1.0)
        points += RangeTransitionHost(exe).verify(
            p, internal=False, check=check, current=channel, voltage=channel, ratio=1.0
        )
    return points


def verify_amplitudes(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    host = RangeHost(exe)
    points = 0
    for i, mv in enumerate((1, 1.125, 10.6, 10.61, 99.9, 100, 106.05, 106.1, 1500)):
        method = "IMPE" if i % 2 else "IMPT"
        p = sp.Check(
            method,
            2361,
            5,
            5 if method == "IMPE" else 0,
            True,
            amplitude_mv=mv,
            range_code=5 if mv == 1 else 4,
        )
        check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        channel = dict(zero=0.0, gain=1.0)
        points += host.verify(p, internal=False, check=check, current=channel, voltage=channel, ratio=1.0)
    return points


def verify_ranges(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    host = RangeHost(exe)
    cases = points = 0
    for k in (0, 3, 4, 5, 6):
        for method in ("IMPE", "IMPT"):
            p = sp.Check(
                method,
                2361 if method == "IMPE" else 8192,
                5,
                5 if method == "IMPE" else 0,
                True,
                amplitude_mv=2,
                range_code=k or 4,
                automatic=k == 0,
            )
            check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
            channel = dict(zero=0.0, gain=1.0)
            points += host.verify(
                p, internal=False, check=check, current=channel, voltage=channel, ratio=1.0
            )
            cases += 1
    return cases, points


def verify_steps(exe):
    from voltlab.data.impedance_program import biases, legacy_biases

    host = SpectralHost(exe)
    points = cases = 0
    for inc in (2, 3, 4, 5, 6, 7, 8, 9, 11, 17, 20, 3.34, 4.01, 6.69, 10.04):
        for up in (True, False):
            a = -0.01 if up else 0.01
            expected = legacy_biases(a, -a, inc / 1000)
            ideal = biases(a, -a, inc / 1000)
            assert len(ideal) == 1 + int(20 / inc)
            plan = _GridTrial("IMPE", 2000, len(expected), inc, up)
            n = host.verify(plan)
            assert tuple(expected) == host.series(X, n)
            points += n
            cases += 1
    return cases, points


def verify(exe):
    host = SpectralHost(exe)
    n = cases = 0
    for f in sp.CLOCKS:
        plans = [
            sp.resolve(dict(method="IMPE", frequency=f, step_mv=d, up=up))
            for d in sp.STEPS
            for up in (True, False)
        ]
        plans += [sp.resolve(dict(method="IMPT", frequency=f, windows=k)) for k in sp.REPEATS]
        for p in plans:
            n += host.verify(p, ratio=single(1.00016))
            cases += 1
            prefix = host.frames_in[:2]
            assert host.verify(p, frames=prefix, ratio=1.0) == 2
            if f == 2000:
                host.verify(p, frames=prefix, internal=False)
    return cases, n


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--clocks", action="store_true")
    parser.add_argument("--ranges", action="store_true")
    parser.add_argument("--amplitudes", action="store_true")
    args = parser.parse_args()
    path = args.exe
    if args.amplitudes:
        print("原厂定频幅值与增益离线核对 %d 点，未连接仪器。" % verify_amplitudes(path))
        raise SystemExit(0)
    if args.ranges:
        print("原厂定频自动档过载回退离线核对 %d 点，未连接仪器。" % verify_transition(path))
        print("外接定频阻抗档位核查 %d 组、%d 点，未连接仪器。" % verify_ranges(path))
        raise SystemExit(0)
    if args.clocks:
        print("外接定频阻抗时钟核查 %d 组、%d 点，未连接仪器。" % verify_clocks(path))
        raise SystemExit(0)
    print("定频阻抗核查 %d 组、%d 点，未连接仪器。" % verify(path))
    print("定步长和端点容差核查 %d 组、%d 点。" % verify_steps(path))

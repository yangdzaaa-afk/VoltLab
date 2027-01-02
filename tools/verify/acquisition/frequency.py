"""Replay the fixed-range IMP entry, three decades and their crossovers."""

import argparse
import struct
from dataclasses import replace
from pathlib import Path

import numpy as np
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ESP

from tools.verify.acquisition.dummy import DEFAULT_CHECK, OBJ, InternalHost, X, Y
from tools.verify.acquisition.fft_adc import vector
from tools.verify.acquisition.spectral import SpectralHost
from voltlab.acquisition import dummy
from voltlab.acquisition.checks import frequency as fr
from voltlab.acquisition.checks import lockin
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.fft_adc import target


class SweepHost(SpectralHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x792080, 0x7A2430)
        self.load(0x7B2600, 0x7B2D9A)
        self.load(0x4318F0, 0x431989)
        self.em.hook_add(UC_HOOK_CODE, self.control, begin=0x431670, end=0x431670)
        self.em.hook_add(UC_HOOK_CODE, self.charge, begin=0x7C9E40, end=0x7C9E40)
        self.stub(0x7C80E0, 4, self.plot)
        # Only the logarithmic sweep's standard runtime pow() and MFC drawing
        # calls are replaced. Timing search, synthesizer and FFT run natively.
        self.map_pages(0xBA4730, 0xBA4740)
        self.em.mem_write(0xBA4730, bytes.fromhex("dd442404c3"))
        self.em.hook_add(UC_HOOK_CODE, self.power, begin=0xBA4730, end=0xBA4730)
        for site in (0x796BF8, 0x7985B8, 0x799C5C, 0x79AF0A, 0x79C1E9, 0x79D4BD):
            self.em.hook_add(UC_HOOK_CODE, self.prefix, begin=site, end=site)

    def run(self, entry, *args, **kw):
        if entry == 0x702570:
            kw["limit"] = 620_000_000
        return InternalHost.run(self, entry, *args, **kw)

    def power(self, em, *_):
        stack = em.reg_read(UC_X86_REG_ESP)
        x, y = struct.unpack("<dd", em.mem_read(stack + 4, 16))
        assert x == 10 and 0 <= y <= 1
        em.mem_write(stack + 4, struct.pack("<d", x**y))

    def plot(self, em, *_):
        stack = em.reg_read(UC_X86_REG_ESP)
        self.original.append(struct.unpack("<fff", em.mem_read(stack + 8, 12)))

    def prefix(self, em, addr, *_):
        if self.partial and len(self.original) == len(self.frames_in):
            if addr == 0x799C5C and self.plan.low >= 100:
                # End after the last replayed pair, using the native tail at 799C6C.
                # This tests the epilogue, not the Windows escape-key handler.
                self.put(em.reg_read(UC_X86_REG_EBP) - 0x68, 0)
                return
            self.halted = "prefix"
            em.emu_stop()

    def settings_boundary(self):
        p = self.plan
        # The common editor transfers one scalar. The IMP branch then reads
        # eleven independent selectors, including the first active band.
        if p.banded:
            self.plan = replace(p, range_code=4)
        try:
            InternalHost.settings_boundary(self)
        finally:
            self.plan = p
        densities = (p.density,) * 11 if isinstance(p.density, int) else p.density
        for k, value in (
            (0xFF0, 0),
            (0xFF4, 0),
            (0x135C, p.line_hz),
            (0x1368, 1),
            *((0x1370 + 4 * i, n) for i, n in enumerate(densities) if i < 7 or p.low < 10.0 ** (6 - i)),
            # Manual IMP selectors are one-based and independent by decade.
            *((0x13CC + 4 * i, code + 1) for i, code in enumerate(fr.expand(p.range_code, 11))),
            (0x1994, 0x3140000),
            (0x198C, 0x3100000),
            (0x1990, 0x3120000),
        ):
            self.put(OBJ + k, value)
        # Seed the editor values, never the encoded accumulations. The
        # 21.02 receiver computes its own divisors, gates and cycle counts.
        hi, lo, sub, *lower = p.averaging
        high = hi if isinstance(hi, tuple) else (hi,) * 3
        middle = lo if isinstance(lo, tuple) else (lo,) * 3
        self.floats(
            {
                0x1644: p.low,
                0x1648: p.high,
                0x1628: p.amplitude_mv / 1000,
                0x162C: p.high,
                **{0x1654 + 4 * i: v for i, v in enumerate((*high, *middle))},
                0x166C: sub,
                **{0x1670 + i * 4: cycles for i, cycles in enumerate(lower)},
            }
        )
        self.em.mem_write(
            0xE177A8,
            struct.pack("<3f", self.spec.narrow_i_zero, self.spec.second_zero, self.spec.narrow_v_zero),
        )
        self.em.mem_write(
            0xD91618,
            struct.pack("<3f", self.spec.narrow_i_gain, self.spec.second_gain, self.spec.narrow_v_gain),
        )

    def control(self, em, *_):
        if self.cursor < len(self.rx):
            return
        slot = self.frames[-1][0]
        if slot == 67:
            identifier = lockin.excitation(self.plan.amplitude_mv).identifier
            assert self.get(OBJ + 0x1AA8) == identifier
            self.rx += struct.pack("<H", identifier if self.cached else 65535)
        elif slot == 23:
            self.rx += b"\x00"
        else:
            raise ValueError(f"Unexpected control response after {slot}")

    def charge(self, em, *_):
        if self.cursor < len(self.rx):
            return
        assert self.cursor == len(self.rx) and self.frames[-1][0] == 53
        i = len(self.original)
        tone = self.plan.tones[i]
        n = self.get(OBJ + 0x1B88)
        size = self.get(OBJ + 0x1B8C)
        div = struct.unpack("<f", em.mem_read(em.reg_read(UC_X86_REG_EBP) + 16, 4))[0]
        assert (n, size, div) == (tone.n, tone.n // 4, tone.divider)
        assert (self.f(0x162C), self.f(0x1E5C)) == (
            tone.frequency,
            fr.imp_range.manual_sensitivity(self.plan.code_for(tone)),
        )
        if self.simulate:
            centers = (-124, 21, 150, -19, 1510, 53, -1542, -7)
            self.frames_in.append(
                b"".join(
                    (int((32768 + x) * div * tone.cycles * size) + j * 127 + i).to_bytes(6, "little")
                    for j, x in enumerate(centers)
                )
                + bytes((129, 127))
            )
        self.rx += self.frames_in[i]

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (99, 100):
            return
        i = len(self.original)
        n = self.get(OBJ + 0x1B88)
        assert (n, self.get(OBJ + 0x1B94), self.cursor) == (self.plan.tones[i].n, 1, len(self.rx))
        f, dt, div, sens, amp = self.spec.window(i + 1).settings[0]
        bp = self.get(em.reg_read(UC_X86_REG_EBP))
        gain = struct.unpack("<f", em.mem_read(bp - 0xC4, 4))[0]
        assert (self.f(0x162C), self.f(0x15FC), self.get(OBJ + 0x1B9C), self.f(0x1E5C), gain) == (
            f,
            dt,
            div,
            sens,
            amp,
        )
        center = self.get(OBJ + 0x136C)
        assert center == target("IMP", n, f, dt)[0]
        span, z1, g1, z2, g2 = self.spec.calibration(i + 1)
        assert (self.f(0x18A0), self.f(0x18A4)) == (span, span)
        assert (self.f(0x1820), self.f(0x1828), self.f(0x1824), self.f(0x182C)) == (z1, g1, z2, g2)
        if self.simulate:
            angle = 2 * np.pi * center * np.arange(n) / n
            amplitude = self.plan.amplitude_mv / 1000
            u = amplitude * np.sin(angle)
            cur = -amplitude / (1000 + 2 * i) * np.sin(angle - 0.012 + 0.003 * i)
            raw = vector((32768 + (cur / sens * self.f(0x1828) + self.f(0x1820)) * 32768 / span) * div)
            raw += vector((32768 + (u * amp * self.f(0x182C) + self.f(0x1824)) * 32768 / span) * div)
            if self.frames[-1][0] == 100:
                raw = np.frombuffer(raw, np.uint8).reshape(2, n, 3).transpose(1, 0, 2).copy().tobytes()
            self.frames_in.append(raw)
        self.rx += self.frames_in[i]

    def verify(
        self,
        plan,
        *,
        frames=None,
        ratio=1.0,
        current=None,
        voltage=None,
        narrow_i=None,
        narrow_v=None,
        check=DEFAULT_CHECK,
        internal=True,
        cached=True,
        dac_factors=(1.0, 1.0, 1.0, 1.0),
    ):
        self.cached = cached
        self.em.mem_write(0xD915F0, struct.pack("<4f", *dac_factors))
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        current = current or dict(zero=single(0.007), gain=single(0.993))
        voltage = voltage or dict(zero=single(0.008), gain=single(0.994))
        narrow_i = narrow_i or dict(zero=single(0.003), gain=single(0.998))
        narrow_v = narrow_v or dict(zero=single(0.0032), gain=single(0.999))
        self.spec = plan.channel(
            current,
            voltage,
            narrow_i,
            narrow_v,
            external=not internal and fr.fft_clock.supports_sweep(plan.low, plan.high, plan.density),
        )
        self.simulate = frames is None
        self.frames_in = [] if self.simulate else list(frames)
        self.original = []
        n = plan.count if self.simulate else len(frames)
        assert 0 < n <= plan.count
        self.replay(plan, check=check, internal=internal, partial=n < plan.count, **current)
        assert self.cursor == len(self.rx)
        assert self.get(OBJ + 0x1340) == n == len(self.original) == len(self.frames_in)
        assert (
            self.start_V
            == dummy.preflight(check, dict(channel=1, span=10.0, **current), plan.mv)["potential_V"]
        )
        expected = [
            *plan.setup(ratio),
            *(cmd for i, x in enumerate(plan.positions()) if i < n for cmd in plan.steps(i, x, ratio)),
        ]
        if not self.partial or (plan.low >= 100 and plan.tones[n - 1].interleaved):
            expected.extend(plan.finish(n))
        tables = {}
        if plan.low < 100 and not cached:
            j = next(j for j, (cmd, _) in enumerate(expected) if cmd == lockin.WAVE_QUERY) + 1
            band = lockin.excitation(plan.amplitude_mv).band
            factor = single(dac_factors[band - 2]) if band != 1 else None
            tables = dict(lockin.waveform(plan.amplitude_mv, factor).tables)
            expected[j:j] = [(header, 0) for header in tables]
        route = 21 if plan.low >= 100 else 24 + len(tables)
        self.check_transactions(expected, None if internal else route, tables)
        assert self.series(X, n) == tuple(plan.positions())[:n]
        for i, (raw, ref) in enumerate(zip(self.frames_in, self.original, strict=True)):
            pkt, _ = self.spec.sample(raw, i + 1)
            assert ref == (pkt.auxiliary[0], *pkt.values), (i, ref, pkt.values)
            assert self.series(Y + 4 * i, 1)[0] == pkt.values[0]
            if not self.partial:
                assert self.series(Y + 4 * (n + i), 1)[0] == pkt.values[1]
        return n


def verify_dc(exe):
    """External relay, calibrated nonzero DC, fractional steps and native endpoint decisions."""
    from voltlab.acquisition.checks.spectral import Check

    plans = (
        fr.Sweep(100, 1000, 5, mv=6),
        fr.Sweep(1, 1000, 5, mv=-6.234567),
        Check("IMPE", 2000, 5, 3, False, start_mv=8, target_mv=-4, amplitude_mv=2),
        Check("IMPE", 2000, 21, 1, True, start_mv=-10, target_mv=10, amplitude_mv=2),
        Check("IMPE", 2000, 7, 1.75, True, start_mv=-6.345, target_mv=5, amplitude_mv=2),
        # Protocol windows only. Elapsed time decisions use a separate timed replay.
        Check("IMPT", 2000, 5, 0, True, amplitude_mv=2, start_mv=6),
    )
    total = 0
    for p in plans:
        host = (SweepHost if p.method == "IMP" else SpectralHost)(exe)
        check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        total += host.verify(
            p, internal=False, check=check, current=dict(zero=0.0, gain=1.0), ratio=single(1.005)
        )
    return len(plans), total


class NativeMidHost(SweepHost):
    """Decode the full native band while supplying the requested interior floor."""

    def settings_boundary(self):
        super().settings_boundary()
        self.floats({0x1644: self.requested_low})

    def verify_mid(self, plan, **kwargs):
        from dataclasses import replace

        self.requested_low = plan.low
        full = replace(plan, low=100)
        assert plan.tones == full.tones[: plan.count]
        assert plan.finish() == full.finish(plan.count)
        n = self.verify(full, internal=False, **kwargs)
        if "frames" in kwargs:
            assert n <= plan.count
            return n
        assert n == full.count
        # Exercise the 21.02 epilogue at the VoltLab boundary with the same raw input.
        assert self.verify(full, frames=self.frames_in[: plan.count], internal=False) == plan.count
        return n


def verify_mid(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    host = NativeMidHost(exe)
    bands = ((250, 850, 7), (200, 700, 7), (350, 850, 10), (100, 310, 13), (100, 230, 100))
    points = native = 0
    for band in bands:
        p = fr.Sweep(*band, amplitude_mv=2)
        native += host.verify_mid(p)
        points += p.count
    assert native > points
    return len(bands), native, points


def verify_split(exe):
    from tools.verify.acquisition.daily_native import forbid_serial

    forbid_serial()
    host = SweepHost(exe)
    points = 0
    bands = (
        (1680, 7350, 7),
        (3100, 4270, 25),
        (4200, 9800, 15),
        (11010, 23120, 11),
        (68000, 73000, 100),
        (36500, 48000, 25),
    )
    for band in bands:
        p = fr.Sweep(*band, amplitude_mv=2)
        points += host.verify(p, internal=False)
    return len(bands), points


def verify(exe):
    host = SweepHost(exe)
    points = 0
    for band in fr.BANDS:
        p = fr.Sweep(*band)
        points += host.verify(p, ratio=single(1.00016))
        prefix = host.frames_in[:2]
        assert host.verify(p, frames=prefix) == 2
        assert host.verify(p, frames=prefix, internal=False) == 2
    # Force a cache miss for both sine tables in addition to cached plans.
    assert host.verify(fr.Sweep(10, 100, 5), cached=False, ratio=single(1.00016)) == 6
    return len(fr.BANDS), points


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--dc", action="store_true", help="仅核对非零电位和 IMPE 电位网格")
    parser.add_argument("--split", action="store_true", help="仅核对外接单频段的可变扫频")
    parser.add_argument("--mid", action="store_true", help="核对交织 FFT 原厂完整范围与主机截止")
    args = parser.parse_args()
    if args.mid:
        print("交织 FFT %d 组，原厂 %d 点，应用下限后 %d 点，未连接仪器。" % verify_mid(args.exe))
    elif args.split:
        print("分路 FFT 自定义频率格 %d 组、%d 点，未连接仪器。" % verify_split(args.exe))
    elif args.dc:
        print("外接阻抗直流电位核查 %d 组、%d 点，未连接仪器。" % verify_dc(args.exe))
    else:
        print("扫频核查 %d 组、%d 点，未连接仪器。" % verify(args.exe))

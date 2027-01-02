"""Replay 660E ACV and SHACV signal generation, clocking, reads and exit offline."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from tools.verify.acquisition.dummy import ECHO, OBJ, InternalHost, X, Y
from voltlab.acquisition import dummy
from voltlab.acquisition.checks import alternating as ac
from voltlab.acquisition.decoders.adc import single

from .daily_native import forbid_serial


class AlternatingHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x431870, 0x431970),
            (0x588BE0, 0x588C1F),
            (0x51C1F0, 0x51C27F),
            (0x72C3C0, 0x72DDB0),
            (0x763E50, 0x7643C0),
            (0x7C6900, 0x7C8200),
        ):
            self.load(lo, hi)
        # Standard CRT sin and sqrt using x87. Keep angle generation, scaling,
        # rounding, framing, filter and all signal math in the original host.
        for x, data in ((0xBA3EC0, "dd442404d9fec3"), (0xBA4004, "dd442404d9fac3")):
            self.map_pages(x, x + 8)
            self.em.mem_write(x, bytes.fromhex(data))
        self.em.hook_add(UC_HOOK_CODE, self.control, begin=0x431670, end=0x431670)

    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        self.put(OBJ + 0xFF0, 0)
        self.put(OBJ + 0xFF4, 0)
        self.floats(
            {
                0x15D8: p.end_mv / 1000,
                0x15DC: max(p.mv, p.end_mv) / 1000,
                0x15E0: min(p.mv, p.end_mv) / 1000,
                0x15EC: p.step_mv / 1000,
                0x15F0: int(p.up),
                0x15F4: 1,
                0x15F8: 1,
                0x15FC: p.step_mv / 1000,
                0x1604: 0.001,
                0x1624: p.period_ms / 1000,
                0x1628: p.amplitude_mv / 1000,
                0x162C: p.frequency,
            }
        )

    def control(self, em, *_):
        if self.cursor != len(self.rx):
            return
        slot = self.frames[-1][0]
        if slot == 67:
            self.rx += struct.pack("<H", self.current)
        elif slot == 63:
            self.rx += bytes([self.profile])
        elif slot == 23:
            self.rx += b"\x00"
        else:
            raise ValueError(f"Unexpected read after {slot}")

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 24:
            return
        n = self.get(OBJ + 0x1B88)
        scale = self.get(OBJ + 0x1C08)
        avg = int(self.f(0x1E3C))
        assert n == self.plan.count and scale == self.plan.phase_count and avg == self.plan.timing.low
        d = avg * (scale >> 2)
        if self.raw is None:
            self.raw = b"".join(
                b"".join(
                    (d * (32100 + i * 32 + j) + 17 * i + 1).to_bytes(5, "little") for j in (1, 51, 16, 35)
                )
                + struct.pack("<HH", 33291, 31817)
                for i in range(n)
            )
        extra = 15 if getattr(self.plan, "automatic", False) else 0
        if getattr(self.plan, "compensated", False):
            extra += 3 * (n + extra)
        assert len(self.raw) % 24 == 0 and 0 < len(self.raw) <= 24 * (n + extra)
        assert self.partial == (len(self.raw) < 24 * n)
        self.payload = True
        self.rx += self.raw

    def verify(self, plan, *, cached=True, profile=0, **kw):
        ratio = kw.pop("ratio", 1.0)
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        plan = ac.calibrated(plan, ratio)
        self.current = ac.identifier(plan) if cached else 0
        self.profile = profile
        self.replay(plan, **kw)
        coeff = dict(channel=1, span=10.0, zero=self.f(0x1820), gain=self.f(0x1828))
        check = dummy.preflight(self.check, coeff, plan.mv)
        assert check["passed"] == (self.halted != "connection")
        if not check["passed"]:
            assert len(self.records) == 13
            return 0
        assert self.start_V == check["potential_V"]
        assert self.get(OBJ + 0x1AA8) == ac.identifier(plan)
        assert self.cursor == len(self.rx)
        assert self.f(0x1E5C) == plan.sensitivity
        count = len(self.raw) // 24
        assert self.get(OBJ + 0x1340) == count
        expected = []
        for frame, delay in plan.setup:
            if profile == 3 and frame[:2] in (b"x\0", b"u\0"):
                frame = frame[:4] + struct.pack("<H", 7 - frame[4])
            waits = (100, 5, 10) if delay == 115 else (delay,) if delay else ()
            expected.append((frame, b"", waits))
            if frame == ac.WAVE_QUERY and not cached:
                expected.extend((cmd, data, ()) for cmd, data in ac.tables(plan))
        # Profile 3 is a negative control. The independent hardware
        # driver rejects this profile before setup and again after slot 63.
        request = plan.request
        if profile == 3:
            request = request[:18] + struct.pack("<H", 3) + request[20:]
        expected.append(
            (
                request,
                b"\x00" * count + (b"" if self.partial else b"\x1b\x1b"),
                () if self.partial else (100, 100),
            )
        )
        if not self.partial:
            expected.extend((packet, b"", (ms,) if ms else ()) for packet, ms in plan.finish)
        assert sum(k == 2 for k, _ in self.frames) == int(not self.internal)
        if not self.internal:
            switch = 19 if cached else 21
            expected.insert(switch, (bytes([2, 0, 0, 0]), b"", (17,)))
            assert [i for i, d in self.waits if d == 1 and i <= switch + 1] == [switch, switch + 1]
        for i, ((tx, echo), (frame, _, _)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert tx == ECHO + frame and echo == ECHO, (i, tx.hex(), frame.hex())
        assert self.tx == b"".join(ECHO + frame + suffix for frame, suffix, _ in expected)
        assert [(i, d) for i, d in self.waits if d != 1] == [
            (i, d) for i, (_, _, delays) in enumerate(expected, 1) for d in delays
        ]
        # The emulated timer advances once on GetTickCount and Sleep.
        assert self.f(0x1624) == plan.timing.interval
        ticks = int(plan.timing.interval * 1000) // 2
        assert sum(d == 1 for _, d in self.waits) == ticks * count + 1 + 2 * int(not self.internal)
        spec = plan.channel(coeff)
        decode = dummy.Decoder(spec)
        for i, x in enumerate(dummy.coordinates(plan, spec)):
            if i == count:
                break
            assert self.series(X + i * 4, 1)[0] == x
            point = decode(self.raw[24 * i : 24 * (i + 1)], i)
            for j, val in enumerate(point.values):
                offset = self.get(OBJ + 0x1348) * j // 3 if self.partial else count * j
                actual = self.series(Y + 4 * (i + offset), 1)[0]
                assert val == actual, (i, j, val, actual)
        return count


def verify(exe):
    host = AlternatingHost(exe)
    cases = total = 0
    for m in ac.WAVE_COUNTS:
        for width in (10, 20):
            for up in (True, False):
                for freq in ac.AVERAGES:
                    p = ac.alternating_check(m, width, freq, up)
                    for cached in (True, False):
                        total += host.verify(p, cached=cached)
                        cases += 1
                    prefix = host.raw[: 24 * 4]
                    assert host.verify(p, raw=prefix, partial=True) == 4
                    host.verify(p, internal=False)
                    host.verify(p, profile=3)
                # Non-unity reference and boundary fine-code rounding.
                for ratio in (0.981, 0.99871, 1.00016, 1.00039, 1.019):
                    host.verify(p, ratio=struct.unpack("<f", struct.pack("<f", ratio))[0], cached=False)
                for d in (-0.10001, -0.09999, 0.09999, 0.10001):
                    check = int(50000 * (32768 - (d + p.mv / 1000) * 32768 / 10)).to_bytes(4, "little")
                    host.verify(p, check=check, zero=0, gain=1)
    return cases, total


def variable(exe):
    host = AlternatingHost(exe)
    cases = total = 0
    for method in ac.WAVE_COUNTS:
        for amp, (freq, period) in enumerate(
            ((11, 200), (25, 250), (33, 300), (50, 333), (80, 400), (87, 500), (94, 220), (100, 200)), 1
        ):
            a, b, si = (15, -14, 3) if amp % 2 == 0 else (-6, 11, 1)
            p = ac.compile_plan(
                dict(
                    method=method,
                    start_mv=a,
                    end_mv=b,
                    step_mv=si,
                    amplitude_mv=amp,
                    frequency=freq,
                    period_ms=period,
                )
            )
            for internal in (True, False):
                ratio = single(0.993 if internal else 1.007)
                total += host.verify(p, cached=False, internal=internal, ratio=ratio)
                cases += 1
                assert (
                    host.verify(
                        p,
                        cached=True,
                        internal=internal,
                        ratio=ratio,
                        raw=host.raw[: 24 * 3],
                        partial=True,
                    )
                    == 3
                )
    return cases, total


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--variable", action="store_true")
    args = parser.parse_args()
    forbid_serial()
    print("交流方法核查 %d 组、%d 点，未连接仪器。" % (variable if args.variable else verify)(args.exe))

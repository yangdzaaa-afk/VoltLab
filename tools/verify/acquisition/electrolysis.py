"""Replay BE in the supplied 21.02 EXE with a memory-only USB boundary.

There is no serial access. The internal selector is deliberately tested in
both states, as a lack of a change in the frames is NOT evidence of routing.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from tools.verify.acquisition.dummy import InternalHost
from tools.verify.acquisition.ocpt_run import ECHO, OBJ, X, Y
from voltlab.acquisition import dummy
from voltlab.acquisition.checks import electrolysis as be
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.thresholds import current_ratios, ratio_limit


class CoulometryHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x759E00, 0x75B510)
        # Automatic ranges prefix each reading with an extra byte.
        self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=0x7C99F0, end=0x7C99F0)
        self.em.hook_add(UC_HOOK_CODE, self.metric, begin=0x75AD3D, end=0x75AD3D)

    def metric(self, em, *_):
        sp = em.reg_read(UC_X86_REG_EBP)
        self.ratios.append(struct.unpack("<f", em.mem_read(sp - 12, 4))[0])

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0xFF0, int(self.plan.automatic))
        self.floats({0x1634: self.threshold})

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 27:
            return
        assert self.get(OBJ + 0x1B88) == 1 and self.cursor == len(self.rx)
        width = self.get(OBJ + 0x1B94)
        divider = int(self.f(0x1E3C))
        assert width == self.plan.timing.mode
        assert divider == self.plan.timing.low + 65536 * self.plan.timing.high
        if self.raw is None:
            self.raw = b"".join(
                (bytes([1 + i % 12]) if self.plan.automatic else b"")
                + (divider * (32760 + i % 30) + i).to_bytes(width, "little")
                for i in range(self.plan.count)
            )
        self.payload = True
        self.rx += self.raw

    def verify(self, plan, *, ratio=1.0, threshold=0.0, **kw):
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        self.threshold, self.ratios = threshold, []
        plan = be.calibrated(plan, ratio)
        self.replay(plan, **kw)
        coeff = dict(channel=1, span=10.0, zero=self.f(0x1820), gain=self.f(0x1828))
        check = dummy.preflight(self.check, coeff, plan.mv)
        assert check["passed"] and self.start_V == check["potential_V"]
        spec = plan.channel(coeff)
        n, rem = divmod(len(self.raw), spec.size)
        assert not rem and 0 < n <= plan.count
        assert self.get(OBJ + 0x1340) == n and self.cursor == len(self.rx)
        assert not any(slot == 2 for slot, _ in self.frames)
        transfers = [*plan.setup, (plan.request, 0)]
        if self.partial:
            assert self.halted == "end of recorded prefix"
        else:
            transfers.extend(plan.finish)
        launch = len(plan.setup) + 1
        waits = []
        tx = b""
        for i, ((sent, echo), (body, ms)) in enumerate(zip(self.records, transfers, strict=True), 1):
            assert echo == ECHO and sent == ECHO + body, (i, sent.hex(), body.hex())
            tx += ECHO + body
            if ms:
                waits.append((i, ms))
            if i == launch and not self.partial:
                tx += bytes((27, 27))
                waits.extend([(i, 100)] * 3)
        assert self.waits == waits and tx == self.tx
        # Live time is an accumulation of float32 intervals. On completion
        # the host replaces it with a one-based index times the interval.
        t = 0.0
        decode = dummy.Decoder(spec)
        times = list(plan.times())[:n]
        offset = self.get(OBJ + 0x1348) // 2 if self.partial else n
        current = self.series(Y + offset * 4, n)
        for i, (x, q) in enumerate(zip(self.series(X, n), self.series(Y, n), strict=True)):
            p = decode(self.raw[i * spec.size : (i + 1) * spec.size], i)
            t = single(t + spec.interval)
            assert x == (t if self.partial else times[i]), (i, t, x)
            assert p.current == p.value == current[i], (i, p.current, current[i])
            assert p.charge == q, (i, p.charge, q)
        assert decode.charge == self.f(0x1814)
        assert self.ratios == current_ratios(current).tolist()
        hit = ratio_limit(times, current, threshold).get("point")
        assert (self.partial and hit is None and n < plan.count) or (
            not self.partial and n == (hit or plan.count)
        )
        return n


def verify_clocks(exe):
    """Exercise both sides of filter transitions with signed DAC inputs. Memory only."""
    import random

    host = CoulometryHost(exe)
    edges = (
        100,
        101,
        110,
        125,
        131,
        132,
        136,
        137,
        199,
        200,
        250,
        299,
        300,
        333,
        499,
        500,
        999,
        1000,
        2000,
        2999,
        3000,
        9997,
        9998,
        10000,
        33555,
        33556,
        33999,
        49000,
        87000,
        99977,
        99978,
        100000,
    )
    total = 0
    for intervals in (edges, random.Random(660).sample(range(100, 100001), 250)):
        for automatic in (False, True):
            for i, ms in enumerate(intervals):
                mv = (-3000, -1234, -10, 0, 15, 650, 1198, 3000)[i % 8]
                ratio = single((0.987, 1.0, 1.011)[i % 3])
                raw = round((32768 - mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
                p = be.continuous(mv, ms, 6, automatic=automatic, ratio=ratio)
                host.verify(p, ratio=ratio, internal=False, check=raw, zero=0.0, gain=1.0)
                total += 1
    return total


def verify(exe):
    host = CoulometryHost(exe)
    count = total = prefixes = short = selectors = 0
    for automatic in (False, True):
        for dt in be.INTERVALS:
            for mv in be.LEVELS:
                for i in (2, 11, int(30 / dt)):
                    p = be.build(mv, dt, i, automatic=automatic)
                    total += host.verify(p)
                    count += 1
                    raw = host.raw[: min(i - 1, 9) * (p.timing.mode + int(automatic))]
                    prefixes += host.verify(p, raw=raw, partial=True)
                for ratio in (0.981, 0.99871, 1.00016, 1.00039, 1.019):
                    total += host.verify(be.build(mv, dt, 8, automatic=automatic), ratio=single(ratio))
                    count += 1
                p = be.build(mv, dt, 12, automatic=automatic)
                host.verify(p, internal=False)
                tx, waits = bytes(host.tx), list(host.waits)
                host.verify(p, internal=True)
                assert host.tx == tx and host.waits == waits
                selectors += 1
            # Exact boundary, sign change and first crossing, and disabled stop.
            p = be.build(0, dt, 12, automatic=automatic)
            div = p.timing.low + 65536 * p.timing.high
            prefix = bytes([4]) if automatic else b""
            raw = b"".join(
                prefix + ((32768 + j) * div).to_bytes(p.timing.mode, "little")
                for j in [128, -64, 32, -16, 0, *([128] * 7)]
            )
            cur_size = len(prefix) + p.timing.mode
            for threshold, n in ((100, 2), (20, 4), (0, 12)):
                short += host.verify(p, threshold=threshold, raw=raw[: n * cur_size], zero=0, gain=1)
            # Derive the exact float32 threshold from the preceding full run.
            exact = host.ratios[3]
            short += host.verify(p, threshold=exact, raw=raw[: 5 * cur_size], zero=0, gain=1)
    return count, total, prefixes, short, selectors


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--clocks", action="store_true")
    args = parser.parse_args()
    if args.clocks:
        print("BE 采样时钟和滤波逐字节回放", verify_clocks(args.exe))
        raise SystemExit(0)
    print(
        "BE 对照 %d 组，完整 %d 点，截断 %d 点，电流比测试 %d 点，两种选择无差异 %d 对。未连接仪器。"
        % verify(args.exe)
    )

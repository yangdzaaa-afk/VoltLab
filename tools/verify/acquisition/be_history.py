"""Exercise pre-electrolysis and grouped BE storage in CHI660E 21.02 in memory."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_EIP

from tools.verify.acquisition.dummy import InternalHost
from tools.verify.acquisition.electrolysis import CoulometryHost
from tools.verify.acquisition.ocpt_run import OBJ, X, Y
from voltlab.acquisition.checks import be_history as history
from voltlab.acquisition.checks import electrolysis as be
from voltlab.acquisition.decoders.adc import Receiver, single
from voltlab.acquisition.decoders.pulse_adc import Pulse


class History(CoulometryHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.em.hook_add(UC_HOOK_CODE, self.background, begin=0x75A2E3, end=0x75A2E3)
        self.em.hook_add(UC_HOOK_MEM_READ, self.residual_read, begin=OBJ + 0x1640, end=OBJ + 0x1643)

    def residual_read(self, em, *_):
        self.accesses.add(em.reg_read(UC_X86_REG_EIP))

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x1348, self.capacity * 2)
        self.floats(
            {
                0x1638: -0.005,
                0x163C: self.pre,
                0x1604: self.interval,
                0x1620: self.planned * self.timing.interval,
            }
        )

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 27:
            return
        main = self.get(OBJ + 0x1B98)
        assert main in (0, 1) and self.cursor == len(self.rx)
        timing = self.timing if main else history.PRE
        n = self.main_count if main else self.pre_count
        assert n and timing.width == self.get(OBJ + 0x1B94)
        assert timing.divider == self.f(0x1E3C), (main, self.interval, timing, self.f(0x1E3C))
        assert self.get(OBJ + 0x1B88) == 1
        spec = Pulse(
            "BE",
            timing.width,
            n,
            10.0,
            self.f(0x1820),
            self.f(0x1828),
            9.8,
            timing.interval,
            "anodic",
            divider=timing.divider,
            fixed_code=None if self.plan.automatic else self.plan.range_code,
        )
        raw = bytearray()
        for j in range(n):
            delta = (j * 79 % 613 - 170) if main else self.sign * (25 + j * 137 % 731)
            if main and self.threshold:
                delta = (300, -240, 120, -33)[j // timing.group]
            if self.plan.automatic:
                raw.append(4 if main and self.threshold else 3 + j % 4)
            raw.extend((timing.divider * (32768 + delta) + j % 7).to_bytes(timing.width, "little"))
        raw = self.stage_bytes(main, bytes(raw))
        assert len(raw) == n * spec.size
        self.rx += raw
        rec = Receiver(spec)
        self.store = history.Storage(timing, self.capacity)
        self.metrics = []
        for i in range(0, len(raw), 37):
            for point in rec.feed(raw[i : i + 37]):
                value = self.store.feed(point.values[0])
                assert self.store.charge == point.charge
                if value is not None:
                    assert value.ratio is not None
                    self.metrics.append(value.ratio)
        assert rec.close() == "payload" and rec.count == n

    def stage_bytes(self, main, generated):
        return generated

    def compare(self):
        s = self.store
        n = len(s.display)
        assert self.cursor == len(self.rx)
        assert self.get(OBJ + 0x1340) == n and self.f(0x15FC) == s.spacing
        assert tuple(single((i + 1) * s.spacing) for i in range(n)) == self.series(X, n)
        assert tuple(p.current for p in s.display) == self.series(Y + 4 * n, n)
        assert tuple(p.charge for p in s.display) == self.series(Y, n)
        assert self.f(0x1814) == s.charge
        assert self.metrics == self.ratios, (self.interval, self.ratios[:4], self.metrics[:4])
        self.ratios = []

    def background(self, em, *_):
        self.compare()
        self.measured = self.store.residual()
        assert self.measured[0] == self.f(0x1640), (self.pre, self.measured, self.f(0x1640))
        assert self.accesses in ({0x75A19A, 0x75A1BA}, {0x75A23C, 0x75A257}, {0x75A2B9, 0x75A2D4})
        self.accesses.clear()

    def check_run(self, pre, dt, auto, *, sign=1, capacity=2000, groups=13, threshold=0):
        self.pre, self.interval, self.sign, self.capacity = pre, dt, sign, capacity
        self.timing = history.clock(dt, automatic=auto)
        self.main_count = self.timing.group * groups
        self.planned = self.timing.group * (12 if threshold else groups)
        self.pre_count = history.pre_count(pre)
        self.threshold, self.measured, self.ratios, self.accesses = threshold, None, [], set()
        self.em.mem_write(0xD915E8, struct.pack("<f", 1))
        self.replay(be.build(5, 0.1, 8, automatic=auto), zero=0.0017, gain=0.993)
        self.compare()
        assert not any(slot == 2 for slot, _ in self.frames)
        assert sum(slot == 27 for slot, _ in self.frames) == 1 + bool(self.pre_count)
        assert bool(self.measured) == bool(self.pre_count)
        # After the residual is stored the common main path does not read it.
        assert not self.accesses, self.accesses
        if threshold:
            assert self.metrics[-1] < threshold <= min(self.metrics[:-1])
        return self.measured, self.store.display


def verify(exe):
    host = History(exe)
    runs = before = raw = stored = pairs = 0

    def check(*args, **kwargs):
        nonlocal runs, before, raw, stored
        result = host.check_run(*args, **kwargs)
        runs += 1
        before += host.pre_count
        raw += host.main_count
        stored += len(result[1])
        return result

    for auto in (False, True):
        for dt in (
            0.01,
            0.015,
            0.02,
            0.029,
            0.035,
            0.039,
            0.046,
            0.05,
            0.0599,
            0.075,
            0.09,
            0.0999,
            0.1,
            0.125,
            0.13,
            0.135,
            0.136,
            0.14,
            0.2,
            0.333,
            0.5,
            1,
            2,
            10,
            35,
            100,
        ):
            for pre in (0, 0.0001, 0.000101, 0.1, 0.3, 1, 2.1):
                check(pre, dt, auto)
        for pre in (0.099, 0.4, 0.5, 0.8, 1.2, 3.5, 5, 9, 10, 100, 110.5, 200):
            a, plain = check(pre, 0.03, auto)
            b, other = check(pre, 0.03, auto, sign=-1)
            assert a[0] != b[0] and plain == other
            pairs += 1
        for dt in (0.01, 0.035, 0.07, 0.1, 0.5):
            for n in (19, 20, 21, 22, 39, 40, 45, 100):
                check(6, dt, auto, capacity=20, groups=n)
        for dt in (0.01, 0.02, 0.035, 0.05, 0.06, 0.08, 0.099, 0.1, 0.14, 0.2, 2):
            for threshold, expected in ((90, 2), (50, 3), (20, 4)):
                check(1.2, dt, auto, threshold=threshold, groups=expected)
    return runs, before, raw, stored, pairs


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "BE 分时 %d 组，预电解 %d 点，电解 %d 个读数，原厂保留 %d 点，反向背景 %d 对。未连接仪器。"
        % verify(parser.parse_args().exe)
    )

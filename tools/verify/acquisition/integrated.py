"""Check IPAD from common initialization to closed or interrupted receive. No USB."""

import argparse
import random
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.checks import integrated as m

from .dummy import ECHO, OBJ, InternalHost


class Host(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x746430, 0x747B80)
        # Each record starts with two extrema before the accumulator read.
        self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=0x746FBE, end=0x746FBE)

    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        self.floats(
            {
                0x15F4: p.count,
                0x1610: 0,
                **{0x16F8 + 4 * i: v / 1000 for i, v in enumerate(p.levels)},
                **{0x1728 + 4 * i: t / 1000 for i, t in enumerate(p.durations)},
            }
        )

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 85:
            return
        p = self.plan
        assert self.records[-1] == (ECHO + p.request, ECHO)
        assert self.get(OBJ + 0x1B88) == p.count and self.get(OBJ + 0x1B78) == sum(p.windows)
        assert self.f(0x15FC) == p.timing.interval
        assert self.cursor == len(self.rx)
        if self.raw is None:
            self.raw = b"".join(
                struct.pack("<HHI", 33000 + i, 32500 - i, (32740 + i) * sum(p.windows) + i * 13)
                for i in range(p.count)
            )
        assert len(self.raw) % 8 == 0
        assert 0 < len(self.raw) <= p.count * 8 and (len(self.raw) < p.count * 8) == self.partial
        self.payload = True
        self.rx += self.raw


def trials():
    rng = random.Random(660)
    for times in (
        m.MINIMUM_MS,
        (50, 150, 830, 50, 50, 50),
        (1000, 490, 490, 1000, 1000, 1000),
        (100, 202, 311, 417, 521, 623),
    ):
        for levels in ((0,) * 6, (-10, 10, -10, 10, 0, 5), (10, -10, 10, -5, 0, 10)):
            yield m.build(list(levels), list(times), m.MAX_MS // sum(times))
    for _ in range(320):
        times = [rng.randint(lo, 1000) for lo in m.MINIMUM_MS]
        times[1] = rng.randint(150, 830)
        times[2] = rng.randint(150, 980 - times[1])
        yield m.build(
            [rng.randint(-10, 10) for _ in times], times, rng.randint(5, m.MAX_MS // sum(times))
        )


def verify(exe):
    h = Host(exe)
    count = points = stopped = 0
    for p in trials():
        count += 1
        points += h.verify(p)
        prefix = h.raw[: 8 * min(7, p.count - 1)]
        assert h.verify(p, internal=False) == p.count
        stopped += h.verify(p, raw=prefix, partial=True)
    return count, points, stopped


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "IPAD 逐帧对照 %d 组，整段 %d 点，提前停止 %d 点。未连接仪器。" % verify(parser.parse_args().exe)
    )

"""Check unequal pulse widths and TPA increments in the 21.02 host, without serial I/O."""

import argparse
import random
import struct
from dataclasses import replace
from pathlib import Path

from voltlab.acquisition import dummy
from voltlab.acquisition.decoders import pulse_clock as clock

from .dummy import OBJ, Host, InternalHost, X, Y


class PulseHost(InternalHost):
    def settings_boundary(self):
        super().settings_boundary()
        self.floats(
            {
                0x15EC: self.inc,
                0x15D8: self.stop,
                0x15F4: self.repeat,
                **{0x16F8 + j * 4: u for j, u in enumerate(self.levels)},
                **{0x1728 + j * 4: t for j, t in enumerate(self.times)},
            }
        )

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (69, 70, 71):
            return
        assert not self.payload and self.cursor == len(self.rx)
        w = struct.unpack_from("<56H", self.records[-1][0], 6)
        d = tuple(w[33 + 2 * j] + 65536 * w[34 + 2 * j] for j in clock.MEASURED[self.plan.method])
        assert self.f(0x15FC) == self.period and d == self.divisors, (
            self.f(0x15FC),
            self.period,
            d,
            self.divisors,
        )
        self.payload = True
        self.raw = b"".join(
            (div * (32768 + j % 23 + i) + 13 * j).to_bytes(5, "little")
            for j in range(self.n)
            for i, div in enumerate(d)
        )
        self.rx += self.raw

    def compare(self, k, times, start=-10, stop=10, step=0, repeat=13):
        p = dummy.amperometric.cycle_check(k, 10, 100, 10, True)
        self.times, self.repeat = times, repeat
        self.inc = step / 1000
        self.stop = stop / 1000
        self.levels = [0, 0.01, start / 1000, 0, -0.01, 0.01][: len(times)]
        self.divisors = clock.divisors(k, times)
        self.period = dt = clock.period(times)
        if step:
            end = clock.native_end(self.levels[2], self.stop, self.inc, dt)
            self.n = 0
            for x in clock.native_axis(0.0, dt, 512):
                if x > end:
                    break
                self.n += 1
            else:
                raise AssertionError("TPA beyond test limit")
            axis = clock.native_axis(self.levels[2], self.inc if stop > start else -self.inc, self.n)
        else:
            self.n = repeat
            axis = clock.native_axis(0.0, dt, self.n)
        self.replay(p, zero=0, gain=1, partial=True)
        n = self.get(OBJ + 0x1340)
        assert n == self.n and not self.halted and self.cursor == len(self.rx), (
            n,
            self.n,
            self.halted,
            len(self.rx) - self.cursor,
        )
        spec = replace(p.channel(dict(zero=0, gain=1)), length=n, divisors=self.divisors, interval=dt)
        readings = [
            spec.sample(self.raw[i * spec.size : (i + 1) * spec.size], i + 1, 0) for i in range(n)
        ]
        for j, (expected, actual) in enumerate(zip(axis, self.series(X, n), strict=True)):
            assert expected == actual, (k, j, expected, actual)
        for i in range(len(self.divisors)):
            y = self.series(Y + 4 * n * i, n)
            for j, (pt, u) in enumerate(zip(readings, y, strict=True)):
                current = pt.values[i + int(k == "DPA")]
                assert u == current, (k, j, i, u, current)
        if k == "DPA":
            assert self.difference == [pt.values[0] for pt in readings]
        extra = int(bool(step and n > clock.third_count(self.levels[2], self.stop, self.inc)))
        return n, extra


def cases():
    rng = random.Random(660)
    for k in ("DPA", "DDPA", "TPA"):
        for j in range(50):
            phases = clock.MEASURED[k]
            times = tuple(
                (rng.randint(100, 320000) if j % 4 else rng.randint(100, 2000) if i in phases else 0)
                / 10000
                for i in range(6 if k == "DDPA" else 3)
            )
            yield (k, times)
    for a, b in [(-10, 10), (10, -10), (-13, 17), (17, -13)]:
        for step in [0.5, 1, 1.5, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12]:
            for times in [(0, 0.1, 0.1), (0.033, 0.15, 0.05), (0.25, 0, 0.1), (0, 0, 0.01)]:
                yield ("TPA", times, a, b, step)


def verify(exe):
    host = PulseHost(exe)
    groups = points = extra = 0
    for args in cases():
        try:
            count, over = host.compare(*args)
        except Exception:
            print(args)
            raise
        groups += 1
        points += count
        extra += over
    return groups, points, extra


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请使用启用断言的解释器")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "计时脉冲 %d 组、%d 个周期，原厂步进 TPA 多计一整步 %d 组。未连接仪器。"
        % verify(parser.parse_args().exe)
    )

"""Offline 21.02 i-t clock, external settings and receive-path comparison.

The emulator only consumes synthetic ADC words. It is never connected to a port.
"""

import argparse
from pathlib import Path
from types import SimpleNamespace

from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import ECHO, OBJ, Host, X, Y
from tools.verify.acquisition.sample_quiet import WithQuiet
from tools.verify.acquisition.sample_quiet import compare as compare_quiet
from tools.verify.acquisition.we1_range_native import TimedHost
from voltlab.acquisition.checks.native_adc import timed_voltage_us
from voltlab.acquisition.decoders.adc import ExtendedChannel, single
from voltlab.experiments.sample_route import external_setup


class ClockHost(TimedHost):
    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 26:
            return super().observe(em, addr, *args)
        Host.observe(self, em, addr, *args)
        assert self.cursor == len(self.rx) and not self.payload
        timer = self.program.timing
        n, mode = self.get(OBJ + 0x1B88), self.get(OBJ + 0x1B94)
        assert (n, mode, self.f(0x15FC)) == (timer.count, timer.mode, timer.interval)
        width = max(mode, 2)
        div = 1 if width == 2 else int(self.f(0x1E3C))
        if width != 2:
            assert div == timer.low + 65536 * timer.high
        self.spec = ExtendedChannel(
            "i-t",
            mode,
            n,
            10.0,
            self.f(0x1820),
            self.f(0x1828),
            single(9.8),
            timer.interval,
            positive="anodic",
            sensitivity=self.sens,
            divider=div,
        )
        self.begin = self.cursor
        self.raw = b"".join(((32744 + j % 67) * div).to_bytes(width, "little") for j in range(n))
        self.rx += self.raw
        self.payload = True

    def compare(self, us, code):
        mv = -5 if code % 2 else 5
        n = max(67, (1000 + us - 1) // us)
        self.sens = single(10.0**-code)
        self.program = p = timed_voltage_us(mv / 1000, us, n, code, ratio=1.0)
        plan = SimpleNamespace(
            method="i-t",
            range_code=code,
            sensitivity=self.sens,
            mv=mv,
            interval=us / 1_000_000,
            count=n,
        )
        self.replay(plan, internal=False)
        assert self.payload and not self.halted and self.cursor == len(self.rx)
        assert self.cursor - self.begin == len(self.raw) + 2 * len(p.finish)
        expected = (*external_setup(p, "i-t"), (p.request, 200 if p.timing.mode > 1 else 0), *p.finish)
        assert self.records == [(ECHO + x, ECHO) for x, _ in expected], (us, code)
        waits = [0] * len(expected)
        for i, ms in self.waits:
            assert 1 <= i <= len(waits)
            waits[i - 1] += ms
        assert waits == [ms for _, ms in expected], (us, code, waits)
        assert self.tx == b"".join(
            tx + (b"\x1b\x1b" if i == 20 and p.timing.mode > 1 else b"")
            for i, (tx, _) in enumerate(self.records)
        )
        t = q = 0.0
        width = self.spec.size
        assert self.get(OBJ + 0x1340) == n
        for j, (x, y) in enumerate(zip(self.series(X, n), self.series(Y, n), strict=True)):
            point = self.spec.sample(self.raw[width * j : width * (j + 1)], j + 1, q)
            q = point.charge
            t = single(t + self.spec.interval)
            assert (x, y) == (t, point.value), (us, code, j)
        assert self.f(0x1814) == q
        return n


class QuietClock(WithQuiet, ClockHost):
    """Reuse the monitored-hold transcript for full runs and quiet-time aborts."""


def verify(exe, *, buffered=False):
    forbid_serial()
    host = ClockHost(exe)
    if buffered:
        # 0x734355 exits at the programmed count, bypassing 0x73436F
        # (live stop handling). Verify no ESC in the buffered transfers.
        grid = [*range(1, 10), *range(10, 100, 5), *range(100, 301, 50)]
        points = sum(host.compare(us, code) for us in grid for code in range(1, 13))
        print(f"21.02 buffered i-t: {12 * len(grid)} requests, {points} raw conversions matched")
        return
    # Full short grid, both sides of the remaining analogue filter edges,
    # and a return to the shortest streaming mode after a long period.
    edges = (29_994, 99_978, 299_932, 999_771, 2_999_311, 9_997_701, 29_993_103)
    grid = [*range(350, 1000, 50), *range(1000, 10001, 100), 10001]
    grid.extend(x for edge in edges for x in (edge - 1, edge))
    grid.extend((50_000_000, 350, 950, 1000))
    cases = {(us, j % 12 + 1) for j, us in enumerate(grid)}
    for edge in (299_932, 2_999_311, 29_993_103):
        cases.update((dt, code) for dt in (edge - 1, edge) for code in range(1, 13))
    points = sum(host.compare(us, code) for us, code in sorted(cases))
    quiet = QuietClock(exe)
    for us in (350, 950, 1300, 10000, 10001):
        quiet.sens = single(0.0001)
        quiet.program = timed_voltage_us(0.005, us, 67, 4, ratio=1.0)
        source = SimpleNamespace(
            method="i-t", range_code=4, sensitivity=quiet.sens, mv=5, interval=us / 1_000_000, count=67
        )
        compare_quiet(quiet, source, quiet.program, 0.02, 0.005)
    print(
        f"21.02 i-t stream: {len(cases)} requests, {points} raw conversions, waits/time/current/charge matched"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--buffered", action="store_true", help="Verify buffered modes only")
    args = parser.parse_args()
    verify(args.exe, buffered=args.buffered)

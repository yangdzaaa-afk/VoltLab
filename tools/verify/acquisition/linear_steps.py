"""Check SCV and Tafel against CHI660E code with synthetic ADC sums, offline."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks.linear_steps import compile_plan

from .daily_native import forbid_serial
from .dummy import InternalHost


def cases():
    for i, (ms, us) in enumerate(
        (
            (1, 200),
            (3, 1200),
            (29, 12000),
            (30, 12500),
            (125, 16700),
            (300, 130000),
            (3000, 150000),
            (29994, 250000),
            (50000, 750000),
        )
    ):
        yield dict(
            method="SCV",
            start_mv=15,
            end_mv=-12,
            segments=i % 4 + 1,
            step_mv=9 if i % 2 else 3,
            period_ms=ms,
            sample_us=us,
        )
    yield dict(
        method="SCV", start_mv=-10, end_mv=790, segments=7, step_mv=50, period_ms=80, sample_us=16700
    )
    for i, uv in enumerate(
        (30, 100, 101, 500, 502, 1002, 1003, 1250, 2500, 5011, 5012, 7629, 7630, 10000)
    ):
        yield dict(
            method="TAFEL", start_mv=0, end_mv=23 if i % 2 else -25, segments=1, step_mv=1, rate_uv_s=uv
        )

    for start, end, uv in ((-20, 9, 2000), (20, -9, 10000)):
        yield dict(method="TAFEL", start_mv=start, end_mv=end, segments=2, step_mv=1, rate_uv_s=uv)


class ScanHost(InternalHost):
    def observe(self, em, addr, *args):
        # Two independent receive loops. Supply bytes only after each
        # corresponding slot 13 actually occurs in the original code.
        second = addr == 0x7CC592 and self.frames[-1][0] == 13 and self.payload
        if second:
            assert self.plan.turnaround and self.cursor == len(self.rx)
            first = self.raw
            self.raw = None
        super().observe(em, addr, *args)
        if second:
            self.raw = first + self.raw


def compare(exe):
    forbid_serial()
    h = ScanHost(exe)
    runs = points = 0
    for cfg in cases():
        p = compile_plan(cfg)
        for internal in (True, False):
            n = h.verify(p, internal=internal)
            assert n == p.count
            points += n
            runs += 1
    print(f"SCV / Tafel matched {runs} runs and {points} readings")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    compare(parser.parse_args().exe)

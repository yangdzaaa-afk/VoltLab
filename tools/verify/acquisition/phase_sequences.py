"""Offline 21.02 comparison for variable IPAD and SSF programs."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import integrated, sweep_step

from . import integrated as ipad
from . import sweep_step as ssf
from .daily_native import forbid_serial


def compare(exe):
    forbid_serial()
    p_host = ipad.Host(exe)
    s_host = ssf.Host(exe)
    runs = points = 0
    for width, cycles in ((15, 83), (500, 26), (3000, 21)):
        plan = integrated.compile_plan(
            dict(
                method="IPAD",
                phase_mv=[10, -width, 0, 4, width, -width],
                durations_ms=[55, 178, 171, 69, 55, 100],
                cycles=cycles,
            )
        )
        for internal in (True, False):
            assert p_host.verify(plan, internal=internal) == cycles
            assert p_host.verify(plan, internal=internal, raw=p_host.raw[:40], partial=True) == 5
            runs += 2
            points += cycles + 5
    for inc, dt, rate in (
        (1, 5, 125),
        (3, 17, 25),
        (10, 130, 80),
        (15, 200, 100),
        (30, 50, 50),
        (50, 250, 100),
    ):
        p = sweep_step.compile_plan(
            dict(
                method="SSF",
                start_mv=5,
                sample_ms=dt,
                increment=inc,
                pairs=[[-15, -15 + inc * 12, rate, -10, dt * 5], [10, 10 - inc * 12, rate, 3, dt * 8]],
            )
        )
        data = ssf.sample(p)
        for n in (p.count, 12):
            for internal in (True, False):
                assert s_host.compare(p, b"".join(data[:n]), n, internal=internal) == n
                runs += 1
                points += n
    print(f"IPAD / SSF matched {runs} runs and {points} readings")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    compare(parser.parse_args().exe)

"""Replay CHI 21.02 STEP requests, replies and partial series without opening a port."""

import argparse
import random
from pathlib import Path

from voltlab.acquisition.checks import multistep as m

from .daily_native import forbid_serial
from .dummy import InternalHost
from .pulse_scan import PulseHost


def trials():
    rng = random.Random(21)
    for ms in m.INTERVALS_MS:
        for howmany in range(1, 13):
            for repeat in (1, 2, 3, 5, 10):
                limit = min(m.MAX_POINTS, m.MAX_MS // ms) // repeat
                if howmany > limit:
                    continue
                levels = [rng.randint(-10, 10) for j in range(howmany)]
                target = (
                    rng.randint(max(howmany, 2), min(limit, howmany * 9))
                    if limit >= max(howmany, 2)
                    else limit
                )
                cuts = sorted(rng.sample(range(1, target), howmany - 1)) if howmany > 1 else []
                holds = [(j - i) * ms for i, j in zip([0, *cuts], [*cuts, target])]
                yield m.build(levels, holds, ms, repeat)
        n = min(600, 30000 // ms)
        yield m.build([-10, 10], [(n - 1) * ms, ms], ms, 1)
        yield m.build([-10], [2 * ms], ms, 1)


def verify(exe):
    host = InternalHost(exe)
    count = total = part = 0
    for plan in trials():
        count += 1
        total += host.verify(plan)
        raw = host.raw[: min(plan.count - 1, 9) * plan.timing.mode]
        assert host.verify(plan, internal=False) == plan.count
        part += host.verify(plan, raw=raw, partial=True)
    return count, total, part


def variable(exe):
    host = PulseHost(exe)
    full = received = part = 0
    for ms in (1, 2, 3, 7, 29, 30, 130, 131, 132, 299, 300, 1000):
        for internal in (True, False):
            cfg = dict(
                method="STEP",
                start_mv=0 if internal else 6,
                sample_ms=ms,
                levels=[9, -5, 0],
                durations_ms=[ms * n for n in (3, 5, 2)],
                cycles=11,
            )
            p = m.compile_plan(cfg)
            received += host.verify(p, internal=internal)
            full += 1
            part += host.verify(p, internal=internal, raw=host.raw[: 4 * 9], partial=True)
    p = m.compile_plan(
        dict(
            method="STEP",
            start_mv=0,
            sample_ms=12,
            levels=[(-1) ** j * (321 + j * 4) for j in range(12)],
            durations_ms=[12] * 12,
            cycles=19,
        )
    )
    received += host.verify(p, internal=False)
    full += 1
    large = m.compile_plan(
        dict(
            method="STEP", start_mv=6, sample_ms=7, levels=[12, -15], durations_ms=[21, 49], cycles=10000
        )
    )
    part += host.verify(large, internal=False, raw=(32768 * 3300).to_bytes(4, "little") * 4, partial=True)
    return full, received, part


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--variable", action="store_true")
    args = parser.parse_args()
    forbid_serial()
    print(
        "STEP 逐帧对照 %d 组，完整 %d 点，提前停止 %d 点。未连接仪器。"
        % (variable if args.variable else verify)(args.exe)
    )

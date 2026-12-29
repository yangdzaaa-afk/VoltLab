"""Compare all bounded FTACV resistor plans with both native switches. Offline only."""

import argparse
import itertools
import random
from pathlib import Path

from voltlab.acquisition.checks import ft_resistor as ft
from voltlab.acquisition.decoders.adc import single

from .fourier import FourierHost, fixture


def programs():
    for w, n, up, (hz, points) in itertools.product(
        ft.WIDTHS, (1, 2), (True, False), [(k, v) for k, vs in ft.RATES.items() for v in vs]
    ):
        yield ft.resolve(
            dict(method="FTACV", width=w, segments=n, up=up, frequency=hz, period_points=points)
        )


def compare(exe):
    vm = FourierHost(exe)
    rng = random.Random(4411)
    cases = points = 0
    for i, p in enumerate(programs(), 1):
        q = ft._build(p.settings(), single(rng.uniform(0.985, 1.015)), single(rng.uniform(0.91, 1.09)))
        raw = fixture(rng, rng.randint(5, 149))
        zero, gain = single(rng.uniform(-0.115, 0.115)), single(rng.uniform(0.961, 1.039))
        for selector, check in itertools.product([1, 0], [False, True]):
            n = vm.compare(
                q.native,
                raw,
                selector=selector,
                check_external=check,
                zero=zero,
                gain=gain,
                direction=i % 2,
            )
            assert n == len(raw) // 2
            slots = [slot for slot, _ in vm.frames]
            assert slots.count(2) == int(not selector) and slots.count(12) == int(check)
            assert slots.count(23) == 2 and slots.count(21) == 1
            cases += 1
            points += n
    for w, up, segments, hz, k in [
        (12, True, 1, 2, 256),
        (15, False, 2, 10, 128),
        (12, False, 1, 5, 64),
        (15, True, 2, 5, 256),
    ]:
        p = ft.resolve(
            dict(method="FTACV", width=w, segments=segments, up=up, frequency=hz, period_points=k)
        )
        raw = fixture(rng, p.count)
        n = vm.compare(p.native, raw, selector=1, check_external=False)
        assert n == p.count
        cases += 1
        points += n
    print(f"{i} 种设置，{cases} 次，{points} 点。原程序指令、时钟、表数据和读数一致。未打开端口。")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("exe", type=Path)
    compare(a.parse_args().exe)

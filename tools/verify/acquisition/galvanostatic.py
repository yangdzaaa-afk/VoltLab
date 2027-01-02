"""Verify the native 660E current-step controller. Offline only, no serial port."""

import argparse
import random
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.checks import galvanostatic as g
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

from .dummy import ECHO, FRAME, OBJ, Host, InternalHost, X, Y


class CurrentHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x753DA0, 0x754E70)
        for addr in (0x7C9A80, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=addr, end=addr)

    def run(self, entry, *args, **kw):
        result = super().run(entry, *args, **kw)
        if entry == 0x54C670:
            # ocpt_run shrinks both windows after construction.
            self.windows = self.get(OBJ + 0x1348), self.get(OBJ + 0x134C)
            assert self.windows == g.INITIAL_WINDOWS
        return result

    def settings_boundary(self):
        self.put(OBJ + 0x1348, self.windows[0])
        self.put(OBJ + 0x134C, self.windows[1])
        p = self.plan
        self.selector(self.internal)
        self.floats(
            {
                0x1608: 0.0001,
                0x15CC: 0.0,
                0x1610: 0.0,
                0x15F4: p.cycles,
                0x1604: p.sample_ms / 1000,
                0x15DC: p.high,
                0x15E0: p.low,
            }
        )
        for i in range(12):
            step = p.steps[i] if i < len(p.steps) else None
            offset = 4 * (i % 6) + (0x60 if i >= 6 else 0)
            self.floats(
                {
                    0x16F8 + offset: step.ma / 1000 if step else 0,
                    0x1728 + offset: step.ms / 1000 if step else 0,
                }
            )
        for off, value in {0xF68: 0, 0x12FC: 3, 0xF18: int(not p.anodic), 0xF3C: int(p.shared)}.items():
            self.put(OBJ + off, value)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 88:
            assert not self.payload and self.cursor == len(self.rx)
            self.payload = True
            self.rx += self.raw

    def compare(self, p, raw, selector=1, *, zero=0.007, gain=0.993):
        c = dict(zero=single(zero), gain=single(gain))
        result = p.decode(raw, c)
        self.plan = p
        self.internal = selector
        self.partial = result.state == "partial"
        self.payload = False
        self.init(method=NUMBER[p.method], raw=raw, **c)
        assert self.get(OBJ + 0x1358) == 0 and self.get(OBJ + 0x1B88) == p.count
        assert self.f(0x15FC) == p.timing.interval
        assert self.halted == ("end of recorded prefix" if self.partial else "")
        assert self.cursor == len(self.rx)
        expected = [*p.setup, (p.request, 0)]
        escape = bool(result.trigger)
        waits = [(i, delay) for i, (_, delay) in enumerate(expected, 1) if delay]
        body = b"".join(ECHO + tx for tx, _ in expected)
        if escape:
            waits.extend([(len(expected), 100)] * 2)
            body += b"\x1b\x1b"
        if not self.partial:
            waits.extend((i, delay) for i, (_, delay) in enumerate(p.finish, len(expected) + 1) if delay)
            expected.extend(p.finish)
            body += b"".join(ECHO + tx for tx, _ in p.finish)
        for i, ((tx, echo), (packet, _)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (
                i,
                [(j, a, b) for j, (a, b) in enumerate(zip(tx[2:], packet, strict=True)) if a != b],
            )
        assert self.waits == waits and self.tx == body
        assert not any(s in (2, 12) for s, _ in self.frames)
        # The native count starts at 1 until a successful point updates it.
        # An out-of-range first point is still a diagnostic, not a measurement.
        assert self.get(OBJ + 0x1340) == max(1, len(result.points))
        values = list(result.points)
        if result.trigger:
            values.append(result.trigger)
        for val, x, y in zip(
            values, self.series(X, len(values)), self.series(Y, len(values)), strict=True
        ):
            assert val.time == x and val.potential == y, (val, x, y)
        return len(values)


def trials():
    yield g.istep([(0.005, 250), (-0.005, 250), (0, 150)], 50, 2)
    yield g.istep([(0.005, 250), (-0.005, 250), (10.0, 0)], 50, 2)
    yield g.istep([(0.0, 20), (0.0, 100)], 10, 3, shared=False)
    yield g.istep([(0.0, 100)] * 11 + [(0.1, 200)], 100, 2)
    rng = random.Random(660)
    scale = [
        0.000001,
        0.00000325,
        0.0000325,
        0.000325,
        0.00325,
        0.0325,
        0.325,
        3.25,
        32.5,
        100.0,
        180.0,
        320.0,
    ]
    for shared in (True, False):
        for anodic in (True, False):
            for ms in (
                2,
                3,
                5,
                6,
                8,
                10,
                20,
                25,
                29,
                30,
                31,
                40,
                50,
                100,
                125,
                132,
                200,
                250,
                299,
                300,
                500,
                1000,
            ):
                for i, peak in enumerate(scale):
                    rows = [(peak if i % 2 else -peak, ms * 3)]
                    for _ in range(rng.randint(0, 11)):
                        rows.append(
                            (rng.choice([0.0, rng.uniform(-peak, peak), -peak]), ms * rng.randrange(0, 7))
                        )
                    yield g.istep(rows, ms, 1 + i % 3, shared=shared, anodic=anodic)


def sample(p):
    return b"".join(struct.pack("<I", (32705 + i * 23 % 126) * p.timing.low + i) for i in range(p.count))


def adjusted_trials():
    # The full program is encoded, only a short receive prefix is needed.
    yield g.sequence([(1, 100_000_000)], 1_000_000, 1)
    yield g.sequence([(1, 64_000_000), (-1, 64_000_000)], 1_000_000, 2)
    yield g.sequence([(1, 64_000_000), (-1, 64_000_000)], 1_000_000, 3)
    yield g.sequence([(1, 500)], 10, 5)
    yield g.sequence([(1, 500)], 10, 6)
    yield g.sequence([(0.5, 98_304_000), (-0.3, 98_304_000)] * 6, 1_000_000, 100)
    for us in (
        10,
        15,
        16,
        29,
        30,
        31,
        32,
        63,
        64,
        100,
        127,
        128,
        130,
        200,
        255,
        256,
        300,
        333,
        334,
        350,
        400,
        500,
        810,
        811,
        1000,
        1130,
        2000,
        3000,
        10000,
        100000,
        1000000,
    ):
        for shared in (True, False):
            for anodic in (True, False):
                yield g.sequence(
                    [(1, max(1, us * 0.004)), (-10, 0.5), (-0.03, max(1, us * 0.005 + 0.02))],
                    us,
                    1,
                    shared=shared,
                    anodic=anodic,
                )
                yield (
                    g.sequence(
                        [(1, us * 42), (0, us * 0.001), (-0.01, us * 27)],
                        us,
                        2,
                        shared=shared,
                        anodic=anodic,
                    )
                    if us <= 100000
                    else g.sequence([(1, 9000000)], us, 1, shared=shared, anodic=anodic)
                )
    for us, ms in [
        (10000, 40000),
        (10000, 39999),
        (10000, 40001),
        (1000, 4001),
        (100, 5999),
        (100, 6000),
        (100, 6001),
        (250, 7600),
        (350, 6500),
        (10, 600),
        (1000, 10000000),
    ]:
        yield g.sequence([(1, ms)], us, 1)


def verify_adjusted(host):
    n = full = prefix = limited = 0
    for p in adjusted_trials():
        c = p.channel(dict(zero=0.007, gain=0.993))
        try:
            data = b"".join(
                ((32720 + i * 23 % 101) * c.divider + i % c.divider).to_bytes(c.size, "little")
                for i in range(min(300, p.count))
            )
            done = host.compare(p, data)
            if done == p.count:
                full += done
            else:
                prefix += done
            at = min(6, done - 1)
            stop = ((32768 + (1 if n % 2 else -1) * 4096) * c.divider).to_bytes(c.size, "little")
            block = data[: at * c.size] + stop
            if c.mode == 1:
                block += data[(at + 1) * c.size :]
                check = p.decode(block, dict(zero=0.007, gain=0.993))
                assert len(check.violations) == 1 and check.violations[0].index == at + 1
            assert host.compare(p, block) == (done if c.mode == 1 else at + 1)
            limited += 1
        except Exception:
            print(p.sample_ms, p.steps, p.timing, p.shared, p.anodic)
            raise
        n += 1
    return n, full, prefix, limited


def verify(exe):
    host = CurrentHost(exe)
    n = full = prefix = controls = limited = 0
    for p in trials():
        data = sample(p)
        try:
            full += host.compare(p, data)
            if n % 4 == 0:
                host.compare(p, data, selector=0)
                controls += 1
            prefix += host.compare(p, data[: 4 * (1 + n % (p.count - 1))])
            if n % 5 == 0:
                for side in (-1, 1):
                    at = (0, p.count // 2, p.count - 1)[n % 3]
                    last = struct.pack("<I", (32768 + side * 4096) * p.timing.low)
                    host.compare(p, data[: 4 * at] + last)
                    limited += 1
        except Exception:
            print(p.steps, p.sample_ms, p.shared, p.anodic)
            raise
        n += 1
    # Exactly on either limit is retained, even though the native message
    # and help text can be read as "at or beyond".
    p = g.istep([(0.001, 200)], 50, 1, low=-1.25, high=1.25)
    raw = b"".join(struct.pack("<I", (32768 + i * 4096) * p.timing.low) for i in (1, -1, 1, -1))
    assert host.compare(p, raw, zero=0.0, gain=1.0) == 4
    return n, full, prefix, controls, limited, *verify_adjusted(host)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "ISTEP %d 组 %d 点，截断 %d 点，选择对照 %d 组，越限 %d 组。另核对快速与自动调节 %d 组，完整 %d 点，截断 %d 点，越限 %d 组。未连接仪器。"
        % verify(parser.parse_args().exe)
    )

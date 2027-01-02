"""Offline CPCR requests, terminal sample and early-stop path on the 21.02 host."""

import argparse
import random
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from voltlab.acquisition.checks import current_ramp as cr
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

from .dummy import ECHO, FRAME, OBJ, Host, InternalHost, X, Y


def calibration(p):
    zero, gain = (0.003, 0.998) if p.span == 2.5 else (0.007, 0.993)
    return dict(channel=1, span=p.span, zero=single(zero), gain=single(gain))


class RampHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x753DA0, 0x755F40)
        for addr in (0x7C9A80, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=addr, end=addr)
        self.em.hook_add(UC_HOOK_CODE, self.last, begin=0x755B2D, end=0x755B2D)

    def last(self, em, *_):
        base = em.reg_read(UC_X86_REG_EBP)
        self.trip = tuple(struct.unpack("<f", em.mem_read(base - k, 4))[0] for k in (0x24, 0x58))

    def settings_boundary(self):
        p = self.plan
        self.selector(self.internal)
        self.floats(
            {
                0x1608: 0.0001,
                0x15CC: 0,
                0x1610: 0,
                0x1690: p.start_ma / 1000,
                0x1694: p.end_ma / 1000,
                0x15E8: p.rate / 1000,
                0x1604: p.sample_us / 1e6,
                0x15DC: p.high,
                0x15E0: p.low,
            }
        )
        for off, val in {0xF68: 0, 0x12FC: 3, 0xF18: int(not p.anodic)}.items():
            self.put(OBJ + off, val)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 68:
            assert not self.payload and self.cursor == len(self.rx)
            assert self.get(OBJ + 0x1B88) == self.plan.count
            c = calibration(self.plan)
            assert (self.f(0x18A0), self.f(0x1820), self.f(0x1828)) == (c["span"], c["zero"], c["gain"])
            self.payload = True
            self.rx += self.raw

    def compare(self, p, raw, selector=1):
        c = calibration(p)
        result = p.decode(raw, c)
        self.plan = p
        self.internal = selector
        self.partial = result.state == "partial"
        self.payload = False
        self.trip = None
        self.init(method=NUMBER[p.method], raw=raw)
        assert self.get(OBJ + 0x1358) == 0 and self.f(0x15FC) == p.timing.interval
        assert self.halted == ("end of recorded prefix" if self.partial else "")
        assert self.payload and self.cursor == len(self.rx)
        expected = [*p.setup, (p.request(c), 0)]
        waits = [(i, delay) for i, (_, delay) in enumerate(expected, 1) if delay]
        waits.insert(waits.index((19, 5)), (19, 5))
        body = b"".join(ECHO + tx for tx, _ in expected)
        if not self.partial:
            waits.extend([(len(expected), 100)] * 2)
            body += b"\x1b\x1b"
            waits.extend((i, d) for i, (_, d) in enumerate(p.finish, len(expected) + 1) if d)
            expected.extend(p.finish)
            body += b"".join(ECHO + tx for tx, _ in p.finish)
        for i, ((tx, echo), (packet, _)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (
                i,
                [(j, a, b) for j, (a, b) in enumerate(zip(tx[2:], packet, strict=True)) if a != b],
            )
        assert self.waits == waits and self.tx == body, (self.waits, waits)
        assert not any(s in (2, 12) for s, _ in self.frames)
        n = len(result.points)
        assert self.get(OBJ + 0x1340) == n
        for r, x, y in zip(result.points, self.series(X, n), self.series(Y, n), strict=True):
            assert r.time == x and r.potential == y, (r, x, y)
        assert self.trip == ((result.trigger.time, result.trigger.potential) if result.trigger else None)
        return n


def trials():
    for us in (
        10,
        29,
        30,
        99,
        100,
        208,
        209,
        299,
        300,
        333,
        334,
        350,
        500,
        810,
        811,
        900,
        1000,
        2000,
        2999,
        3000,
        5000,
        10000,
        29993,
        29994,
        50000,
        100000,
        131470,
        132000,
        299931,
        299932,
        500000,
        1000000,
        2999310,
        2999311,
        10000000,
        29993102,
        29993103,
        32000000,
    ):
        for anodic in (True, False):
            for j, h in enumerate((0.05, 0.095, 0.1, 0.22, 0.221, 0.95, 0.951, 1.5, 2.2, 3.0, 10.0)):
                a, b = (-0.01, 0.003) if j % 2 else (0.007, -0.002)
                yield cr.ramp(
                    a, b, abs(b - a) * 1e6 / (us * (16 + j)), us, low=-h, high=h * 0.97, anodic=anodic
                )
    for scale in (
        0.00000325,
        0.0000325,
        0.000325,
        0.00325,
        0.0325,
        0.325,
        3.25,
        20.0,
        20.01,
        32.5,
        100.0,
        180.0,
        320.0,
    ):
        for start, end in ((0, 1), (1, 0), (-1, 1), (1, -0.5), (-0.5, -1)):
            yield cr.ramp(start * scale, end * scale, abs(start - end) * scale / 10, 500000)
    yield cr.ramp(-1, 0, 1.95, 50000)


def sample(p, n):
    return b"".join(
        ((32705 + i * 23 % 126) * p.timing.low + i).to_bytes(max(2, p.timing.mode), "little")
        for i in range(n)
    )


def varied():
    r = random.Random(660)
    for j in range(900):
        us = max(100, int(10 ** r.uniform(2, 7.5)))
        high, low = 10 ** r.uniform(-1.2, 0.97), -(10 ** r.uniform(-1.2, 0.97))
        level = min(10 ** r.uniform(-4, 2.5), us * 4e-4)
        a, b = level * r.uniform(-1, 1), level * r.uniform(-1, 1)
        if abs(a - b) < 2e-6:
            continue
        rate = max(1.05e-7, abs(a - b) / (us / 1e6 * r.uniform(12, 55)))
        if abs(a - b) / rate < us * 1e-5:
            continue
        yield cr.ramp(a, b, rate, us, low=low, high=high, anodic=j % 2 == 1)


def verify(exe):
    host = RampHost(exe)
    total = full = prefix = controls = limited = 0
    for p in trials():
        data = sample(p, p.count)
        size = max(2, p.timing.mode)
        try:
            full += host.compare(p, data)
            if total % 4 == 0:
                host.compare(p, data, selector=0)
                controls += 1
            prefix += host.compare(p, data[: size * (total % p.count)])
            if total % 3 == 0 and -p.low * p.amp < p.span * 0.8:
                for side in (-1, 1):
                    at = (0, p.count // 2, p.count - 1)[(total // 3) % 3]
                    end = ((32768 + side * 30000) * p.timing.low).to_bytes(size, "little")
                    assert host.compare(p, data[: size * at] + end) == at
                    limited += 1
        except Exception:
            print(p.start_ma, p.end_ma, p.rate, p.sample_us, p.low, p.high, p.anodic)
            raise
        total += 1
    for end in (0.066, 0.131072, 0.25, 1.0):
        p = cr.ramp(-end, 0, 0.001, 1000)
        assert host.compare(p, sample(p, 3)) == 3
    extra = 0
    for p in varied():
        assert host.compare(p, sample(p, p.count)) == p.count - 1
        extra += 1
    return total, full, prefix, controls, limited, extra


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "CPCR %d 组 %d 个曲线点，截断 %d 点，选择对照 %d 组，限值探针 %d 组，另有 %d 组随机参数。未连接仪器。"
        % verify(parser.parse_args().exe)
    )
